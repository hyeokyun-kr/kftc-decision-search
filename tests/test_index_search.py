"""색인 만들기와 검색(가짜 자료)."""
import sqlite3
import zlib

import pytest

from kftc import search as F


def bodies(db):
    con = sqlite3.connect(db)
    return {(d, p): zlib.decompress(z).decode() for d, p, z in con.execute("SELECT doc, page, z FROM page")}


def test_index_counts_and_schema(built):
    con = sqlite3.connect(built)
    assert con.execute("SELECT count(*) FROM decisions").fetchone()[0] == 4
    assert con.execute("SELECT count(*) FROM page").fetchone()[0] == 7
    info = dict(con.execute("SELECT k, v FROM info"))
    assert info["의결서수"] == "4" and info["목록행수"] == "5" and info["사이트문제"] == "1"
    assert "묶음 1," in info["가림"] and "맞지 않아 뺀 쪽 0" in info["가림"] and "점검 전이라 뺀 의결서 0" in info["가림"]
    # 한 PDF를 두 사건이 쓰면 사건번호를 모두 적는다
    assert con.execute("SELECT 사건번호 FROM decisions WHERE 의결번호='의결2023-303'").fetchone()[0] == "2023카르0303, 2023카르0304"
    assert con.execute("SELECT 상태 FROM decisions WHERE 의결번호='의결2022-404'").fetchone()[0] == "사이트 문제: 원문 생략 안내"


def test_redacted_number_is_masked(built):
    b = bodies(built)
    page = b[(3, 2)]
    assert "987654321" not in page and "■■■■■■■■■" in page
    assert "정보 교환" in page                                   # 가리지 않은 글은 그대로
    ix = F.Index(built)
    assert ix.search("987654321")["count"] == 0
    assert ix.search("987654321", exact=True)["count"] == 0


def _ledger_rows(data_dir, rows):
    from kftc import redaction
    (data_dir / "redaction" / "ledger.tsv").write_text(redaction.L_HEAD + "".join("\t".join(r) + "\n" for r in rows),
                                                       encoding="utf-8")
    redaction.reset_cache()


def _page(db, no, page):
    con = sqlite3.connect(db)
    doc = con.execute("SELECT id FROM decisions WHERE 의결번호=?", (no,)).fetchone()[0]
    return zlib.decompress(con.execute("SELECT z FROM page WHERE doc=? AND page=?", (doc, page)).fetchone()[0]).decode()


def test_page_withheld_when_fingerprint_differs(data_dir):
    # 글자 파일이 점검 뒤에 바뀌었으면(지문이 다르면) 그 쪽 본문을 넣지 않는다 — 숨겨야 할 숫자가 나오면 안 된다
    from kftc import index, redaction
    row = (data_dir / "redaction" / "ledger.tsv").read_text(encoding="utf-8").splitlines()[1].split("\t")
    _ledger_rows(data_dir, [row[:4] + ["0" * 16, row[5]]])
    info = index.build()
    assert "맞지 않아 뺀 쪽 1" in info["가림"]
    body = _page(data_dir / "index" / "decisions.sqlite", "의결2023-303", 2)
    assert body == redaction.WITHHELD and "987654321" not in body


def test_page_withheld_when_one_span_unverified(data_dir):
    # 같은 쪽에 확인된 줄과 확인 안 된 줄('-')이 섞여도 쪽 전체를 뺀다(검토에서 찾은 새는 길)
    from kftc import index, redaction
    row = (data_dir / "redaction" / "ledger.tsv").read_text(encoding="utf-8").splitlines()[1].split("\t")
    _ledger_rows(data_dir, [row, [row[0], "2", "0", "2", "-", "0.90"]])
    index.build()
    body = _page(data_dir / "index" / "decisions.sqlite", "의결2023-303", 2)
    assert body == redaction.WITHHELD and "987654321" not in body
    assert "정보" not in body


def test_unscanned_decision_has_no_text(data_dir):
    from kftc import index, redaction
    scanned = data_dir / "redaction" / "scanned.tsv"
    lines = scanned.read_text(encoding="utf-8").splitlines()
    scanned.write_text("\n".join(l for l in lines if "의결2023-303" not in l) + "\n", encoding="utf-8")
    redaction.reset_cache()
    info = index.build()
    assert "점검 전이라 뺀 의결서 1" in info["가림"]
    con = sqlite3.connect(data_dir / "index" / "decisions.sqlite")
    doc, status, pages = con.execute("SELECT id, 상태, 쪽수 FROM decisions WHERE 의결번호='의결2023-303'").fetchone()
    assert status == index.UNSCANNED and pages == 0
    assert con.execute("SELECT count(*) FROM page WHERE doc=?", (doc,)).fetchone()[0] == 0


def test_and_phrase_minus(built):
    ix = F.Index(built)
    assert {r["no"] for r in ix.search("공정거래위원회")["results"]} == {"의결2025-101", "의결2024-202", "의결2023-303"}
    assert [r["no"] for r in ix.search("관련매출액 계약금액")["results"]] == ["의결2025-101"]
    assert ix.search('"계약금액 관련매출액"')["count"] == 0          # 구절은 순서까지
    assert ix.search('"관련매출액은 계약금액"')["count"] == 1
    assert {r["no"] for r in ix.search("공정거래위원회 -입찰")["results"]} == {"의결2024-202", "의결2023-303"}


def test_fast_prefix_vs_exact(built):
    ix = F.Index(built)
    # 빠른 찾기는 단어 앞부분 일치: '독립경영'은 '독립경영'(앞)만, '친족독립경영' 속은 못 찾는다 → 같은 의결서라 1건
    assert ix.search("독립경영")["count"] == 1
    # '정보교환'은 띄어 쓴 '정보 교환'을 빠른 찾기로는 못 찾고 글자 그대로 찾기로는 찾는다
    assert ix.search("정보교환")["count"] == 0
    assert [r["no"] for r in ix.search("정보교환", exact=True)["results"]] == ["의결2023-303"]


def test_filters_sort_and_names(built):
    ix = F.Index(built)
    r = ix.search("", types=["부당한 공동행위"])
    assert {x["no"] for x in r["results"]} == {"의결2025-101", "의결2023-303"}
    r = ix.search("공정거래위원회", y1=2024, y2=2025, sort="date")
    assert [x["no"] for x in r["results"]] == ["의결2025-101", "의결2024-202"]
    assert ix.search("예시물산")["count"] == 1                     # 사건명에서도 찾는다
    assert ix.search("2023카르0304")["count"] == 1                  # 사건번호로도


def test_snippets_mark_terms(built):
    ix = F.Index(built)
    r = ix.search("감경", snippets=True)
    s = r["results"][0]["snippets"][0]
    assert s["page"] == 2 and any(hit and t == "감경" for t, hit in s["segs"])


def test_bad_queries(built):
    ix = F.Index(built)
    with pytest.raises(F.SearchError):
        ix.search("")
    with pytest.raises(F.SearchError):
        ix.search("-입찰")
    assert ix.search("가 공정거래위원회")["ignored"] == ["가"]       # 한 글자는 무시
