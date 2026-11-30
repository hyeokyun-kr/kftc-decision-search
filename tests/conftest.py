"""시험용 가짜 자료 폴더. 의결서·회사·숫자는 모두 지어낸 것이고 공정위 사이트에는 접속하지 않는다."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

DOCS = [
    {"의결번호": "의결2025-101", "의결일": "2025-03-14", "사건번호": ["2024서경0101"],
     "사건명": "가상건설(주)의 부당한 공동행위에 대한 건", "대표위반유형": "부당한 공동행위", "대표조치유형": "과징금",
     "pages": ["공정거래위원회\n의결 제2025-101호\n사건번호 2024서경0101\n피심인 가상건설 주식회사",
               "입찰 담합에 따른 관련매출액은 계약금액 1,234,000,000원으로 본다.\n조사 협력 감경 20%를 적용한다."]},
    {"의결번호": "의결2024-202", "의결일": "2024-08-02", "사건번호": ["2023기업0202"],
     "사건명": "예시물산(주)의 지정자료 허위제출에 대한 건", "대표위반유형": "경제력 집중억제", "대표조치유형": "고발",
     "pages": ["공정거래위원회\n의결 제2024-202호\n사건번호 2023기업0202",
               "친족독립경영 인정 요건을 갖추지 못한 회사를 지정자료에서 뺐다.\n독립경영 인정 제도의 취지는 다음과 같다."]},
    {"의결번호": "의결2023-303", "의결일": "2023-11-20", "사건번호": ["2023카르0303", "2023카르0304"],
     "사건명": "보기화학(주) 외 1의 부당한 공동행위에 대한 건", "대표위반유형": "부당한 공동행위", "대표조치유형": "시정명령",
     "pages": ["공정거래위원회\n의결 제2023-303호\n사건번호 2023카르0303",
               "피심인들은 가격 정보 교환을 통하여 합의하였다.\n산정기준은 987654321원이다."]},
    {"의결번호": "의결2022-404", "의결일": "2022-05-09", "사건번호": ["2021하도0404"],
     "사건명": "샘플정밀(주)의 불공정하도급거래행위에 대한 건", "대표위반유형": "불공정하도급거래행위", "대표조치유형": "과징금",
     "pages": ["원문 생략 안내: 이 문서는 공개하지 않습니다."]},
]


def write_dataset(root: Path) -> dict:
    """가짜 목록·파일목록·글자 파일(+가림 원장·대조 분류)을 만든다. → {경로: 문서}"""
    from kftc import redaction

    (root / "list").mkdir(parents=True)
    (root / "pdf").mkdir()
    rows, items, by_path = [], [], {}
    for n, d in enumerate(DOCS):
        fid, fsn = f"2026010100000{n}", "1"
        rel = f"{d['의결일'][:4]}/{d['의결일']}_{d['의결번호']}_{d['사건명'][:40]}.pdf"
        for c in d["사건번호"]:
            rows.append({"사건번호": c, "의결번호": d["의결번호"], "사건명": d["사건명"], "대표조치유형": d["대표조치유형"],
                         "의결일": d["의결일"], "fileId": fid, "fileSn": fsn, "파일명": f"{n}.pdf", "PDF링크": True,
                         "개방문서": "", "개방문서_id": "", "대표위반유형": d["대표위반유형"], "유형코드": "",
                         "연도": d["의결일"][:4], "전체목록에_있음": True, "같은파일_행수": len(d["사건번호"]),
                         "같은의결번호_행수": len(d["사건번호"])})
        items.append({"경로": rel, "fileId": fid, "fileSn": fsn, "의결일": d["의결일"], "의결번호": d["의결번호"],
                      "사건번호": d["사건번호"], "사건명": d["사건명"], "원래파일명": f"{n}.pdf"})
        t = root / "text" / (rel[:-4] + ".txt")
        t.parent.mkdir(parents=True, exist_ok=True)
        t.write_text("".join(f"=== p.{k} ===\n{body}\n" for k, body in enumerate(d["pages"], 1)), encoding="utf-8")
        by_path[rel] = d
    (root / "list" / "decisions.jsonl").write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows),
                                                   encoding="utf-8")
    (root / "pdf" / "files.jsonl").write_text("".join(json.dumps(o, ensure_ascii=False) + "\n" for o in items),
                                              encoding="utf-8")
    # 가림: 셋째 의결서 2쪽의 '987654321'이 검은 칠 아래에 있다고 원장에 적는다
    rel3 = items[2]["경로"]
    page2 = DOCS[2]["pages"][1]
    start = page2.index("987654321")
    (root / "redaction").mkdir()
    (root / "redaction" / "ledger.tsv").write_text(
        redaction.L_HEAD + f"{rel3}\t2\t{start}\t9\t{redaction.fingerprint(page2)}\t1.00\n", encoding="utf-8")
    # 네 의결서 모두 가림 점검을 마친 것으로 적는다(점검 기록이 없으면 색인은 본문을 넣지 않는다)
    (root / "redaction" / "scanned.tsv").write_text(
        redaction.S_HEAD + "".join(f"{o['경로']}\t{len(DOCS[n]['pages'])}\t{int(n == 2)}\t{9 if n == 2 else 0}\t0.1\n"
                                   for n, o in enumerate(items)), encoding="utf-8")
    # 넷째 의결서는 사이트 문제(원문 생략)로 분류
    rel4 = items[3]["경로"]
    (root / "text" / "review_260101.tsv").write_text(
        "경로\t의결번호\t사건번호\t사건명\t비고\t분류\n"
        f"{rel4}\t의결2022-404\t2021하도0404\t{DOCS[3]['사건명']}\t글자 20자\t사이트 문제: 원문 생략 안내\n", encoding="utf-8")
    return by_path


@pytest.fixture()
def data_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("KFTC_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("KFTC_DECISION_DB", raising=False)
    from kftc import redaction
    redaction.reset_cache()
    write_dataset(tmp_path)
    return tmp_path


@pytest.fixture()
def built(data_dir):
    from kftc import index
    index.build()
    return data_dir / "index" / "decisions.sqlite"
