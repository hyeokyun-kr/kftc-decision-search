"""의결서 목록 전량 수집(처음 한 번). 그 뒤로는 update.py가 새로 올라온 것만 받는다.

  collect  위반유형 필터 21개와 필터 없는 전체 목록을 1쪽부터 마지막 쪽까지 받아 원본 HTML(gz)로 둔다(이어받기 가능).
  build    받아 둔 원본만 읽어 list/decisions.jsonl과 점검 요약 list/summary.json을 만든다(서버 요청 없음).

사이트 특성
- 목록은 쪽당 10건 고정이다.
- 대표위반유형이 비어 있는 행은 유형 필터로 잡히지 않아 필터 없는 전체 목록도 받는다.
- 의결일이 같은 건은 요청마다 순서가 바뀌어 쪽 경계에서 중복·누락이 생긴다. 중복이 난 의결일만 하루 단위로
  다시 받아(최대 4번) 그날 사이트 건수를 다 채운다(보충).
"""
from __future__ import annotations

import gzip
import json
import sys
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

from . import config, site
from .parse import ALL, TYPES, parse_page, row_key, type_label
from .pdfs import read_jsonl as pdfs_read


def _code_dir(raw: Path, code: str) -> Path:
    return raw / ("ALL" if code == ALL else code.replace("*", ""))


def _read_gz(p: Path) -> str:
    return gzip.decompress(p.read_bytes()).decode("utf-8")


def _write_gz(p: Path, body: str) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_bytes(gzip.compress(body.encode("utf-8")))
    tmp.replace(p)


def get_page(op, raw: Path, code: str, page: int, log) -> tuple[list[dict], int]:
    """저장본이 있으면 그걸 읽고, 없으면 받아 저장."""
    p = _code_dir(raw, code) / f"{page:04d}.html.gz"
    if p.exists():
        rows, last = parse_page(_read_gz(p))
        if rows is not None:
            return rows, last
    body, rows, last = site.fetch_list(op, code, page, log=log)
    _write_gz(p, body)
    return rows, last


def collect() -> None:
    P = config.paths()
    log = config.logger(P.list_log, "%H:%M:%S")
    raw = P.list_raw
    op = site.opener()
    log("START 의결서 목록 수집")
    _, last_all = get_page(op, raw, ALL, 1, log)
    rows_last, _ = get_page(op, raw, ALL, last_all, log)
    total_all = (last_all - 1) * 10 + len(rows_last)
    log(f"INFO 필터 없음: {last_all}쪽, 전체 {total_all:,}건")
    plan = {code: get_page(op, raw, code, 1, log)[1] for code, _ in TYPES}
    total_pages = sum(plan.values()) + last_all
    log("INFO 유형별 쪽수 " + ", ".join(f"{c}={n}" for c, n in plan.items()) + f" / 전체 목록 포함 {total_pages:,}쪽")
    jobs = [(code, page) for code, _ in TYPES for page in range(2, plan[code] + 1)]
    jobs += [(ALL, page) for page in range(2, last_all)]
    failed, consec = [], 0
    for n, (code, page) in enumerate(jobs, 1):
        try:
            get_page(op, raw, code, page, log)
            consec = 0
        except Exception as e:  # noqa: BLE001
            failed.append((code, page))
            consec += 1
            log(f"FAIL {code} p{page}: {e}")
            if consec >= 10:
                log("ABORT 연속 10쪽 실패 - 중단(다시 실행하면 이어받음)")
                sys.exit(2)
        if n % 200 == 0:
            log(f"PROGRESS {n:,}/{len(jobs):,}쪽 ({n / len(jobs):.0%})")
    for code, page in list(failed):
        try:
            get_page(op, raw, code, page, log)
            failed.remove((code, page))
        except Exception as e:  # noqa: BLE001
            log(f"FAIL(재시도) {code} p{page}: {e}")
    if failed:
        log(f"DONE_WITH_FAIL 받지 못한 쪽 {len(failed)}개: {failed}")
        sys.exit(1)
    fill_gaps(op, raw, log)
    log(f"DONE 목록 수집 끝 {total_pages:,}쪽 → 다음: python -m kftc list build")


def fill_gaps(op, raw: Path, log) -> None:
    fill = raw / "fill"
    fill.mkdir(parents=True, exist_ok=True)
    done_path = fill / "done.json"  # 다 채운 (유형, 의결일): 다시 실행해도 사이트에 다시 묻지 않음
    done = set(json.loads(done_path.read_text(encoding="utf-8"))) if done_path.exists() else set()
    for code in [c for c, _ in TYPES] + [ALL]:
        rows, _, _ = load_type_rows(raw, code)
        seen = Counter(row_key(r) for r in rows)
        tag = "ALL" if code == ALL else code.replace("*", "")
        dates = sorted({k[3] for k, n in seen.items() if n > 1} - {d.split("|")[1] for d in done if d.startswith(tag + "|")})
        if not dates:
            continue
        log(f"INFO 보충 {code}: 중복 {sum(n - 1 for n in seen.values() if n > 1)}건, 의결일 {len(dates)}개 다시 받기")
        for d in dates:
            got, expected = set(), None
            for rnd in range(1, 5):
                page, last = 1, 1
                while page <= last:
                    body, prow, last = site.fetch_list(op, code, page, d, d, log=log)
                    _write_gz(fill / f"{tag}_{d}_r{rnd}_p{page:02d}.html.gz", body)
                    got |= {row_key(r) for r in prow}
                    if page == last:
                        expected = (last - 1) * 10 + len(prow)
                    page += 1
                if expected is not None and len(got) >= expected:
                    break
            ok = "OK" if expected is not None and len(got) >= expected else "부족"
            log(f"FILL {code} {d}: 그날 {expected}건 중 {len(got)}건 확보({rnd}회) {ok}")
            if ok == "OK":
                done.add(f"{tag}|{d}")
                done_path.write_text(json.dumps(sorted(done), ensure_ascii=False), encoding="utf-8")


def load_type_rows(raw: Path, code: str) -> tuple[list[dict], int, int]:
    out, last_seen = [], 1
    pages = sorted(_code_dir(raw, code).glob("*.html.gz"))
    for p in pages:
        rows, last = parse_page(_read_gz(p))
        last_seen = max(last_seen, last)
        for r in rows or []:
            r["_쪽"] = int(p.name[:4])
            out.append(r)
    return out, last_seen, len(pages)


def load_fill_rows(raw: Path) -> list[tuple[str, dict]]:
    out = []
    fill = raw / "fill"
    for p in sorted(fill.glob("*.html.gz")) if fill.exists() else []:
        c = p.name.split("_")[0]
        code = ALL if c == "ALL" else c + "*"
        rows, _ = parse_page(_read_gz(p))
        out += [(code, r) for r in rows or []]
    return out


def build() -> dict:
    """받아 둔 원본 → decisions.jsonl(의결일 최근순) + summary.json."""
    P = config.paths()
    raw = P.list_raw
    check, by_key, type_of = [], {}, defaultdict(set)
    for code, name in TYPES:
        rows, last, npages = load_type_rows(raw, code)
        expected = (last - 1) * 10 + sum(1 for r in rows if r["_쪽"] == last)
        check.append({"code": code, "name": name, "last_page": last, "pages_saved": npages, "site_count": expected,
                      "rows": len(rows), "unique_first_pass": len({row_key(r) for r in rows})})
        for r in rows:
            by_key.setdefault(row_key(r), r)
            type_of[row_key(r)].add(code)
    all_rows, all_last, all_npages = load_type_rows(raw, ALL)
    total_all = (all_last - 1) * 10 + sum(1 for r in all_rows if r["_쪽"] == all_last)
    all_uniq = {row_key(r) for r in all_rows}
    check.append({"code": ALL, "name": "(필터 없음)", "last_page": all_last, "pages_saved": all_npages,
                  "site_count": total_all, "rows": len(all_rows), "unique_first_pass": len(all_uniq)})
    for code, r in load_fill_rows(raw):  # 하루 단위로 다시 받은 보충분
        k = row_key(r)
        by_key.setdefault(k, r)
        if code == ALL:
            all_uniq.add(k)
        else:
            type_of[k].add(code)
    after = Counter(c for cs in type_of.values() for c in cs)
    after[ALL] = len(all_uniq)
    for c in check:
        c["unique_after_fill"] = after[c["code"]]
        c["complete"] = c["site_count"] == c["unique_after_fill"] and c["last_page"] == c["pages_saved"]
    only_type = set(by_key) - all_uniq  # 유형 목록엔 있는데 전체 목록엔 없는 행(순서 흔들림 점검용)
    for r in all_rows:
        by_key.setdefault(row_key(r), r)

    final = []
    for k, r in by_key.items():
        r = {x: v for x, v in r.items() if not x.startswith("_")}
        r["대표위반유형"], r["유형코드"] = type_label(type_of.get(k, set()))
        r["연도"] = r["의결일"][:4]
        r["전체목록에_있음"] = k in all_uniq
        final.append(r)
    final.sort(key=lambda r: (r["의결일"], r["의결번호"], r["사건번호"]), reverse=True)
    # 갱신(update)이 덧붙인 행은 원본 화면이 raw/update_*에 따로 있다 → 지금 목록 끝에 있던 그대로 둔다
    built = {row_key(r) for r in final}
    kept = [r for r in pdfs_read(P.list_jsonl) if row_key(r) not in built]
    file_cnt = Counter((r["fileId"], r["fileSn"]) for r in final if r["fileId"])
    blno_cnt = Counter(r["의결번호"] for r in final if r["의결번호"])
    for r in final:
        r["같은파일_행수"] = file_cnt.get((r["fileId"], r["fileSn"]), 0)
        r["같은의결번호_행수"] = blno_cnt.get(r["의결번호"], 0)

    P.list_dir.mkdir(parents=True, exist_ok=True)
    tmp = P.list_jsonl.with_suffix(".tmp")
    with tmp.open("w", encoding="utf-8") as f:
        for r in final + kept:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    tmp.replace(P.list_jsonl)
    years = [r["연도"] for r in final if r["연도"]]
    summary = {
        "built": f"{datetime.now():%Y-%m-%d %H:%M}",
        "source": config.LIST_URL,
        "site_total": total_all,
        "rows": len(final),
        "difference": total_all - len(final),
        "years": [min(years), max(years)] if years else [],
        "pdf_files": len(file_cnt),
        "rows_without_pdf": sum(1 for r in final if not r["fileId"]),
        "rows_with_html_view": sum(1 for r in final if r["개방문서"]),
        "files_shared_by_rows": sum(1 for v in file_cnt.values() if v > 1),
        "rows_without_site_type": sum(1 for r in final if not r["유형코드"]),
        "rows_only_in_type_lists": len(only_type),
        "type_checks": check,
        "incomplete_types": [c["code"] for c in check if not c["complete"]],
        "rows_kept_from_updates": len(kept),
    }
    P.list_summary.write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"목록: {P.list_jsonl} ({len(final):,}행, 사이트 전체 {total_all:,}건, 차이 {total_all - len(final):+,})"
          + (f" + 갱신으로 더한 행 {len(kept):,}개 그대로" if kept else ""))
    if summary["incomplete_types"]:
        print("덜 모인 유형:", summary["incomplete_types"], "→ list collect를 다시 실행하세요")
    return summary
