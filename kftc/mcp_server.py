"""공정위 의결서 검색 MCP 서버.

미리 만든 색인 파일 하나(index/decisions.sqlite)를 읽는다. 검색어·질문은 밖으로 나가지 않는다(공정위 사이트에도 보내지 않음).
원문 확인용 공정위 링크만 돌려준다.

도구
  index_info        색인 범위(건수·기간·만든 날)와 고를 수 있는 위반유형·조치유형
  search_decisions  본문·사건명에서 찾기 → 의결서 목록 + 쪽 번호 + 앞뒤 문장
  read_decision     의결서 한 건: 쪽을 안 주면 개요(검색어가 나온 쪽 목록), 쪽을 주면 그 쪽 본문

실행: python -m kftc mcp               (stdio)
      python -m kftc mcp --http 8792   (Streamable HTTP, 기본 127.0.0.1)
색인 파일 자리: 환경변수 KFTC_DECISION_DB → 자료 폴더(KFTC_DATA_DIR 또는 ./data)의 index/decisions.sqlite
"""
from __future__ import annotations

import os
import re
import unicodedata
from pathlib import Path

from fastmcp import FastMCP

from . import config
from . import search as F

MAX_LIMIT = 20       # 한 번에 돌려줄 의결서 수 상한
MAX_PAGES = 10       # read_decision 한 번에 읽을 쪽 수 상한
MAX_CHARS = 40_000   # read_decision 한 번에 돌려줄 글자 수 상한
SCOPE_NOTE = ("범위: 공정위 사건처리시스템에 공개된 의결서(의결·결정·재결 등) 본문. 보도자료·심사보고서·법원 판결은 없다. "
              "0건이어도 '그런 사례가 없다'는 뜻이 아니다(공개되지 않았거나, 다른 말로 적혀 있거나, 붙여 쓴 말일 수 있다).")


def db_path() -> Path:
    env = os.environ.get("KFTC_DECISION_DB")
    return Path(env).expanduser() if env else config.paths().index


_index: F.Index | None = None


def ix() -> F.Index:
    global _index
    if _index is None or _index.stale():
        p = db_path()
        if not p.exists():
            raise RuntimeError(f"의결서 색인 파일이 없습니다: {p} (KFTC_DECISION_DB 또는 KFTC_DATA_DIR로 자리를 알려 주세요)")
        _index = F.Index(p)
    return _index


mcp = FastMCP(
    "kftc-decisions",
    instructions=(
        "공정거래위원회 의결서(의결·결정·재결 등) 원문을 찾고 읽는 도구. 공정위가 사건처리시스템에 공개한 의결서 전량을 "
        "미리 모아 둔 색인에서 찾으므로, 공정위 처분 사례·판단 기준·과징금 산정·감경 사유·시장 획정 등을 물으면 "
        "웹 검색이나 기억으로 답하기 전에 이 도구로 원문을 먼저 찾는다. "
        "search_decisions 는 본문 전체에서 찾는다(사건명만 보지 않음). 여러 말을 띄어 주면 모두 든 의결서, "
        "\"부당한 공동행위\"처럼 따옴표로 묶으면 붙어 있는 구절, -입찰 처럼 앞에 - 를 붙이면 그 말이 든 의결서를 뺀다. "
        "기본은 빠른 찾기(단어 앞부분 일치, 1초 안팎)라서 '독립경영'으로 찾으면 '독립경영인정'은 걸리지만 "
        "'친족독립경영'처럼 앞에 붙여 쓴 말이나 '정보 교환'처럼 띄어 쓴 꼴은 놓친다(시험 질문 11개에서 놓친 비율 2~47%). "
        "사례를 빠짐없이 모아야 하면(전수 조사, 사례 수 세기) exact=true 로 찾는다: 모든 쪽을 글자 그대로 훑어 "
        "붙여 쓴 말·띄어 쓴 꼴까지 찾는다(10초 안팎). "
        "0건이거나 적으면 응답의 next 를 보고 exact=true 나 다른 표현으로 한 번 더 찾는다. "
        "근거로 쓸 때는 read_decision 으로 해당 쪽 본문을 읽고, 답에 의결번호·의결일·쪽 번호를 적는다. "
        "본문의 ■ 는 공개본에서 검게 가려졌거나 원문이 익명 처리한 자리다. 가려진 값을 추정해 채우지 않는다. "
        "법령·법원 판례·공정위 보도자료는 이 색인에 없으니 다른 도구로 찾는다."
    ),
)


def _text(segs: list) -> str:
    """[조각, 강조] 목록 → 찾은 말을 【】로 감싼 한 줄."""
    return "".join(f"【{s}】" if hit else s for s, hit in segs)


def _find_docs(ref: str) -> list[dict]:
    """의결번호(의결2025-193)·사건번호(2023서카1216)·색인 번호(정수) 어느 것으로든 의결서를 찾는다."""
    i = ix()
    ref = unicodedata.normalize("NFC", (ref or "").strip())
    if ref.isdigit() and int(ref) in i.docs:
        return [i.docs[int(ref)]]
    k = re.sub(r"\s+", "", ref)
    hits = [d for d in i.docs.values() if (d["의결번호"] or "").replace(" ", "") == k]
    if not hits:
        hits = [d for d in i.docs.values() if k in re.sub(r"\s+", "", d["사건번호"] or "").split(",")]
    return hits


@mcp.tool
def index_info() -> dict:
    """색인 범위와 고를 수 있는 위반유형·조치유형을 본다. 유형으로 거르기 전에 한 번 부른다.

    Returns:
        count(의결서 수), pages(쪽 수), years([처음, 마지막] 의결 연도), built(색인 만든 때),
        violation_types·action_types([이름, 의결서 수] 목록, search_decisions 의 거르기 값으로 쓴다), scope.
    """
    s = ix().status()
    return {"count": s["count"], "pages": s["pages"], "years": s["years"], "built": s["built"], "source": s["source"],
            "violation_types": s["types"], "action_types": s["acts"], "scope": SCOPE_NOTE}


@mcp.tool
def search_decisions(query: str, violation_type: str = "", action_type: str = "", year_from: int = 0,
                     year_to: int = 0, sort: str = "hits", limit: int = 10, offset: int = 0, exact: bool = False) -> dict:
    """공정위 의결서 본문·사건명에서 찾는다. 결과마다 의결번호·의결일·사건명·검색어가 나온 쪽 번호와 앞뒤 문장을 준다.

    Args:
        query: 찾을 말. 띄어 쓴 여러 말 = 모두 든 의결서. "따옴표 구절" = 붙어 있는 구절. -말 = 그 말이 든 의결서 빼기.
            회사 이름·사건번호·의결번호로도 찾는다. 예: '친족독립경영 지정자료', '"관련매출액" 입찰 감경 -하도급'.
        violation_type: 대표위반유형으로 거르기(예: '부당한 공동행위'). 이름은 index_info 에 있다.
        action_type: 대표조치유형으로 거르기(예: '과징금', '고발').
        year_from, year_to: 의결 연도 범위(0이면 제한 없음).
        sort: 'hits'(검색어가 함께 많이 나온 순, 기본) 또는 'date'(최근 의결 순).
        limit: 돌려줄 의결서 수(1~20). offset: 다음 묶음을 볼 때 건너뛸 수.
        exact: true 면 모든 쪽을 글자 그대로 훑어 찾는다(띄어쓰기·문장부호 무시, 붙여 쓴 말 가운데도 찾음, 10초 안팎).
            false(기본)면 색인으로 빠르게 찾되 단어 앞부분만 맞춘다. 사례를 빠짐없이 모을 때는 true.

    Returns:
        count(조건에 맞는 전체 의결서 수), results(의결서 목록: decision_no, date, case_no, name, violation_types,
        action_types, pages, matched_pages(검색어가 하나라도 나온 쪽 수), together_pages(모두 함께 나온 쪽 수),
        snippets([{page, text}], 찾은 말은 【】), source_url(공정위 원문 화면)), years(연도별 건수),
        next(0건·적을 때 해 볼 것), scope.
    """
    i = ix()
    limit = max(1, min(MAX_LIMIT, int(limit or 10)))
    try:
        r = i.search(query, [violation_type] if violation_type else None, [action_type] if action_type else None,
                     year_from or None, year_to or None, sort=sort if sort in ("hits", "date") else "hits",
                     offset=max(0, int(offset or 0)), limit=limit, snippets=True, exact=bool(exact))
    except F.SearchError as e:
        return {"count": 0, "results": [], "error": e.message, "scope": SCOPE_NOTE}
    out = []
    for it in r["results"]:
        d = i.docs[it["id"]]
        out.append({
            "decision_no": it["no"], "date": it["date"], "case_no": it["case_no"], "name": it["name"],
            "violation_types": it["types"], "action_types": it["acts"], "pages": it["pages"],
            "matched_pages": it.get("hit_pages", 0), "together_pages": it.get("together_pages", 0),
            "snippets": [{"page": s["page"], "text": ("…" if s["pre"] else "") + _text(s["segs"]) + ("…" if s["post"] else "")}
                         for s in it.get("snippets", [])],
            "source_url": F.site_url(d["사건번호"].split(", ")[0]) if d["사건번호"] else F.FTC_LIST,
            **({"status": it["status"]} if it["status"] != "정상" else {}),
        })
    res = {"query": query, "mode": "exact(글자 그대로, 빠짐없이)" if exact else "fast(단어 앞부분 일치)",
           "count": r["count"], "shown": len(out), "offset": r["offset"], "sort": r["sort"],
           "results": out, "years": r["facets"]["years"], "scope": SCOPE_NOTE}
    if r["ignored"]:
        res["ignored_terms"] = r["ignored"]
    if r["count"] > r["offset"] + len(out):
        res["more"] = f"뒤에 {r['count'] - r['offset'] - len(out)}건 더 있음(offset={r['offset'] + len(out)})"
    if r["count"] < 3:
        res["next"] = _next_steps(query, exact)
    elif not exact:
        res["note"] = "빠른 찾기 결과다. 붙여 쓴 말·띄어 쓴 꼴은 빠질 수 있으니 사례를 빠짐없이 모아야 하면 exact=true 로 다시 찾는다."
    return res


def _next_steps(query: str, exact: bool = False) -> list[str]:
    """0건·적을 때: 글자 그대로 찾기, 말마다 따로 몇 건인지, 다른 표현 안내."""
    i = ix()
    tips = [] if exact else ["exact=true 로 다시 찾으면 붙여 쓴 말(예: '친족독립경영' 속 '독립경영')·띄어 쓴 꼴('정보 교환')까지 찾는다."]
    pos, _, _ = F.parse(query)
    if len(pos) > 1:
        each = []
        for t in pos:
            try:
                each.append(f"'{t.text}' {i.search(t.text, limit=1, snippets=False)['count']}건")
            except F.SearchError:
                pass
        tips.append("말마다 따로 찾으면: " + ", ".join(each) + ". 함께 든 의결서가 없으면 말을 줄여 보라.")
    tips.append("일상 표현 대신 의결서에 쓰는 표현(예: '담합' → '부당한 공동행위', '과징금 깎아 줌' → '감경')으로도 찾아 보라.")
    return tips


def _parse_pages(spec: str, valid: list[int]) -> list[int]:
    """'3', '3-5', '1,12-14' → 이 의결서에 있는 쪽만(범위가 커도 있는 쪽만 훑는다)."""
    got = []
    for part in re.split(r"[,\s]+", spec or ""):
        m = re.fullmatch(r"(\d+)(?:[-~](\d+))?", part)
        if not m:
            continue
        a, b = sorted((int(m.group(1)), int(m.group(2) or m.group(1))))
        for p in valid:
            if a <= p <= b and p not in got:
                got.append(p)
    return got


@mcp.tool
def read_decision(decision: str, pages: str = "", query: str = "") -> dict:
    """의결서 한 건을 읽는다. pages 를 비우면 개요(목록 정보, 쪽 수, query 가 나온 쪽과 앞뒤 문장, 첫 쪽 앞부분)를 주고,
    pages 를 주면 그 쪽 본문을 준다. 긴 의결서는 개요로 쪽을 고른 뒤 필요한 쪽만 읽는다.

    Args:
        decision: 의결번호(예: '의결2025-193') 또는 사건번호(예: '2023서카1216').
        pages: 읽을 쪽. '3', '3-5', '1,12-14' 꼴. 한 번에 10쪽까지.
        query: 개요에서 이 말이 나온 쪽을 표시한다(search_decisions 에 쓴 말을 그대로 주면 된다).

    Returns:
        decision_no, date, case_no, name, violation_types, action_types, pages(쪽 수), source_url,
        개요일 때: hits([{page, together, text}]), first_page(첫 쪽 앞 1,500자),
        본문일 때: texts([{page, text}], 찾은 말은 【】), truncated(글자 수 상한으로 잘렸으면 true).
    """
    i = ix()
    docs = _find_docs(decision)
    if not docs:
        return {"error": f"'{decision}'에 맞는 의결서가 없습니다. 의결번호(의결2025-193) 또는 사건번호(2023서카1216)로 주거나 "
                         "search_decisions 로 먼저 찾으세요.", "scope": SCOPE_NOTE}
    if len(docs) > 1:
        return {"choose": [{"decision_no": d["의결번호"], "date": d["의결일"], "case_no": d["사건번호"], "name": d["사건명"],
                            "ref": str(d["id"])} for d in docs[:20]],
                "note": "같은 번호의 의결서가 여럿입니다. ref 값을 decision 에 넣어 다시 부르세요."}
    d = docs[0]
    info = i.doc(d["id"], query)
    base = {"decision_no": d["의결번호"], "date": d["의결일"], "case_no": d["사건번호"], "name": d["사건명"],
            "violation_types": d["types"], "action_types": d["acts"], "pages": d["쪽수"], "source_url": info["site_url"],
            **({"status": d["상태"]} if d["상태"] != "정상" else {})}
    want = _parse_pages(pages, info["page_list"])
    if not pages.strip():
        first = i.page(d["id"], info["page_list"][0]) if info["page_list"] else None
        ft = _text(first["segs"]) if first else ""
        return {**base, "page_list": f"{info['page_list'][0]}~{info['page_list'][-1]}" if info["page_list"] else "",
                "hits": [{"page": h["page"], "together": h["together"],
                          "text": ("…" if h.get("pre") else "") + _text(h.get("segs", [])) + ("…" if h.get("post") else "")}
                         for h in info["hits"][:40]],
                "hits_total": len(info["hits"]),
                "first_page": ft[:1500] + ("…" if len(ft) > 1500 else ""),
                "next": "본문은 pages 에 쪽 번호를 넣어 읽는다(한 번에 10쪽)."}
    if not want:
        return {**base, "error": f"읽을 쪽이 없습니다. 이 의결서의 쪽: {info['page_list'][0]}~{info['page_list'][-1]}"
                if info["page_list"] else "본문이 없는 의결서입니다(공개본 생략 등)."}
    texts, total, cut = [], 0, False
    for p in want[:MAX_PAGES]:
        t = _text(i.page(d["id"], p, query)["segs"])
        if total + len(t) > MAX_CHARS:
            texts.append({"page": p, "text": t[:max(0, MAX_CHARS - total)] + "…"})
            cut = True
            break
        texts.append({"page": p, "text": t})
        total += len(t)
    res = {**base, "texts": texts, "truncated": cut}
    if len(want) > MAX_PAGES:
        res["more"] = f"한 번에 {MAX_PAGES}쪽까지입니다. 나머지 쪽: {want[MAX_PAGES:]}"
    return res


def serve(http_port: int | None = None) -> None:
    kw = {"transport": "http", "host": os.environ.get("KFTC_MCP_HOST", "127.0.0.1"), "port": http_port} if http_port else {}
    try:
        mcp.run(show_banner=False, **kw)
    except TypeError:  # 안내 그림 끄기를 모르는 옛 fastmcp
        mcp.run(**kw)
