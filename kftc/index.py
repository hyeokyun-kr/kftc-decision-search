"""검색 색인 만들기(서버 요청 없음). 결과는 파일 하나: data/index/decisions.sqlite

구조(단어 기준 색인 + 본문 압축 보관이 크기·정확도 균형이 가장 나았다: 2,000건 시험에서 글자 3개씩 자르는
trigram 색인의 약 절반 크기이고 2글자 단어도 찾는다)
  decisions  의결서 파일 1개 = 1행(목록 정보, 여러 사건이 한 파일을 쓰면 사건번호를 모두)
  page       쪽마다 본문(zlib 압축). 검게 칠해진 자리의 글자는 ■로 바꿔 넣는다(redaction.py)
  pg         FTS5 전문 검색 색인(본문은 담지 않음, content=''), 단어 기준(unicode61). 검색은 '단어*'(앞부분 일치)
  info       만든 날·건수·출처

KR Public Data Hub(github.com/hyeokyun-kr/kr-public-data-hub)의 '의결서' 탭도 이 파일을 그대로 읽는다.
"""
from __future__ import annotations

import json
import re
import sqlite3
import sys
import zlib
from collections import defaultdict
from datetime import datetime

from . import config, match, redaction
from .pdfs import read_jsonl

SCHEMA = """
CREATE TABLE info (k TEXT PRIMARY KEY, v TEXT);
CREATE TABLE decisions (
  id INTEGER PRIMARY KEY, 의결번호 TEXT, 의결일 TEXT, 연도 INT, 사건번호 TEXT, 사건명 TEXT,
  대표위반유형 TEXT, 대표조치유형 TEXT, fileId TEXT, fileSn TEXT, 경로 TEXT,
  쪽수 INT, 글자수 INT, 상태 TEXT);
CREATE TABLE page (rowid INTEGER PRIMARY KEY, doc INT, page INT, z BLOB);
CREATE INDEX page_doc ON page(doc, page);
CREATE INDEX dec_date ON decisions(의결일);
CREATE VIRTUAL TABLE pg USING fts5(body, content='', tokenize='unicode61');
"""
SOURCE = "공정거래위원회 사건처리시스템(case.ftc.go.kr) 공개 의결서"
UNSCANNED = "가림 점검 전(본문 넣지 않음: kftc redact 뒤 kftc index를 다시 실행)"
MASK = {"쪽": 0, "묶음": 0, "뺀쪽": 0, "점검전": 0}


def split_pages(raw: str, masks: dict | None = None) -> list[tuple[int, str]]:
    """뽑은 글자 → [(쪽 번호, 본문)], 빈 쪽은 뺌. masks(쪽 → 원장 항목)가 있으면 그 글자를 ■로 바꾼 뒤 공백을 정리한다.
    원장과 맞지 않는 쪽은 본문 대신 redaction.WITHHELD를 넣는다."""
    pages = []
    for p, text in redaction.page_texts(raw).items():
        if masks and p in masks:
            e = masks[p]
            text, n, withheld = redaction.apply(text, e["spans"], e["fps"], e["unverified"])
            MASK["쪽"] += 1
            MASK["묶음"] += n
            MASK["뺀쪽"] += withheld
        body = re.sub(r"[ \t]+", " ", text + "\n").strip()
        if body:
            pages.append((p, body))
    return pages


def insert_doc(con, i: int, o: dict, rs: list[dict], status: str, rowid: int) -> tuple[int, int, int]:
    """의결서 하나(파일목록 항목 o, 그 파일을 쓰는 목록 행 rs)를 id=i로 넣는다. → (마지막 rowid, 쪽 수, 글자 수)"""
    P = config.paths()
    types = sorted({x.get("대표위반유형", "") for x in rs if x.get("대표위반유형")})
    acts = sorted({x.get("대표조치유형", "") for x in rs if x.get("대표조치유형")})
    path = config.nfc(o["경로"])
    if path in redaction.scanned_paths():
        raw = P.text(o["경로"]).read_text(encoding="utf-8", errors="ignore")
        pages = split_pages(raw, redaction.load().get(path))
    else:  # 가림 점검을 하지 않은 의결서는 본문을 넣지 않는다(가린 글자가 그대로 나올 수 있음)
        pages, status = [], UNSCANNED
        MASK["점검전"] += 1
    chars = sum(len(b) for _, b in pages)
    con.execute("INSERT INTO decisions VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)", (
        i, o["의결번호"], o["의결일"], int(o["의결일"][:4]), ", ".join(o["사건번호"]), o["사건명"],
        " / ".join(types), " / ".join(acts), o["fileId"], o["fileSn"], o["경로"], len(pages), chars, status))
    for p, body in pages:
        rowid += 1
        con.execute("INSERT INTO pg(rowid, body) VALUES (?,?)", (rowid, body))
        con.execute("INSERT INTO page VALUES (?,?,?,?)", (rowid, i, p, zlib.compress(body.encode("utf-8"), 6)))
    return rowid, len(pages), chars


def mask_note() -> str:
    return (f"검은 칠 아래 글자 ■로 바꿈: 쪽 {MASK['쪽']:,}, 묶음 {MASK['묶음']:,}, 맞지 않아 뺀 쪽 {MASK['뺀쪽']:,}, "
            f"점검 전이라 뺀 의결서 {MASK['점검전']:,}")


def build() -> dict:
    """처음부터 전부 다시 만든다(새로 올라온 것만 더할 때는 update.py가 insert_doc을 쓴다)."""
    P = config.paths()
    items = [o for o in read_jsonl(P.files) if P.text(o["경로"]).exists()]
    rows = read_jsonl(P.list_jsonl)
    by_file = defaultdict(list)
    for r in rows:
        by_file[(r["fileId"], r["fileSn"])].append(r)
    issues = match.load_issues()
    redaction.reset_cache()
    for k in MASK:
        MASK[k] = 0
    P.index.parent.mkdir(parents=True, exist_ok=True)
    tmp = P.index.with_suffix(".building")
    tmp.unlink(missing_ok=True)
    con = sqlite3.connect(tmp)
    con.executescript(SCHEMA)
    rowid = n_pages = n_chars = 0
    for i, o in enumerate(items, 1):
        rs = by_file[(o["fileId"], o["fileSn"])]
        rowid, np_, nc = insert_doc(con, i, o, rs, issues.get(o["경로"], "정상"), rowid)
        n_pages += np_
        n_chars += nc
        if i % 5000 == 0:
            con.commit()
            print(f"{i:,}/{len(items):,}", flush=True)
    con.execute("INSERT INTO pg(pg) VALUES('optimize')")
    info = {
        "만든때": f"{datetime.now():%Y-%m-%d %H:%M}", "출처": SOURCE,
        "의결서수": str(len(items)), "목록행수": str(len(rows)), "쪽수": str(n_pages), "글자수": str(n_chars),
        "사이트문제": str(sum(1 for o in items if o["경로"] in issues)), "검색방식": "FTS5 unicode61, 단어 앞부분 일치",
        "가림": mask_note(),
    }
    con.executemany("INSERT INTO info VALUES (?,?)", info.items())
    con.commit()
    con.execute("VACUUM")
    con.close()
    tmp.replace(P.index)
    print(json.dumps(info, ensure_ascii=False, indent=1))
    print(f"{P.index} {P.index.stat().st_size / 1e6:,.0f}MB")
    if MASK["뺀쪽"] or MASK["점검전"]:
        print(f"주의: 가림 원장과 맞지 않아 본문을 뺀 쪽 {MASK['뺀쪽']:,}, 가림 점검 전이라 본문을 뺀 의결서 {MASK['점검전']:,} "
              "→ kftc redact 뒤 kftc index를 다시 실행하세요", file=sys.stderr)
    return info
