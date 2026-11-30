"""가림 자리 바꾸기와 사건 대조."""
from kftc import match, redaction


def test_apply_masks_only_non_space():
    t = "산정기준은 12 345원이다."
    s = t.index("12")
    out, n, withheld = redaction.apply(t, [(s, 6)], redaction.fingerprint(t))
    assert out == "산정기준은 ■■ ■■■원이다." and (n, withheld) == (1, False)


def test_apply_withholds_changed_page():
    t = "금액은 100원"
    out, n, withheld = redaction.apply(t, [(4, 3)], redaction.fingerprint("다른 글"))
    assert out == redaction.WITHHELD and withheld and "100" not in out


def test_apply_withholds_unverified_or_mixed():
    t = "금액은 100원"
    fp = redaction.fingerprint(t)
    assert redaction.apply(t, [(4, 3)], fp, unverified=True)[0] == redaction.WITHHELD
    assert redaction.apply(t, [(4, 3)], {fp, "0" * 16})[0] == redaction.WITHHELD
    assert redaction.apply(t, [(40, 3)], fp)[0] == redaction.WITHHELD          # 범위를 벗어난 자리


def test_apply_utf16_positions_with_astral_chars():
    # PDFKit 위치는 UTF-16 기준: BMP 밖 글자(𠀀)는 두 칸으로 센다
    t = "𠀀 금액 777"
    u16_start = 2 + 1 + 2 + 1          # '𠀀'(2) + ' ' + '금액'(2) + ' '
    out, n, _ = redaction.apply(t, [(u16_start, 3)], redaction.fingerprint(t))
    assert out == "𠀀 금액 ■■■" and n == 1
    # 자리가 두 칸짜리 글자 가운데를 가리키면 그 글자 전체를 덮는다
    assert redaction.apply(t, [(1, 1)], redaction.fingerprint(t))[0] == "■ 금액 777"


def test_page_texts_strips_one_newline():
    raw = "=== p.1 ===\n첫 쪽\n\n=== p.2 ===\n둘째\n"
    assert redaction.page_texts(raw) == {1: "첫 쪽\n", 2: "둘째"}


def test_ledger_stores_no_hidden_text(built):
    led = (built.parent.parent / "redaction" / "ledger.tsv").read_text(encoding="utf-8")
    assert "987654321" not in led


def test_judge():
    o = {"사건번호": ["2024서경0101"], "의결번호": "의결2025-101", "사건명": "가상건설(주)의 부당한 공동행위에 대한 건"}
    assert match.judge(o, "=== p.1 ===\n사건번호 2024서경 0101\n")[0] == "사건번호 있음"
    assert match.judge(o, "=== p.1 ===\n의결 제2025－101호\n")[0] == "의결번호 있음"      # 전각 줄표
    assert match.judge(o, "=== p.1 ===\n피심인 가상건설(주)\n")[0] == "사건명(회사명) 있음"
    assert match.judge(o, "=== p.1 ===\n원문 생략 안내\n")[0] is None
    assert "25-101" in match.dec_patterns("의결2025-101")


def test_review_file_round_trip(data_dir):
    o = {"경로": "2020/x.pdf", "의결번호": "의결2020-1", "사건번호": ["A"], "사건명": "가"}
    match.write_review([(o, "글자 0자")], "991231")
    assert match.load_issues()["2020/x.pdf"] == match.PROBLEM
    p = data_dir / "text" / "review_991231.tsv"
    p.write_text(p.read_text(encoding="utf-8").replace(match.PROBLEM, "정상(사람 확인)"), encoding="utf-8")
    assert "2020/x.pdf" not in match.load_issues()
    match.write_review([(o, "글자 0자")], "991231")              # 다시 적어도 사람이 고친 분류는 그대로
    assert "2020/x.pdf" not in match.load_issues()


def test_match_run_keeps_human_labels(data_dir):
    # 가짜 자료의 넷째 의결서(원문 생략)는 review_260101.tsv에 사람이 분류해 둔 것 → 다시 돌려도 새 파일에 안 적는다
    before = sorted(p.name for p in (data_dir / "text").glob("review_*.tsv"))
    res = match.run()
    assert res["확인 필요"] == 1 and res["review_file"] is None
    assert sorted(p.name for p in (data_dir / "text").glob("review_*.tsv")) == before
