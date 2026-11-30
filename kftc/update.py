"""갱신: 지난 수집 뒤 사이트에 새로 올라온 의결서만 받아 전량 수집과 같은 처리를 한다(한 달에 한 번이면 충분하다).

  python -m kftc update             실제 갱신(아래 1~5를 한 번에)
  python -m kftc update --dry-run   1(목록)만 확인해 새 건을 보여 주고, 파일은 하나도 바꾸지 않음
  python -m kftc update --years 5   목록을 최근 몇 년 치까지 훑을지(기본 3년)

1. 목록: 사이트 의결서 목록(의결일 최근순)을 1쪽부터 훑는다. 의결서는 의결 뒤 몇 달~1년 반 뒤에 올라오는 일이 많아
   (2025~26년 의결 750건: 올라오기까지 중앙 59일, 90%가 166일 안, 최장 634일) 맨 앞쪽만 보면 놓친다 → 최근 N년 치를
   다 훑은 뒤 2쪽 더 보고, '사이트 전체 건수 = 기존 − 사라진 것 + 새 것'이 맞을 때까지 더 내려간다.
   같은 의결일 건은 요청마다 순서가 바뀌므로 중복이 난 날·새 건이 나온 날·안 보인 기존 건의 날은 하루 단위로 다시 받는다.
   새 행의 대표위반유형은 유형 필터 21개로 같은 기간을 받아 붙인다. → list/decisions.jsonl 끝에 새 행만 덧붙임
2. PDF: 새 파일만 pdf/files.jsonl에 덧붙이고 받는다.
3. 글자·대조·가림: 글자를 뽑고, 본문 앞부분에 사건번호·의결번호·회사명이 있는지 보고(없으면 text/review_<날짜>.tsv),
   검은 칠 아래 남은 글자의 자리를 원장에 더한다.
4. 색인: 색인 사본에 새 의결서만 더하고 점검(건수·쪽·글자 합, 새 의결서 본문 검색, 기존 검색 결과, SQLite 점검)이
   모두 통과하면 바꿔 끼운다. 바로 전 판은 decisions_prev_<YYMMDD>.sqlite로 다음 갱신 때까지 둔다.
5. 기록: updates/<YYMMDD>.md

중간에 멈추면 그냥 다시 실행하면 된다: 목록에 이미 넣은 행은 다시 받지 않고, PDF·글자·색인은 빠진 것만 이어서 한다.
"""
from __future__ import annotations

import argparse
import fcntl
import gzip
import json
import os
import re
import shutil
import sqlite3
import sys
import time
from collections import Counter, defaultdict
from datetime import datetime, timedelta

from . import config, index as fi, match, pdfs, redaction, site, text
from .parse import ALL, TYPES, row_key, type_label

MARGIN_PAGES = 2   # 기준일을 넘은 뒤 더 보는 쪽 수(같은 의결일 순서 흔들림 대비)
EXTEND_PAGES = 50  # 건수가 안 맞을 때 한 번에 더 내려가는 쪽 수


class Run:
    def __init__(self, dry: bool):
        self.P = config.paths()
        self.dry = dry
        self.now = datetime.now()
        self.day = f"{self.now:%y%m%d}"
        self.events: list[str] = []
        self.rep: dict = {}
        self.t0 = time.time()
        self.seq = 0
        self.raw_dir = self.P.list_raw / f"update_{self.now:%y%m%d_%H%M}"

    def say(self, msg: str) -> None:
        line = f"[{datetime.now():%H:%M:%S}] {msg}"
        print(line, flush=True)
        self.events.append(line)

    # ============================================================ 1. 목록
    def fetch(self, op, code, page, start=None, end=None):
        body, rows, last = site.fetch_list(op, code, page, start, end, log=self.say)
        if not self.dry:  # 받은 화면 원본 보관(실행마다 따로)
            self.seq += 1
            tag = "ALL" if code == ALL else code.replace("*", "")
            self.raw_dir.mkdir(parents=True, exist_ok=True)
            (self.raw_dir / f"{self.seq:05d}_{tag}_{start or ''}_{end or ''}_p{page:04d}.html.gz").write_bytes(
                gzip.compress(body.encode("utf-8")))
        return rows, last

    def site_total(self, op):
        rows1, last = self.fetch(op, ALL, 1)
        lrows = rows1 if last == 1 else self.fetch(op, ALL, last)[0]
        return rows1, last, (last - 1) * 10 + len(lrows)

    def fetch_day(self, op, code, d):
        """그날 건을 사이트 건수만큼 다 모을 때까지 최대 4번 받는다. → ({키: 행}, 사이트 건수, 다 모음)"""
        got, expected = {}, None
        for _ in range(4):
            page, last = 1, 1
            while page <= last:
                prow, last = self.fetch(op, code, page, d, d)
                for r in prow:
                    got.setdefault(row_key(r), r)
                if page == last:
                    expected = (last - 1) * 10 + len(prow)
                page += 1
            if expected is not None and len(got) >= expected:
                break
        return got, expected, expected is not None and len(got) >= expected

    def scan_list(self, op, known_keys, years):
        """필터 없는 전체 목록을 1쪽부터 훑어 새 행을 찾는다."""
        rows1, last, total = self.site_total(op)
        cutoff = (self.now.date() - timedelta(days=round(365.25 * years))).isoformat()
        self.say(f"LIST 사이트 전체 {total:,}건({last:,}쪽), 기존 목록 {len(known_keys):,}건 → 차이 {total - len(known_keys):+,}. "
                 f"의결일 {cutoff} 이후를 다 훑음")
        seen, cnt, filled, short_days = {}, Counter(), set(), []

        def take(rows, count=True):
            for r in rows:
                k = row_key(r)
                cnt[k] += count
                seen.setdefault(k, r)
            return min((r["의결일"] for r in rows), default="")

        p = 1
        oldest = take(rows1)
        extra, rescanned = None, False
        while p < last:
            if oldest < cutoff:
                extra = MARGIN_PAGES if extra is None else extra
                if extra == 0:
                    break
                extra -= 1
            p += 1
            rows, _ = self.fetch(op, ALL, p)
            oldest = take(rows) or oldest
            if p % 25 == 0:
                self.say(f"LIST {p}쪽까지(의결일 {oldest}까지)")
        while True:
            lo = oldest  # 이 날짜보다 뒤(>)는 빠짐없이 봤다고 본다(이 날짜 건은 다음 쪽으로 이어질 수 있음)
            dup = {k[3] for k, n in cnt.items() if n > 1}
            new_d = {k[3] for k in seen if k not in known_keys}
            miss_d = {k[3] for k in known_keys if k[3] > lo and k not in seen}
            todo = sorted((dup | new_d | miss_d) - filled, reverse=True)
            if todo:
                self.say(f"LIST 하루 단위로 다시 받기 {len(todo)}일(중복 {len(dup - filled)}·새 건 {len(new_d - filled)}·"
                         f"안 보인 기존 건 {len(miss_d - filled)})")
            for d in todo:
                got, exp, ok = self.fetch_day(op, ALL, d)
                for k, r in got.items():
                    seen.setdefault(k, r)
                filled.add(d)
                if not ok:
                    short_days.append(f"{d}: 사이트 {exp}건 중 {len(got)}건")
            new = [k for k in seen if k not in known_keys]
            removed = [k for k in known_keys if k[3] > lo and k not in seen]
            unexplained = total - (len(known_keys) - len(removed) + len(new))
            if unexplained == 0 or p >= last:
                break
            _, last, total2 = self.site_total(op)
            if total2 != total:
                self.say(f"LIST 훑는 사이 사이트 건수가 바뀜 {total:,} → {total2:,}" + ("" if rescanned else " → 훑은 쪽을 한 번 더 봄"))
                total = total2
                if not rescanned:
                    rescanned = True
                    for q in range(1, p + 1):
                        take(self.fetch(op, ALL, q)[0], count=False)
                    continue
            self.say(f"LIST 건수가 {unexplained:+}건 안 맞음 → {EXTEND_PAGES}쪽 더 내려감(지금 {p}쪽, 의결일 {lo})")
            for _ in range(EXTEND_PAGES):
                if p >= last:
                    break
                p += 1
                rows, _ = self.fetch(op, ALL, p)
                oldest = take(rows) or oldest
        self.rep.update({"site_total": total, "known": len(known_keys), "pages_scanned": p, "pages_total": last,
                         "scanned_from": lo, "removed": removed, "unexplained": unexplained, "day_refetch": len(filled),
                         "short_days": short_days})
        self.say(f"LIST 전체 목록 {p}쪽·하루 단위 {len(filled)}일 → 새 행 {len(new)}건, 사이트에서 안 보이는 기존 행 "
                 f"{len(removed)}건, 건수 차이 {unexplained:+}")
        return {k: seen[k] for k in new}, cutoff

    def assign_types(self, op, new_rows, cutoff):
        """새 행의 대표위반유형: 유형 필터 21개로 새 행이 있는 기간(기준일보다 오래된 날은 하루씩)을 받아 어느 목록에 있는지 본다."""
        dates = sorted({r["의결일"] for r in new_rows.values()})
        near = [d for d in dates if d >= cutoff]
        far = [d for d in dates if d < cutoff]
        type_of, found_all, warn = defaultdict(set), {}, []
        for code, _ in TYPES:
            found = {}
            if near:
                cnt, p, last, expected = Counter(), 1, 1, None
                while p <= last:
                    prow, last = self.fetch(op, code, p, near[0], near[-1])
                    for r in prow:
                        k = row_key(r)
                        cnt[k] += 1
                        found.setdefault(k, r)
                    if p == last:
                        expected = (last - 1) * 10 + len(prow)
                    p += 1
                for d in sorted({k[3] for k, n in cnt.items() if n > 1}):
                    got, _, _ = self.fetch_day(op, code, d)
                    for k, r in got.items():
                        found.setdefault(k, r)
                if expected is not None and len(found) < expected:
                    warn.append(f"{code} {near[0]}~{near[-1]}: 사이트 {expected}건 중 {len(found)}건")
            for d in far:
                got, _, _ = self.fetch_day(op, code, d)
                found.update(got)
            for k, r in found.items():
                type_of[k].add(code)
                found_all.setdefault(k, r)
        self.rep["type_warnings"] = warn
        return type_of, found_all, (near[0], near[-1]) if near else None

    @staticmethod
    def finalize(new_rows, type_of, in_all, known):
        """전량 수집(listing.build)과 같은 열로 새 행을 만든다(의결일 최근순)."""
        allrows = known + list(new_rows.values())
        file_cnt = Counter((r["fileId"], r["fileSn"]) for r in allrows if r["fileId"])
        blno_cnt = Counter(r["의결번호"] for r in allrows if r["의결번호"])
        out = []
        for k, r in new_rows.items():
            r = {x: v for x, v in r.items() if not x.startswith("_")}
            r["대표위반유형"], r["유형코드"] = type_label(type_of.get(k, set()))
            r["연도"] = r["의결일"][:4]
            r["전체목록에_있음"] = k in in_all
            r["같은파일_행수"] = file_cnt.get((r["fileId"], r["fileSn"]), 0)
            r["같은의결번호_행수"] = blno_cnt.get(r["의결번호"], 0)
            out.append(r)
        out.sort(key=lambda r: (r["의결일"], r["의결번호"], r["사건번호"]), reverse=True)
        return out

    def step_list(self, years):
        known = pdfs.read_jsonl(self.P.list_jsonl)
        if not known:
            raise SystemExit("목록이 없습니다. 처음에는 전량 수집부터: python -m kftc list collect && python -m kftc list build")
        known_keys = {row_key(r) for r in known}
        op = site.opener()
        new_rows, cutoff = self.scan_list(op, known_keys, years)
        in_all = set(new_rows)
        type_of = {}
        if new_rows:
            type_of, found_types, win = self.assign_types(op, new_rows, cutoff)
            if win:  # 유형 목록에만 나오고 전체 목록엔 안 나온 새 행도 넣는다
                for k, r in found_types.items():
                    if k not in known_keys and k not in new_rows and win[0] <= k[3] <= win[1]:
                        new_rows[k] = r
                        self.say(f"LIST 유형 목록에만 있는 새 행: {r['의결번호']} {r['사건명'][:30]}")
        rows = self.finalize(new_rows, type_of, in_all, known)
        gone = {(k[0], k[1]) for k in self.rep["removed"]}
        self.rep["replaced"] = [r for r in rows if (r["사건번호"], r["의결번호"]) in gone]
        self.rep["new_rows"] = rows
        if rows and not self.dry:
            with self.P.list_jsonl.open("a", encoding="utf-8") as f:
                f.write("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows))
        self.say(f"LIST 새 행 {len(rows)}건" + (" → decisions.jsonl에 덧붙임" if rows and not self.dry else ""))
        return known + rows

    # ============================================================ 2. 파일목록·PDF·글자
    def step_plan(self, all_rows):
        """목록 행 중 파일목록에 없는 PDF를 덧붙인다(기존 이름은 그대로, pdfs.plan_incremental)."""
        items, added, attached, no_file = pdfs.plan_incremental(all_rows)
        self.rep.update({"new_files": added, "attached": attached, "rows_without_pdf": len(no_file)})
        self.say(f"PLAN 새 PDF {len(added)}개, 기존 파일에 사건이 붙은 것 {len(attached)}개, PDF 없는 행 {len(no_file)}건")
        return items, attached

    def indexed_paths(self):
        if not self.P.index.exists():
            raise SystemExit("색인이 없습니다. 처음에는 python -m kftc index 로 전체 색인부터 만드세요.")
        con = sqlite3.connect(f"file:{self.P.index}?mode=ro", uri=True)
        try:
            return {p for (p,) in con.execute("SELECT 경로 FROM decisions")}
        finally:
            con.close()

    def step_pdf_text(self, pending):
        P = self.P
        no_pdf = [o for o in pending if not pdfs.have(P, o)]
        if no_pdf:  # 이번에 색인할 것만 받는다(공간을 아끼려고 지운 옛 PDF는 다시 받지 않음)
            self.say(f"PDF {len(no_pdf)}개 받기(로그 pdf/log.txt)")
            try:
                n_fail = pdfs.collect(items=no_pdf)
                if n_fail:
                    self.say(f"PDF {n_fail}개 받지 못함 → 다음 갱신 때 다시")
            except SystemExit as e:
                self.say(f"PDF 받기가 연속 실패로 멈춤(종료 코드 {e.code})")
        fails = [o for o in no_pdf if not pdfs.have(P, o)]
        got = [o for o in no_pdf if o not in fails]
        bad = []
        for o in got:  # 받은 파일 머리·끝 표시
            b = P.pdf(o["경로"]).read_bytes()
            if not (b[:4] == b"%PDF" and b"%%EOF" in b[-2048:]):
                bad.append(o["경로"])
        self.rep.update({"pdf_got": len(got), "pdf_failed": [o["경로"] for o in fails], "pdf_bad_markers": bad})
        no_txt = [o for o in pending if o not in fails and not P.text(o["경로"]).exists()]
        if no_txt:
            self.say(f"TEXT {len(no_txt)}개 글자 뽑기(로그 text/log.txt)")
            text.run(items=no_txt)
        self.rep["text_failed"] = [o["경로"] for o in pending if o not in fails and not P.text(o["경로"]).exists()]
        return [o for o in pending if P.text(o["경로"]).exists()]

    def step_check(self, ready):
        status, notes, problems = {}, {}, []
        for o in ready:
            raw = self.P.text(o["경로"]).read_text(encoding="utf-8", errors="ignore")
            found, n_body = match.judge(o, raw)
            notes[o["경로"]] = (found or "못 찾음", raw.count("=== p."))
            if found:
                status[o["경로"]] = "정상"
            else:
                status[o["경로"]] = match.PROBLEM
                problems.append((o, f"글자 {n_body:,}자"))
        if problems and not self.dry:
            self.rep["review_file"] = match.write_review(problems, self.day)
        self.rep.update({"match_notes": notes, "review": [o["경로"] for o, _ in problems]})
        self.say(f"CHECK 사건 대조 {len(ready)}개: 정상 {len(ready) - len(problems)}, 확인 필요 {len(problems)}")
        return status

    def step_redaction(self, ready):
        """가림 점검. 점검하지 못한 파일은 이번 색인에서 빼고 다음 갱신 때 다시 한다. → 색인할 항목"""
        if not ready:
            return ready
        res = redaction.add([o["경로"] for o in ready])
        self.rep["redaction"] = res
        bad = {config.nfc(p) for p in res["failed"] + res["no_text"]}
        self.say(f"REDACT 가림 점검 {res['scanned']}개: 검은 칠 아래 글자가 남은 파일 {res['files_with_hidden_text']}개"
                 + (f", 점검 못 함 {len(bad)}(이번 색인에서 뺌)" if bad else "")
                 + (f", 자리 확인 안 됨 {res['mismatch']}묶음(그 쪽은 본문을 넣지 않음)" if res["mismatch"] else "")
                 + (f", 스캐너 오류 {res['errors']}" if res["errors"] else ""))
        return [o for o in ready if config.nfc(o["경로"]) not in bad]

    # ============================================================ 4. 색인
    @staticmethod
    def counts(con):
        q = lambda s: con.execute(s).fetchone()[0]  # noqa: E731
        return {"docs": q("SELECT count(*) FROM decisions"), "pages": q("SELECT count(*) FROM page"),
                "chars": q("SELECT coalesce(sum(글자수),0) FROM decisions"),
                "problems": q("SELECT count(*) FROM decisions WHERE 상태!='정상'"),
                "max_id": q("SELECT coalesce(max(id),0) FROM decisions"), "max_rowid": q("SELECT coalesce(max(rowid),0) FROM page")}

    @staticmethod
    def fts_docs(con, word):
        return {d for (d,) in con.execute(
            "SELECT DISTINCT page.doc FROM pg JOIN page ON page.rowid = pg.rowid WHERE pg MATCH ?", (f'"{word}"*',))}

    @staticmethod
    def long_words(body, n=3):
        """그 의결서 첫 쪽에서 찾기 시험에 쓸 긴 낱말 n개(색인과 같이 글자·숫자만 이어진 것, ■ 제외)."""
        words = {w for w in re.findall(r"[^\W_]+", body[:3000]) if not w.isdigit()}
        return sorted(words, key=lambda w: (-len(w), w))[:n]

    def step_index(self, ready, status, all_rows, attached):
        P = self.P
        if not ready and not attached:
            self.say("INDEX 새로 넣을 의결서 없음 → 색인은 그대로")
            return True
        by_file = defaultdict(list)
        for r in all_rows:
            by_file[(r["fileId"], r["fileSn"])].append(r)
        build = P.index.with_suffix(".building")
        t = time.time()
        shutil.copyfile(P.index, build)
        self.say(f"INDEX 색인 사본 만듦({P.index.stat().st_size / 1e6:,.0f}MB, {time.time() - t:.0f}초)")
        con = sqlite3.connect(build)
        before = self.counts(con)
        old_hit = len(self.fts_docs(con, "공정거래위원회"))
        i, rowid = before["max_id"], before["max_rowid"]
        for k in fi.MASK:
            fi.MASK[k] = 0
        added_pages = added_chars = 0
        inserted = []
        for o in ready:
            i += 1
            rowid, np_, nc = fi.insert_doc(con, i, o, by_file[(o["fileId"], o["fileSn"])], status[o["경로"]], rowid)
            added_pages += np_
            added_chars += nc
            inserted.append((i, o, np_))
        for o in attached:  # 기존 의결서에 사건이 더 붙은 경우: 사건번호·유형 고쳐 씀
            rs = by_file[(o["fileId"], o["fileSn"])]
            con.execute("UPDATE decisions SET 사건번호=?, 대표위반유형=?, 대표조치유형=? WHERE 경로=?", (
                ", ".join(o["사건번호"]), " / ".join(sorted({x["대표위반유형"] for x in rs if x.get("대표위반유형")})),
                " / ".join(sorted({x["대표조치유형"] for x in rs if x.get("대표조치유형")})), o["경로"]))
        info = dict(con.execute("SELECT k, v FROM info").fetchall())
        if fi.MASK["뺀쪽"]:
            info["가림_갱신"] = (info.get("가림_갱신", "") + "; " if info.get("가림_갱신") else "") + \
                f"{self.now:%Y-%m-%d} 맞지 않아 뺀 쪽 {fi.MASK['뺀쪽']}"
        after = self.counts(con)
        hist = (info.get("갱신", "") + "; " if info.get("갱신") else "") + f"{self.now:%Y-%m-%d} +{len(ready)}"
        info.update({"만든때": f"{self.now:%Y-%m-%d %H:%M}", "의결서수": str(after["docs"]), "목록행수": str(len(all_rows)),
                     "쪽수": str(after["pages"]), "글자수": str(after["chars"]), "사이트문제": str(after["problems"]), "갱신": hist})
        con.executemany("INSERT OR REPLACE INTO info VALUES (?,?)", info.items())
        con.commit()
        checks = []  # 하나라도 틀리면 바꿔 끼우지 않음

        def chk(name, ok, detail=""):
            checks.append((name, bool(ok), detail))

        chk("의결서 수 = 이전 + 새로 넣은 것", after["docs"] == before["docs"] + len(ready),
            f"{before['docs']:,} + {len(ready)} = {after['docs']:,}")
        chk("쪽 수 = 이전 + 새 쪽", after["pages"] == before["pages"] + added_pages,
            f"{before['pages']:,} + {added_pages} = {after['pages']:,}")
        chk("글자 수 = 이전 + 새 글자", after["chars"] == before["chars"] + added_chars,
            f"{before['chars']:,} + {added_chars:,} = {after['chars']:,}")
        chk("색인에 같은 파일이 두 번 없음", con.execute(
            "SELECT count(*) FROM (SELECT 경로 FROM decisions GROUP BY 경로 HAVING count(*) > 1)").fetchone()[0] == 0)
        miss = []
        for i_, o, np_ in inserted:
            if not np_:
                continue
            got = con.execute("SELECT count(*) FROM page WHERE doc=?", (i_,)).fetchone()[0]
            first = fi.split_pages(P.text(o["경로"]).read_text(encoding="utf-8", errors="ignore"),
                                   redaction.load().get(config.nfc(o["경로"])))  # 색인에 실제로 들어간(가린 뒤) 글에서 고른다
            words = self.long_words(first[0][1]) if first else []
            if got != np_ or (words and not any(i_ in self.fts_docs(con, w) for w in words)):
                miss.append(o["경로"])
        chk("새 의결서마다 쪽이 다 들어가고 본문 낱말로 찾아짐", not miss, ", ".join(miss[:5]))
        new_hit = len(self.fts_docs(con, "공정거래위원회"))
        chk("기존 검색 결과가 줄지 않음('공정거래위원회')", new_hit >= old_hit, f"{old_hit:,} → {new_hit:,}건")
        qc = con.execute("PRAGMA quick_check").fetchone()[0]
        chk("SQLite 구조 점검(quick_check)", qc == "ok", qc)
        con.close()
        self.rep["index"] = {"before": before, "after": after, "checks": checks}
        if not all(ok for _, ok, _ in checks):
            bad = P.index.with_name(f"decisions_failed_{self.day}.sqlite")
            build.replace(bad)
            self.say(f"INDEX 점검 실패 → 색인은 그대로 두고 만든 사본은 {bad.name}로 남김")
            return False
        backup = P.index.with_name(f"decisions_prev_{self.day}.sqlite")
        if backup.exists():
            backup = P.index.with_name(f"decisions_prev_{self.day}_{self.now:%H%M}.sqlite")
        os.replace(P.index, backup)
        os.replace(build, P.index)
        old = [p for p in P.index.parent.iterdir()
               if config.nfc(p.name).startswith("decisions_prev_") and config.nfc(p.name) != config.nfc(backup.name)]
        for p in old:  # 이전 갱신 때 남긴 것은 지움(바로 전 것 하나만 둠)
            p.unlink()
        self.rep["index"]["backup"] = backup.name
        self.say(f"INDEX 색인 바꿔 끼움: 의결서 {before['docs']:,} → {after['docs']:,}, 쪽 {before['pages']:,} → {after['pages']:,}")
        return True

    # ============================================================ 5. 기록
    def report(self, done: bool) -> list[str]:
        el = int(time.time() - self.t0)
        R = self.rep
        rows = R.get("new_rows", [])
        L = [f"# 의결서 갱신 {self.now:%Y-%m-%d}" + ("" if done else " (중간에 멈춤 — 다시 실행하면 이어서 함)"), "",
             f"- 실행: {self.now:%Y-%m-%d %H:%M} ~ {datetime.now():%H:%M}, 걸린 시간 {el // 60}분 {el % 60}초, "
             f"사이트 요청 목록 {site.REQUESTS['list']:,}번·PDF {site.REQUESTS['pdf']:,}번", ""]
        if "site_total" in R:
            L += ["## 1. 목록", "",
                  f"- 사이트 전체 {R['site_total']:,}건 = 기존 {R['known']:,} − 사이트에서 안 보이는 기존 행 {len(R['removed'])} "
                  f"+ 새 행 {len(rows)} " + ("→ **맞음**" if R["unexplained"] == 0 else f"→ **{R['unexplained']:+}건 안 맞음**"),
                  f"- 훑은 범위: 전체 목록 {R['pages_scanned']:,}/{R['pages_total']:,}쪽(의결일 {R['scanned_from']} 이후), "
                  f"하루 단위 다시 받기 {R['day_refetch']}일"]
            if R.get("short_days"):
                L.append(f"- 하루 단위로 4번 받아도 덜 모인 날: {'; '.join(R['short_days'])}")
            if R.get("type_warnings"):
                L.append(f"- 유형 목록 덜 모임: {'; '.join(R['type_warnings'])}")
            for k in R["removed"]:
                L.append(f"- 사이트에서 안 보이는 기존 행(목록엔 그대로 둠): {k[3]} {k[1]} {k[0]} {k[2][:40]}")
            for r in R.get("replaced", []):
                L.append(f"- 같은 사건·의결번호로 새로 올라온 행(파일 교체로 보임): {r['의결번호']} {r['사건번호']}")
            if rows:
                L += ["", "| 의결일 | 의결번호 | 사건명 | 대표위반유형 |", "| --- | --- | --- | --- |"]
                L += [f"| {r['의결일']} | {r['의결번호']} | {r['사건명'][:45]} | {r['대표위반유형']} |" for r in rows]
            L.append("")
        if "new_files" in R:
            L += ["## 2. PDF·글자·대조·가림", "",
                  f"- 새 PDF {len(R['new_files'])}개, 받음 {R.get('pdf_got', 0)}개, 실패 {len(R.get('pdf_failed', []))}개, "
                  f"글자 못 뽑음 {len(R.get('text_failed', []))}개"]
            if R.get("pdf_bad_markers"):
                L.append(f"- PDF 머리(%PDF)·끝(%%EOF) 표시가 없는 것: {R['pdf_bad_markers']}")
            for p in R.get("pdf_failed", []) + R.get("text_failed", []):
                L.append(f"- 실패: {p} (다음 실행 때 다시 시도)")
            for o in R.get("attached", []):
                L.append(f"- 기존 파일에 사건이 더 붙음: {o['경로']} → {', '.join(o['사건번호'])}")
            rv = R.get("review", [])
            L.append(f"- 본문 대조(사건번호·의결번호·회사명): 확인 필요 {len(rv)}개"
                     + (f" → `{os.path.basename(R['review_file'])}`" if R.get("review_file") else ""))
            L += [f"  - {p}" for p in rv]
            g = R.get("redaction")
            if g:
                L.append(f"- 가림 점검 {g['scanned']}개: 검은 칠 아래 글자가 남은 파일 {g['files_with_hidden_text']}개 → 색인에는 ■로 넣음"
                         + (f", 자리 확인 안 됨 {g['mismatch']}묶음(그 쪽 본문은 넣지 않음)" if g["mismatch"] else ""))
                for p in g["failed"] + g["no_text"]:
                    L.append(f"  - 점검 못 함(이번 색인에서 뺌, 다음 갱신 때 다시): {p}")
            L.append("")
        ix = R.get("index")
        if ix:
            b, a = ix["before"], ix["after"]
            L += ["## 3. 검색 색인", "",
                  f"- 의결서 {b['docs']:,} → {a['docs']:,}, 쪽 {b['pages']:,} → {a['pages']:,}, 글자 {b['chars']:,} → {a['chars']:,}"]
            L += [f"- {'통과' if ok else '**실패**'}: {name}" + (f" ({d})" if d else "") for name, ok, d in ix["checks"]]
            if ix.get("backup"):
                L.append(f"- 이전 색인은 `index/{ix['backup']}`로 다음 갱신 때까지 둠")
            L.append("")
        L += ["## 진행 기록", "", "```"] + self.events + ["```", ""]
        if not self.dry:
            self.P.updates.mkdir(parents=True, exist_ok=True)
            self.logfile.write_text("\n".join(L), encoding="utf-8")
        return L


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="python -m kftc update", description="새로 올라온 의결서만 받아 색인에 더한다")
    ap.add_argument("--dry-run", action="store_true", help="목록만 확인하고 파일은 바꾸지 않음")
    ap.add_argument("--years", type=float, default=3, help="목록을 최근 몇 년 치까지 훑을지(기본 3)")
    a = ap.parse_args(argv)
    R = Run(a.dry_run)
    R.P.updates.mkdir(parents=True, exist_ok=True)
    lock_path = R.P.updates / ".running"
    lock = lock_path.open("w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        print("갱신이 이미 돌고 있습니다(다른 창). 끝난 뒤 다시 실행하세요.")
        sys.exit(1)
    n = 1
    R.logfile = R.P.updates / f"{R.day}.md"
    while R.logfile.exists():
        n += 1
        R.logfile = R.P.updates / f"{R.day}_{n}.md"
    R.say("START 의결서 갱신" + (" (목록만 확인, 파일 안 바꿈)" if R.dry else ""))
    done = False
    try:
        all_rows = R.step_list(a.years)
        if R.dry:
            for r in R.rep["new_rows"]:
                print(f"  {r['의결일']} {r['의결번호']:<14} {r['대표위반유형']:<16} {r['사건명'][:50]}")
            done = True
            return
        R.report(False)
        plan_items, attached = R.step_plan(all_rows)
        idx = R.indexed_paths()
        pending = [o for o in plan_items if o["경로"] not in idx]
        R.say(f"색인에 아직 없는 파일 {len(pending)}개")
        ready = R.step_pdf_text(pending) if pending else []
        R.report(False)
        status = R.step_check(ready)
        ready = R.step_redaction(ready)
        done = R.step_index(ready, status, all_rows, attached)
    except Exception as e:  # noqa: BLE001
        R.say(f"ERROR {type(e).__name__}: {e}")
        raise
    finally:
        R.say(f"END {'끝' if done else '멈춤'}")
        L = R.report(done)
        if not R.dry:
            print("\n".join(x for x in L[:L.index("## 진행 기록")] if x))
            print(f"\n기록: {R.logfile}")
        lock.close()
        lock_path.unlink(missing_ok=True)
