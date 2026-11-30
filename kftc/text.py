"""받아 둔 PDF에서 글자 뽑기(서버 요청 없음). macOS PDFKit을 쓰는 작은 Swift 도구를 처음 한 번 컴파일한다.

  run    받은 PDF 중 txt가 없는 것만 뽑는다(이어하기 가능, 동시 4개)
  check  결과 점검: 실패·글자가 거의 없는(스캔 이미지로 보이는) 파일 수

저장: text/<연도>/<PDF와 같은 이름>.txt (쪽마다 "=== p.N ===" 머리줄, 그 뒤 PDFKit page.string 그대로 + 줄바꿈)
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import threading
from collections import Counter
from pathlib import Path

from . import config
from .pdfs import read_jsonl

SWIFT = Path(__file__).resolve().parent / "swift"
FEW = 200  # 쪽당 글자가 이보다 적으면 '글자 거의 없음'(스캔 이미지 의심)
WORKERS = 4


def tool(name: str) -> Path:
    """bin/<name>이 없거나 소스보다 오래됐으면 swiftc로 컴파일한다."""
    P = config.paths()
    src = SWIFT / f"{name}.swift"
    out = P.bin / name
    if out.exists() and out.stat().st_mtime >= src.stat().st_mtime:
        return out
    if sys.platform != "darwin" or not shutil.which("swiftc"):
        raise SystemExit("글자 뽑기와 가림 점검은 macOS PDFKit을 씁니다: macOS에서 Xcode Command Line Tools"
                         "(xcode-select --install)를 설치한 뒤 다시 실행하세요.")
    out.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["swiftc", "-O", str(src), "-o", str(out)], check=True)
    return out


def run(limit: int | None = None, items: list[dict] | None = None) -> Counter:
    P = config.paths()
    log = config.logger(P.text_log)
    binary = tool("pdf_text_batch")
    items = read_jsonl(P.files) if items is None else items
    pairs = []
    for o in items:
        p, t = P.pdf(o["경로"]), P.text(o["경로"])
        if p.exists() and p.stat().st_size > 0 and not t.exists():
            pairs.append((p, t))
    if limit:
        pairs = pairs[:limit]
    log(f"START 글자 뽑기: 받은 PDF 중 남은 {len(pairs):,}개, 동시 {WORKERS}개")
    cnt: Counter = Counter()
    if not pairs:
        return cnt
    lists, procs = [], []
    for i in range(WORKERS):
        chunk = pairs[i::WORKERS]
        if not chunk:
            continue
        with tempfile.NamedTemporaryFile("w", suffix=".tsv", delete=False, encoding="utf-8") as f:
            for p, t in chunk:
                f.write(f"{p}\t{t}\n")
            lists.append(f.name)
        procs.append(subprocess.Popen([str(binary), f.name], stdout=subprocess.PIPE, text=True))
    lock = threading.Lock()
    base = config.nfc(str(P.pdf_dir)) + "/"

    def drain(proc, out):
        for line in proc.stdout:
            st, pages, chars, pdf = line.rstrip("\n").split("\t", 3)
            pdf = config.nfc(pdf)
            rel = pdf[len(base):] if pdf.startswith(base) else pdf
            with lock:
                cnt["n"] += 1
                cnt[st] += 1
                out.write(json.dumps({"경로": rel, "상태": st, "쪽수": int(pages), "글자수": int(chars)},
                                     ensure_ascii=False) + "\n")
                if st == "FAIL":
                    log(f"FAIL {rel}")
                if cnt["n"] % 2000 == 0:
                    log(f"PROGRESS {cnt['n']:,}/{len(pairs):,}개")

    P.text_dir.mkdir(parents=True, exist_ok=True)
    with P.text_results.open("a", encoding="utf-8") as out:
        threads = [threading.Thread(target=drain, args=(p, out)) for p in procs]
        for th in threads:
            th.start()
        for th in threads:
            th.join()
    for p in procs:
        p.wait()
    for name in lists:
        Path(name).unlink(missing_ok=True)
    log(f"DONE 글자 뽑기 {cnt['OK']:,}개, 실패 {cnt['FAIL']}개")
    return cnt


def check() -> dict:
    P = config.paths()
    rows = {}
    for r in read_jsonl(P.text_results):
        if r["상태"] != "SKIP":
            rows[r["경로"]] = r
    few = [r for r in rows.values() if r["상태"] == "OK" and r["글자수"] < FEW * max(r["쪽수"], 1)]
    res = {"extracted": len(rows), "failed": sum(1 for r in rows.values() if r["상태"] == "FAIL"),
           "few_chars": len(few), "pages": sum(r["쪽수"] for r in rows.values()),
           "chars": sum(r["글자수"] for r in rows.values())}
    print(json.dumps(res, ensure_ascii=False))
    return res
