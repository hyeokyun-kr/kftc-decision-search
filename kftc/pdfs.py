"""의결서 PDF 받기.

  plan     list/decisions.jsonl → pdf/files.jsonl(받을 파일·저장 이름). 여러 사건이 같은 PDF(fileId+fileSn)를 쓰면 한 줄에 사건번호를 모두 적는다.
           files.jsonl이 이미 있으면 기존 줄(이름)은 그대로 두고 새 PDF만 덧붙인다(갱신과 같은 규칙)
  collect  files.jsonl대로 받는다(이미 받은 파일은 건너뜀, 이어받기 가능). 실패한 파일은 다음 실행 때 다시 시도
  check    받은 파일 점검(개수·크기·PDF 머리/끝 표시)

저장 이름: pdf/<의결연도>/<의결일>_<의결번호>_<사건명 앞 40자>.pdf (겹치면 파일 번호 끝자리를 붙임)
"""
from __future__ import annotations

import json
import re
import sys
import time
from collections import Counter
from datetime import datetime

from . import config, site


def safe(s: str, n: int) -> str:
    s = re.sub(r'[\\/:*?"<>|\x00-\x1f]', " ", s)
    s = re.sub(r"\s+", " ", s).strip().rstrip(".")
    return s[:n].strip()


def base_name(r: dict) -> str:
    return f"{r['의결일'][:4]}/{r['의결일']}_{safe(r['의결번호'], 20)}_{safe(r['사건명'], 40)}"


def item(rel: str, fid: str, fsn: str, rs: list[dict]) -> dict:
    return {"경로": rel, "fileId": fid, "fileSn": fsn, "의결일": rs[0]["의결일"], "의결번호": rs[0]["의결번호"],
            "사건번호": [x["사건번호"] for x in rs], "사건명": rs[0]["사건명"], "원래파일명": rs[0]["파일명"]}


def read_jsonl(p) -> list[dict]:
    return [json.loads(line) for line in p.open(encoding="utf-8")] if p.exists() else []


def plan() -> None:
    P = config.paths()
    rows = read_jsonl(P.list_jsonl)
    if P.files.exists():
        _, added, attached, _ = plan_incremental(rows)
        print(f"파일목록: {P.files} (새 PDF {len(added):,}개 덧붙임, 사건이 더 붙은 기존 파일 {len(attached):,}개)")
        return
    files: dict = {}
    for r in rows:  # 목록은 의결일 최근순
        if r["fileId"]:
            files.setdefault((r["fileId"], r["fileSn"]), []).append(r)
    used = Counter(base_name(rs[0]) for rs in files.values())
    out = []
    for (fid, fsn), rs in files.items():
        rel = base_name(rs[0])
        if used[rel] > 1:  # 같은 이름이 둘 이상이면 파일 번호 끝자리를 붙여 구분
            rel = f"{rel}_{fid[-6:]}{fsn}"
        out.append(item(rel + ".pdf", fid, fsn, rs))
    assert len({o["경로"] for o in out}) == len(out), "저장 이름이 겹침"
    P.pdf_dir.mkdir(parents=True, exist_ok=True)
    with P.files.open("w", encoding="utf-8") as f:
        for o in out:
            f.write(json.dumps(o, ensure_ascii=False) + "\n")
    print(f"파일목록: {P.files} ({len(out):,}개, 목록 행 {len(rows):,}건)")


def plan_incremental(all_rows: list[dict]) -> tuple[list[dict], list[dict], list[dict], list[dict]]:
    """목록 행 중 파일목록에 없는 PDF(fileId+fileSn)를 덧붙인다. 기존 줄의 이름은 바꾸지 않는다.
    → (전체 항목, 새 항목, 사건이 더 붙은 기존 항목, PDF 없는 행)"""
    P = config.paths()
    items = read_jsonl(P.files)
    by_file = {(o["fileId"], o["fileSn"]): o for o in items}
    used = {config.nfc(o["경로"]).casefold() for o in items}  # 대소문자를 가리지 않는 디스크 대비
    groups, no_file = {}, []
    for r in all_rows:  # 기존(최근순) 다음 새 행(최근순) → 같은 파일이면 첫 행 이름
        if not r["fileId"]:
            no_file.append(r)
            continue
        groups.setdefault((r["fileId"], r["fileSn"]), []).append(r)
    added, attached = [], []
    for (fid, fsn), rs in groups.items():
        if (fid, fsn) in by_file:
            o = by_file[(fid, fsn)]
            more = [r["사건번호"] for r in rs if r["사건번호"] not in o["사건번호"]]
            if more:
                o["사건번호"] = o["사건번호"] + more
                attached.append(o)
            continue
        rel = base_name(rs[0])
        if (rel + ".pdf").casefold() in used or P.pdf(rel + ".pdf").exists():
            rel = f"{rel}_{fid[-6:]}{fsn}"
        used.add((rel + ".pdf").casefold())
        added.append(item(rel + ".pdf", fid, fsn, rs))
    P.pdf_dir.mkdir(parents=True, exist_ok=True)
    if attached:  # 기존 파일에 사건이 더 붙음 → 파일목록 전체를 다시 씀
        tmp = P.files.with_suffix(".tmp")
        with tmp.open("w", encoding="utf-8") as f:
            for o in items + added:
                f.write(json.dumps(o, ensure_ascii=False) + "\n")
        tmp.replace(P.files)
    elif added:
        with P.files.open("a", encoding="utf-8") as f:
            f.write("".join(json.dumps(o, ensure_ascii=False) + "\n" for o in added))
    return items + added, added, attached, no_file


def have(P, o) -> bool:
    p = P.pdf(o["경로"])
    return p.exists() and p.stat().st_size > 0


def collect(limit: int | None = None, items: list[dict] | None = None) -> int:
    """받지 않은 PDF를 받는다(items를 주면 그 가운데서만). → 실패한 파일 수"""
    P = config.paths()
    log = config.logger(P.pdf_log)
    items = read_jsonl(P.files) if items is None else items
    todo = [o for o in items if not have(P, o)]
    if limit:
        todo = todo[:limit]
    log(f"START PDF 받기: 전체 {len(items):,}개 중 남은 {len(todo):,}개" + (f"(시험 {limit}개)" if limit else ""))
    if not todo:
        return 0
    op = site.new_session()
    t0 = time.time()
    done = nbytes = fail = consec = 0
    for o in todo:
        p = P.pdf(o["경로"])
        try:
            op, body = site.fetch_pdf(op, o["fileId"], o["fileSn"], log, P.pdf_dir / "failed_responses")
            p.parent.mkdir(parents=True, exist_ok=True)
            tmp = p.with_suffix(".part")
            tmp.write_bytes(body)
            tmp.replace(p)
            with P.pdf_results.open("a", encoding="utf-8") as f:
                f.write(json.dumps({"경로": o["경로"], "크기": len(body), "끝표시": b"%%EOF" in body[-2048:],
                                    "받은때": f"{datetime.now():%Y-%m-%d %H:%M:%S}"}, ensure_ascii=False) + "\n")
            done += 1
            nbytes += len(body)
            consec = 0
        except Exception as e:  # noqa: BLE001
            fail += 1
            consec += 1
            log(f"FAIL {o['경로']} ({e})")
            if consec >= 10:
                log("ABORT 연속 10개 실패 - 중단(다시 실행하면 이어받음)")
                sys.exit(2)
        if done and done % 500 == 0:
            el = time.time() - t0
            left = (len(todo) - done - fail) * el / done
            log(f"PROGRESS {done:,}/{len(todo):,}개 ({done / len(todo):.0%}) {nbytes / 1e9:.2f}GB, "
                f"개당 {el / done:.1f}초, 남은 시간 약 {left / 3600:.1f}시간")
    el = time.time() - t0
    log(f"DONE 받음 {done:,}개 {nbytes / 1e6:,.0f}MB, 실패 {fail}개, {el / 60:.0f}분"
        + (" → 같은 명령을 다시 실행하면 실패한 것만 다시 받음" if fail else ""))
    return fail


def check() -> dict:
    P = config.paths()
    items = read_jsonl(P.files)
    got = missing = bad_head = no_eof = size = 0
    years = Counter()
    for o in items:
        p = P.pdf(o["경로"])
        if not have(P, o):
            missing += 1
            continue
        got += 1
        n = p.stat().st_size
        size += n
        years[o["의결일"][:4]] += 1
        with p.open("rb") as f:
            head = f.read(4)
            f.seek(max(0, n - 2048))
            tail = f.read()
        bad_head += head != b"%PDF"
        no_eof += b"%%EOF" not in tail
    res = {"files": len(items), "downloaded": got, "missing": missing, "gb": round(size / 1e9, 2),
           "not_pdf_header": bad_head, "no_eof_marker": no_eof}
    print(json.dumps(res, ensure_ascii=False))
    print("연도별(받은 것):", dict(sorted(years.items())))
    return res
