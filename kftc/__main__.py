"""명령줄: python -m kftc [--data 폴더] <명령>

처음 한 번(전량, 기본 요청 간격으로 반나절 안팎. 멈추면 같은 명령을 다시 실행하면 이어서 함)
  list collect        의결서 목록 전 쪽 받기
  list build          받은 목록 → data/list/decisions.jsonl + 점검 요약
  pdf plan            받을 PDF 목록 만들기
  pdf collect         PDF 받기 [--limit N]
  pdf check           받은 PDF 점검
  text run            PDF에서 글자 뽑기(macOS) [--limit N]
  text check          글자 뽑기 점검
  match               PDF와 목록 사건 대조 → 걸린 파일은 data/text/review_<날짜>.tsv
  redact              검은 칠 아래 남은 글자 자리 점검(macOS) [--jobs N]
  redact summary      가림 원장 요약
  index               검색 색인 만들기 → data/index/decisions.sqlite
  all                 위를 차례로 모두(list collect ~ index)

그 뒤
  update              새로 올라온 의결서만 받아 색인에 더하기 [--dry-run] [--years 3]
  search "<검색어>"   명령줄 검색 [--exact] [--limit 10] [--type 부당한 공동행위] [--from 2020] [--to 2026]
  mcp                 MCP 서버(stdio) [--http 8792]
"""
from __future__ import annotations

import argparse
import os
import sys


def _search(a) -> None:
    from . import config
    from . import search as F
    p = config.paths().index
    if not p.exists():
        raise SystemExit(f"색인이 없습니다: {p}")
    ix = F.Index(p)
    r = ix.search(a.query, [a.type] if a.type else None, None, a.year_from, a.year_to, sort="hits",
                  limit=a.limit, snippets=True, exact=a.exact)
    print(f"{r['count']:,}건" + (" (글자 그대로)" if a.exact else " (빠른 찾기: 단어 앞부분 일치)"))
    for it in r["results"]:
        print(f"\n{it['no']}  {it['date']}  {it['name'][:60]}")
        for s in it.get("snippets", []):
            text = "".join(f"[{t}]" if hit else t for t, hit in s["segs"])
            print(f"  p.{s['page']}: {text}")


SUBS = {"list": ("collect", "build"), "pdf": ("collect", "plan", "check"), "text": ("run", "check"),
        "redact": ("run", "summary")}


def main(argv: list[str] | None = None) -> None:
    argv = list(sys.argv[1:] if argv is None else argv)
    if "--data" in argv:
        k = argv.index("--data")
        if k + 1 >= len(argv):
            raise SystemExit("--data 뒤에 자료 폴더를 주세요")
        os.environ["KFTC_DATA_DIR"] = argv[k + 1]
        del argv[k:k + 2]
    if not argv or argv[0] in ("-h", "--help", "help"):
        print(__doc__)
        return
    cmd, rest = argv[0], argv[1:]
    sub = rest[0] if rest and not rest[0].startswith("-") else ""
    if cmd in SUBS:
        sub = sub or SUBS[cmd][0]
        if sub not in SUBS[cmd]:
            raise SystemExit(f"'{cmd}' 다음에 올 수 있는 것: {', '.join(SUBS[cmd])} (받은 것: {sub})")

    def opt(name, cast=int, default=None):
        if name not in rest:
            return default
        k = rest.index(name)
        try:
            return cast(rest[k + 1])
        except (IndexError, ValueError):
            raise SystemExit(f"{name} 뒤에 숫자를 주세요") from None

    if cmd == "list":
        from . import listing
        listing.collect() if sub == "collect" else listing.build()
    elif cmd == "pdf":
        from . import pdfs
        if sub == "plan":
            pdfs.plan()
        elif sub == "check":
            pdfs.check()
        elif pdfs.collect(opt("--limit")):
            raise SystemExit(1)
    elif cmd == "text":
        from . import text
        text.check() if sub == "check" else text.run(opt("--limit"))
    elif cmd == "match":
        from . import match
        match.run()
    elif cmd == "redact":
        from . import redaction
        redaction.summary() if sub == "summary" else redaction.run(opt("--jobs", default=6))
    elif cmd == "index":
        from . import index
        index.build()
    elif cmd == "all":
        from . import index, listing, match, pdfs, redaction, text
        listing.collect()
        listing.build()
        pdfs.plan()
        failed = pdfs.collect()  # 받지 못한 PDF가 있어도 받은 것으로 이어 간다(다시 실행하면 그것만 다시 받음)
        text.run()
        match.run()
        redaction.run()
        index.build()
        if failed:
            print(f"PDF {failed}개를 받지 못했습니다. kftc all(또는 pdf collect → text run → redact → index)을 다시 실행하세요.")
    elif cmd == "update":
        from . import update
        update.main(rest)
    elif cmd == "search":
        ap = argparse.ArgumentParser(prog="kftc search")
        ap.add_argument("query")
        ap.add_argument("--exact", action="store_true")
        ap.add_argument("--limit", type=int, default=10)
        ap.add_argument("--type", default="")
        ap.add_argument("--from", dest="year_from", type=int)
        ap.add_argument("--to", dest="year_to", type=int)
        _search(ap.parse_args(rest))
    elif cmd == "mcp":
        from .mcp_server import serve
        port = None
        if "--http" in rest:
            k = rest.index("--http")
            port = int(rest[k + 1]) if len(rest) > k + 1 and rest[k + 1].isdigit() else 8792
        serve(port)
    else:
        print(__doc__)
        raise SystemExit(f"모르는 명령: {cmd}")


if __name__ == "__main__":
    main()
