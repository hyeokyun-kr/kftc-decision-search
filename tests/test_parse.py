"""목록 화면 읽기. 화면 HTML은 사이트 구조를 본떠 지어낸 것이다."""
from kftc.parse import parse_page, row_key, type_label


def row(csno, blno, name, date, fid, fsn="1", html_view=True):
    view = ('<a href="#" onclick="fn_htmlView(this)"><input type="hidden" value="H1"/></a>' if html_view else "")
    return (f'<tr><td>1<input type="hidden" name="csno" value="{csno}"/><input type="hidden" name="blno" value="{blno}"/>'
            f'<input type="hidden" name="csname" value="{name}"/><input type="hidden" name="ttcnts" value="과징금"/>'
            f'<input type="hidden" name="apdate" value="{date}"/><input type="hidden" name="fileId" value="{fid}"/>'
            f'<input type="hidden" name="fileSn" value="{fsn}"/><input type="hidden" name="fileNm" value="a.pdf"/></td>'
            f"<td>{csno}</td><td>{blno}</td><td>{name}</td><td>{date}</td>"
            f'<td><a onclick="fn_downloadFile()">PDF</a></td><td>{view}</td></tr>')


def page(rows, pager):
    return f"<table><tbody>{''.join(rows)}<tr><td>합계</td></tr></tbody></table><div class=\"dataTables_paginate\">{pager}</div>"


def test_rows_and_last_page():
    html = page([row("2024서경0101", "의결2025-101", "가상건설(주)의 건 &amp; 기타", "2025-03-14", "F1"),
                 row("2023기업0202", "의결2024-202", "예시물산(주)의 건", "2024-08-02", "F2", html_view=False)],
                '<a class="paginate_button current">1</a> <a onclick="fn_goPage(2)">2</a> <a onclick="fn_goPage(57)">마지막</a>')
    rows, last = parse_page(html)
    assert last == 57
    assert [r["사건번호"] for r in rows] == ["2024서경0101", "2023기업0202"]
    assert rows[0]["사건명"] == "가상건설(주)의 건 & 기타"          # HTML 엔티티 풀기
    assert rows[0]["PDF링크"] is True and rows[0]["개방문서"] == "HTML" and rows[0]["개방문서_id"] == "H1"
    assert rows[1]["개방문서"] == ""
    assert row_key(rows[0]) == ("2024서경0101", "의결2025-101", "가상건설(주)의 건 & 기타", "2025-03-14", "F1", "1")


def test_short_result_last_page_is_current():
    # 결과가 짧은 마지막 쪽에는 자기보다 큰 번호 링크가 없다 → 지금 쪽 번호가 마지막 쪽
    html = page([row("A", "B", "C", "2020-01-01", "F")],
                '<a onclick="fn_goPage(1)">1</a> <a onclick="fn_goPage(2)">2</a> <a class="paginate_button current">3</a>')
    assert parse_page(html)[1] == 3


def test_no_table():
    assert parse_page("<html>점검 중</html>") == (None, 1)


def test_type_label_prefers_narrow_code():
    assert type_label({"06*", "0609*"}) == ("부당한 표시광고", "0609*")
    assert type_label({"99*", "9999*"}) == ("해당없음", "9999*")
    assert type_label(set()) == ("(사이트 분류 없음)", "")
    assert type_label({"04*", "02*"})[1] == "02* / 04*"
