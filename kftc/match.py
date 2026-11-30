"""받은 PDF가 목록의 사건과 맞는지 점검(뽑아 둔 글자 사용, 서버 요청 없음).

파일마다 글자 앞부분(첫 4,000자, 공백 제거)에서 차례로 찾는다.
  1) 사건번호(예: 2005단체1399)
  2) 의결번호 숫자(예: 의결2006-220 → '2006-220' 또는 '2006–220', 옛 표기 '88-69')
  3) 사건명 앞부분(회사·단체 이름, 공백 제거 앞 8자)
하나도 없으면 '확인 필요'로 text/review_<YYMMDD>.tsv에 적는다. 사이트 쪽 문제(원문 생략 안내, 다른 사건 문서가 붙음,
깨진 파일 등)가 대부분이다. 열어 보고 '분류' 칸을 고치면 색인이 그 분류를 상태로 넣는다('정상…'이면 정상).
"""
from __future__ import annotations

import csv
import re
from collections import Counter
from datetime import datetime

from . import config
from .pdfs import read_jsonl

DASH = "-‐‑‒–—―－"
PROBLEM = "확인 필요(자동 대조 실패: 본문 앞부분에 사건번호·의결번호·회사명 없음)"
REVIEW_HEAD = ["경로", "의결번호", "사건번호", "사건명", "비고", "분류"]


def norm(s: str) -> str:
    s = re.sub(r"\s+", "", s or "")
    return re.sub(f"[{DASH}]", "-", s)


def dec_patterns(blno: str) -> list[str]:
    """의결번호 → 본문에 나올 법한 번호 꼴들."""
    m = re.search(r"(\d{4})-(\d+)", blno or "")
    if not m:
        return []
    y, n = m.group(1), int(m.group(2))
    return sorted({f"{y}-{n}", f"{y}-{n:03d}", f"{y}-{n:02d}", f"{y[2:]}-{n}", f"{y[2:]}-{n:03d}"})


def judge(o: dict, raw: str) -> tuple[str | None, int]:
    """파일목록 항목 o와 뽑은 글자 raw → (찾은 근거 또는 None, 공백 뺀 글자 수)."""
    body = norm(re.sub(r"=== p\.\d+ ===", "", raw))
    head = body[:4000]
    if any(norm(c) in head for c in o["사건번호"]):
        return "사건번호 있음", len(body)
    if any(p in head for p in dec_patterns(o["의결번호"])):
        return "의결번호 있음", len(body)
    name = norm(re.split(r"의\s|에\s대한|관련", o["사건명"])[0])[:8]
    if len(name) >= 3 and name in head:
        return "사건명(회사명) 있음", len(body)
    return None, len(body)


def write_review(problems: list[tuple[dict, str]], day: str | None = None) -> str | None:
    """확인 필요 목록을 review_<날짜>.tsv에 더한다(같은 경로는 바꿈)."""
    if not problems:
        return None
    P = config.paths()
    day = day or f"{datetime.now():%y%m%d}"
    tsv = P.text_dir / f"review_{day}.tsv"
    old = {}
    if tsv.exists():
        for r in csv.DictReader(tsv.open(encoding="utf-8"), delimiter="\t"):
            old[r["경로"]] = r
    for o, note in problems:
        if o["경로"] in old:  # 사람이 고친 분류는 덮지 않는다
            continue
        old[o["경로"]] = {"경로": o["경로"], "의결번호": o["의결번호"], "사건번호": ",".join(o["사건번호"]),
                         "사건명": o["사건명"], "비고": note, "분류": PROBLEM}
    with tsv.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, REVIEW_HEAD, delimiter="\t", lineterminator="\n")
        w.writeheader()
        w.writerows(old.values())
    return str(tsv)


def _review_rows() -> dict[str, str]:
    """review 파일 전부 → 경로 → 분류. 여러 파일에 있으면 뒤 날짜가 이긴다."""
    P = config.paths()
    out: dict[str, str] = {}
    if not P.text_dir.exists():
        return out
    files = sorted(f for f in P.text_dir.iterdir() if config.nfc(f.name).startswith("review_") and f.name.endswith(".tsv"))
    for f in files:
        for r in csv.DictReader(f.open(encoding="utf-8"), delimiter="\t"):
            out[r["경로"]] = r["분류"]
    return out


def load_issues() -> dict[str, str]:
    """경로 → 분류('정상…'으로 고친 것은 뺌)."""
    return {k: v for k, v in _review_rows().items() if not v.startswith("정상")}


def run() -> dict:
    P = config.paths()
    items = read_jsonl(P.files)
    reviewed = _review_rows()  # 이미 review 파일에 있는 것(사람이 분류했을 수 있음)은 다시 적지 않는다
    how: Counter = Counter()
    need, few = [], 0
    for o in items:
        t = P.text(o["경로"])
        if not t.exists():
            how["글자 파일 없음"] += 1
            continue
        found, n_body = judge(o, t.read_text(encoding="utf-8", errors="ignore"))
        few += n_body < 100
        if found:
            how[found] += 1
        else:
            how["확인 필요"] += 1
            if o["경로"] not in reviewed:
                need.append((o, f"글자 {n_body:,}자"))
    tsv = write_review(need)
    res = {"files": len(items), **dict(how), "under_100_chars": few, "review_file": tsv}
    print(res)
    return res
