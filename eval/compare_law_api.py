"""Compare this index with the KFTC decision search of the Korean Ministry of Government Legislation Open API (law.go.kr).

The public korean-law-mcp server (`search_ftc_decisions`, v4.15.25 checked on 2026-11-26, repository rechecked 2026-11-30)
sends only the query, so law.go.kr searches case names (checked 2026-11-30). law.go.kr also offers full-text search (`search=2`).

  counts     for each query: law.go.kr case-name hits, law.go.kr full-text hits, hits in this index (fast and exact)
  precision  for each query: open 20 random law.go.kr full-text hits and check that every query word is in the text
             (whitespace ignored); also check 20 random hits of this index the same way
  recall     for each query: fast search (FTS prefix match) against a literal scan of every page

Needs a law.go.kr Open API key in LAW_OC (https://open.law.go.kr) for counts and precision, and an index
(KFTC_DECISION_DB or the data folder). One request per second. Results go to eval/results/<date>/.

  python eval/compare_law_api.py counts|precision|recall
"""
from __future__ import annotations

import json
import os
import random
import re
import sqlite3
import sys
import time
import urllib.parse
import urllib.request
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from kftc import mcp_server  # noqa: E402
from kftc import search as F  # noqa: E402

QUERIES = [  # (question no., query). Same words are sent to both sides
    (1, "독립경영"), (1, "친족독립경영"), (2, "관련매출액 계약금액"), (3, "정상가격 부당지원"), (4, "기술자료 유용"),
    (5, "정보교환"), (6, "끼워팔기"), (7, "감면 취소"), (8, "조사 협력 감경"), (9, "자산매각"), (10, "지정자료 허위"),
]
UA = {"User-Agent": "kftc-decision-search-eval/0.1"}
OUT = ROOT / "eval" / "results" / time.strftime("%Y-%m-%d")


def oc() -> str:
    key = os.environ.get("LAW_OC")
    if not key:
        raise SystemExit("Set LAW_OC to your law.go.kr Open API key (https://open.law.go.kr).")
    return key


def get(url: str) -> str:
    err = None
    for _ in range(3):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=40) as r:
                body = r.read().decode("utf-8", "replace")
            time.sleep(1)
            return body
        except Exception as e:  # noqa: BLE001
            err = e
            time.sleep(3)
    raise err


def law(query: str, search: int | None = None, page: int = 1) -> tuple[int, list[dict]]:
    p = {"OC": oc(), "type": "JSON", "target": "ftc", "query": query, "display": 100, "page": page}
    if search:
        p["search"] = search
    d = json.loads(get("https://www.law.go.kr/DRF/lawSearch.do?" + urllib.parse.urlencode(p)))
    if "Ftc" not in d:  # e.g. the key is registered for another IP address
        raise SystemExit(f"law.go.kr refused the request: {d.get('result', '')} {d.get('msg', '')}")
    d = d["Ftc"]
    items = d.get("ftc", [])
    return int(d.get("totalCnt", 0)), (items if isinstance(items, list) else [items])


def law_all(query: str, search: int) -> tuple[int, list[dict]]:
    total, items = law(query, search)
    page = 1
    while len(items) < total and page < 30:
        page += 1
        _, more = law(query, search, page)
        if not more:
            break
        items += more
    return total, items


def has_all(text: str, q: str) -> bool:
    flat = re.sub(r"\s+", "", text)
    return all(w in flat for w in q.split())


def save(name: str, rows: list[dict]) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / f"{name}.json").write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")


def counts(ix: F.Index) -> None:
    rows = []
    for no, q in QUERIES:
        name_hits, _ = law(q)
        body_hits, _ = law(q, 2)
        fast = ix.search(q, limit=1, snippets=False)["count"]
        exact = ix.search(q, limit=1, snippets=False, exact=True)["count"]
        rows.append({"no": no, "query": q, "law_case_name": name_hits, "law_full_text": body_hits,
                     "index_fast": fast, "index_exact": exact})
        print(json.dumps(rows[-1], ensure_ascii=False), flush=True)
    save("counts", rows)


def precision(ix: F.Index) -> None:
    random.seed(1126)
    con = sqlite3.connect(f"file:{ix.path}?mode=ro", uri=True)
    rows = []
    for no, q in QUERIES:
        total, items = law_all(q, 2)
        sample = random.sample(items, min(20, len(items)))
        p = {"OC": oc(), "type": "JSON", "target": "ftc"}
        ok = sum(has_all(get("https://www.law.go.kr/DRF/lawService.do?" + urllib.parse.urlencode({**p, "ID": it["결정문일련번호"]})), q)
                 for it in sample)
        ours = [x["id"] for x in ix.search(q, limit=100000, snippets=False)["results"]]
        osample = random.sample(ours, min(20, len(ours)))
        ours_ok = sum(has_all("\n".join(zlib.decompress(z).decode() for (z,) in con.execute("SELECT z FROM page WHERE doc=?", (i,)))
                              + " " + ix.docs[i]["사건명"], q) for i in osample)
        rows.append({"no": no, "query": q, "law_full_text": total, "law_sample": len(sample), "law_sample_with_words": ok,
                     "index_fast": len(ours), "index_sample": len(osample), "index_sample_with_words": ours_ok})
        print(json.dumps(rows[-1], ensure_ascii=False), flush=True)
    save("precision", rows)


def recall(ix: F.Index) -> None:
    rows = []
    for no, q in QUERIES:
        t = time.time()
        exact = {x["id"] for x in ix.search(q, limit=100000, snippets=False, exact=True)["results"]}
        sec = time.time() - t
        fast = {x["id"] for x in ix.search(q, limit=100000, snippets=False)["results"]}
        rows.append({"no": no, "query": q, "exact": len(exact), "fast": len(fast), "fast_missed": len(exact - fast),
                     "recall_fast": round(len(exact & fast) / len(exact), 3) if exact else None,
                     "exact_seconds": round(sec, 1)})
        print(json.dumps(rows[-1], ensure_ascii=False), flush=True)
    save("recall", rows)


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd not in ("counts", "precision", "recall"):
        raise SystemExit(__doc__)
    {"counts": counts, "precision": precision, "recall": recall}[cmd](mcp_server.ix())
