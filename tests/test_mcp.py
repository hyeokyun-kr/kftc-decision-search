"""MCP 도구를 MCP 클라이언트로 실제로 불러 본다(가짜 자료, 공정위 사이트 접속 없음)."""
import asyncio

import pytest

fastmcp = pytest.importorskip("fastmcp")


def call(tool, args):
    from kftc import mcp_server

    async def go():
        async with fastmcp.Client(mcp_server.mcp) as c:
            r = await c.call_tool(tool, args)
            return r.structured_content if r.structured_content is not None else r.data

    return asyncio.run(go())


@pytest.fixture()
def mcp_ready(built, monkeypatch):
    from kftc import mcp_server
    monkeypatch.setattr(mcp_server, "_index", None)
    return built


def test_tools_listed(mcp_ready):
    from kftc import mcp_server

    async def go():
        async with fastmcp.Client(mcp_server.mcp) as c:
            return sorted(t.name for t in await c.list_tools())

    assert asyncio.run(go()) == ["index_info", "read_decision", "search_decisions"]


def test_index_info(mcp_ready):
    info = call("index_info", {})
    assert info["count"] == 4 and info["years"] == [2022, 2025]
    assert ["부당한 공동행위", 2] in [list(x) for x in info["violation_types"]]


def test_search_fast_and_exact(mcp_ready):
    r = call("search_decisions", {"query": "정보교환"})
    assert r["count"] == 0 and any("exact=true" in t for t in r["next"])
    r = call("search_decisions", {"query": "정보교환", "exact": True})
    assert [x["decision_no"] for x in r["results"]] == ["의결2023-303"]
    s = r["results"][0]
    assert s["source_url"].startswith("https://case.ftc.go.kr/") and s["snippets"][0]["page"] == 2


def test_search_filters(mcp_ready):
    r = call("search_decisions", {"query": "공정거래위원회", "violation_type": "부당한 공동행위", "year_from": 2024})
    assert [x["decision_no"] for x in r["results"]] == ["의결2025-101"]


def test_read_overview_and_pages(mcp_ready):
    o = call("read_decision", {"decision": "의결2025-101", "query": "감경"})
    assert o["hits_total"] == 1 and o["hits"][0]["page"] == 2 and "【감경】" in o["hits"][0]["text"]
    p = call("read_decision", {"decision": "2024서경0101", "pages": "1-2"})
    assert [t["page"] for t in p["texts"]] == [1, 2] and not p["truncated"]


def test_read_masked_and_status(mcp_ready):
    p = call("read_decision", {"decision": "의결2023-303", "pages": "2"})
    assert "987654321" not in p["texts"][0]["text"] and "■" in p["texts"][0]["text"]
    s = call("read_decision", {"decision": "의결2022-404"})
    assert s["status"].startswith("사이트 문제")


def test_read_unknown(mcp_ready):
    assert "error" in call("read_decision", {"decision": "의결9999-999"})


def test_read_huge_page_range_is_bounded(mcp_ready):
    p = call("read_decision", {"decision": "의결2025-101", "pages": "1-999999999"})
    assert [t["page"] for t in p["texts"]] == [1, 2]
