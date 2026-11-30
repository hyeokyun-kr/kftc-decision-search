"""공정위 사건처리시스템 의결서 목록 화면(ltfr.do) 읽기. 서버 요청 없음."""
from __future__ import annotations

import html
import re

TYPES = [  # (코드, 이름) - 사이트 '대표위반유형' 선택지 그대로
    ("01*", "시장지배적지위 남용행위"),
    ("02*", "기업결합"),
    ("03*", "경제력 집중억제"),
    ("04*", "부당한 공동행위"),
    ("05*", "사업자단체금지행위"),
    ("06*", "불공정거래행위"),
    ("0609*", "부당한 표시광고"),
    ("08*", "불공정하도급거래행위"),
    ("09*", "부당한 국제계약체결"),
    ("10*", "불공정약관"),
    ("11*", "전자상거래소비자보호법령 위반"),
    ("12*", "방문판매등에관한법령 위반관련"),
    ("13*", "가맹사업거래의공정화에관한법령 위반관련"),
    ("14*", "할부거래에 관한 법령 위반관련"),
    ("15*", "대규모 유통업에서의 거래 공정화에 관한 법률 위반"),
    ("16*", "대리점거래의 공정화에 관한 법률 위반"),
    ("20*", "자료미제출등"),
    ("30*", "질의회신"),
    ("40*", "집행정지신청등"),
    ("99*", "기타"),
    ("9999*", "해당없음"),
]
NAMES = dict(TYPES)
ALL = "ALL"  # 필터 없는 전체 목록
# 99*(기타)는 9999*(해당없음)를 포함하므로 둘 다 받고 더 좁은 쪽 유형을 붙인다.
# 06*(불공정거래행위)과 0609*(부당한 표시광고)는 사이트에서 겹치지 않는다(2026-11-13 확인).
SPECIFIC = {"06*": "0609*", "99*": "9999*"}  # 넓은 코드 → 좁은 코드


def parse_page(text: str) -> tuple[list[dict] | None, int]:
    """한 쪽 HTML → (행 목록, 마지막 쪽 번호). 목록 표가 없으면 행 목록은 None."""
    # 결과가 10쪽 이하면 '마지막' 단추가 없으므로 쪽 단추 번호 중 가장 큰 값을 쓴다
    k = text.find("dataTables_paginate")
    block = text[k:k + 6000] if k >= 0 else ""
    nums = [int(n) for n in re.findall(r"fn_goPage\((\d+)\)", block)]
    # 지금 쪽 번호(링크 없음)도 넣는다: 짧은 결과의 마지막 쪽엔 자기보다 큰 번호 링크가 없다
    nums += [int(n) for n in re.findall(r'paginate_button current"?>\s*(\d+)', block)]
    last = max(nums + [1])
    i = text.find("<tbody")
    j = text.find("</tbody>", i)
    if i < 0:
        return None, last
    rows = []
    for tr in re.findall(r"<tr.*?</tr>", text[i:j], flags=re.S):
        inp = dict(re.findall(r'name="(\w+)" value="([^"]*)"', tr))
        if "csno" not in inp:
            continue  # '검색 결과가 없습니다' 같은 행
        tds = re.findall(r"<td.*?</td>", tr, flags=re.S)
        open_td = tds[6] if len(tds) > 6 else ""
        rows.append({
            "사건번호": html.unescape(inp.get("csno", "")).strip(),
            "의결번호": html.unescape(inp.get("blno", "")).strip(),
            "사건명": html.unescape(inp.get("csname", "")).strip(),
            "대표조치유형": html.unescape(inp.get("ttcnts", "")).strip(),
            "의결일": inp.get("apdate", "").strip(),
            "fileId": inp.get("fileId", "").strip(),
            "fileSn": inp.get("fileSn", "").strip(),
            "파일명": html.unescape(inp.get("fileNm", "")).strip(),
            "PDF링크": "fn_downloadFile" in (tds[5] if len(tds) > 5 else ""),
            # 개방문서 = 의결서 HTML 미리보기(fn_htmlView). 글자 없는 링크라 유무와 숨은 값만 남긴다
            "개방문서": "HTML" if "fn_htmlView" in open_td else "",
            "개방문서_id": ",".join(re.findall(r'value="([^"]*)"', open_td)),
        })
    return rows, last


def row_key(r: dict) -> tuple:
    """목록 행 하나를 가리키는 열쇠(사이트에 고유 번호가 없어 여섯 칸을 묶는다)."""
    return (r["사건번호"], r["의결번호"], r["사건명"], r["의결일"], r["fileId"], r["fileSn"])


def type_label(codes: set[str]) -> tuple[str, str]:
    """유형 코드 묶음 → (대표위반유형 이름, 코드). 넓은 코드와 좁은 코드가 같이 있으면 좁은 쪽만."""
    codes = set(codes)
    for wide, narrow in SPECIFIC.items():
        if narrow in codes:
            codes -= {wide}
    codes = sorted(codes)
    return (" / ".join(NAMES[c] for c in codes) if codes else "(사이트 분류 없음)"), " / ".join(codes)
