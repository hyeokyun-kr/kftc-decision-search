"""검은 칠(가림) 점검과 가림 원장.

공개된 PDF 중에는 글자층을 남긴 채 위에 검은 사각형만 덮은 것이 있다. 글자 뽑기는 검은 칠을 보지 못해 가린 금액·이름이
색인과 검색 결과에 그대로 나온다. swift/pdf_redaction_scan이 쪽을 그림으로 그려 꽉 찬 검은 사각형 아래 글자의 자리를 찾고,
이 파일이 그 자리를 원장으로 모은다. 색인(index.py)은 원장의 자리를 ■로 바꿔 넣는다.

원장에는 가려진 글자를 저장하지 않는다. 쪽·위치·길이와 그 쪽 글 전체의 지문(SHA-256 앞 16자리)만 둔다.
점검할 때 스캐너가 알려 준 글자가 글자 파일의 같은 자리와 같은지 확인한다(같지 않으면 지문 칸에 '-').

실패하면 숨긴다:
  - 한 쪽에 확인 안 된 자리('-')가 하나라도 있거나, 쪽 지문이 지금 글자 파일과 다르면 그 쪽 본문은 색인에 넣지 않는다(WITHHELD).
  - 점검 기록(scanned.tsv)이 없는 의결서는 본문을 넣지 않는다(index.py).
  - 스캐너가 끝 줄(D)을 내지 못한 파일은 점검하지 못한 것으로 친다.

  redaction/ledger.tsv   경로·쪽·시작·길이(page.string의 UTF-16 위치)·쪽지문·덮인비율
  redaction/scanned.tsv  점검한 파일마다 한 줄: 경로·쪽수·검은 사각형 있는 쪽 수·가린 글자 수·걸린 초
"""
from __future__ import annotations

import hashlib
import json
import re
import subprocess
import tempfile
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from . import config
from .pdfs import read_jsonl

L_HEAD = "경로\t쪽\t시작\t길이\t쪽지문\t덮인비율\n"
S_HEAD = "경로\t쪽수\t상자쪽수\t가린글자수\t초\n"
WITHHELD = "■ (이 쪽 본문은 넣지 않음: 검은 칠 점검 결과와 글자 파일이 맞지 않음. kftc redact 뒤 kftc index를 다시 실행)"
_PAGE = re.compile(r"=== p\.(\d+) ===\n")


def page_texts(raw: str) -> dict[int, str]:
    """글자 파일 → {쪽: page.string}. 파일은 쪽마다 page.string 뒤에 줄바꿈 하나를 붙여 썼다(pdf_text_batch)."""
    parts = _PAGE.split(raw)
    out = {}
    for k in range(1, len(parts), 2):
        body = parts[k + 1]
        out[int(parts[k])] = body[:-1] if body.endswith("\n") else body
    return out


def fingerprint(page_text: str) -> str:
    return hashlib.sha256(page_text.encode("utf-8")).hexdigest()[:16]


def _u16(page_text: str):
    """UTF-16 자리(시작, 길이) → 파이썬 자리(시작, 끝). 한 글자가 UTF-16 두 칸인 글자(BMP 밖) 가운데를 가리키면
    그 글자 전체를 덮도록 넓힌다. 범위를 벗어나면 (None, None)."""
    units = []  # UTF-16 칸마다 몇 번째 글자인지
    for k, c in enumerate(page_text):
        units.append(k)
        if ord(c) > 0xFFFF:
            units.append(k)

    def conv(s: int, n: int):
        if s < 0 or n <= 0 or s + n > len(units):
            return None, None
        return units[s], units[s + n - 1] + 1

    return conv


def apply(page_text: str, spans: list[tuple[int, int]], fps, unverified: bool = False) -> tuple[str, int, bool]:
    """쪽 글(page.string 그대로)에서 원장 자리의 공백 아닌 글자를 ■로 바꾼다. → (바꾼 글, 바꾼 묶음 수, 뺐는가)
    fps = 그 쪽 원장 줄들의 쪽지문(문자열 하나 또는 집합). 확인 안 된 자리가 있거나 지문이 맞지 않으면 쪽 전체를 WITHHELD로."""
    if not spans:
        return page_text, 0, False
    fps = {fps} if isinstance(fps, str) else set(fps)
    if unverified or fps != {fingerprint(page_text)}:
        return WITHHELD, 0, True
    conv = _u16(page_text)
    chars = list(page_text)
    for s, n in spans:
        a, b = conv(s, n)
        if a is None:
            return WITHHELD, 0, True
        for k in range(a, b):
            if not chars[k].isspace():
                chars[k] = "■"
    return "".join(chars), len(spans), False


def _scan_raw(abs_paths: list[str], jobs: int) -> tuple[list[str], list[str]]:
    """스캐너를 jobs개로 나눠 돌린다. → (출력 줄, 비정상 종료한 묶음의 오류 메시지)"""
    from .text import tool
    binary = tool("pdf_redaction_scan")
    chunks = [abs_paths[k::jobs] for k in range(jobs) if abs_paths[k::jobs]]

    def one(chunk):
        with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False, encoding="utf-8") as t:
            t.write("\n".join(chunk) + "\n")
        try:
            r = subprocess.run([str(binary), t.name], capture_output=True, text=True)
            err = [] if r.returncode == 0 else [f"스캐너 종료 코드 {r.returncode}: {r.stderr.strip()[-300:]}"]
            return r.stdout.splitlines(), err
        finally:
            Path(t.name).unlink(missing_ok=True)

    lines, errors = [], []
    with ThreadPoolExecutor(max(1, len(chunks))) as ex:
        for out, err in ex.map(one, chunks):
            lines += out
            errors += err
    return lines, errors


def scan(rel_paths: list[str], jobs: int = 4) -> dict:
    """PDF(pdf/ 기준 경로)들을 점검한다. 글자 파일이 있어야 한다(자리 확인에 씀). 가린 글자는 메모리에서만 다룬다."""
    P = config.paths()
    base = config.nfc(str(P.pdf_dir)) + "/"
    ready = [p for p in rel_paths if P.text(p).exists()]
    ready_set = {config.nfc(p) for p in ready}
    no_text = [p for p in rel_paths if config.nfc(p) not in ready_set]
    lines, errors = _scan_raw([str(P.pdf(p)) for p in ready], jobs) if ready else ([], [])

    def rel(s: str) -> str:
        n = config.nfc(s)
        return n[len(base):] if n.startswith(base) else n

    pages_cache: dict[str, dict[int, str]] = {}
    hs, ds, fails, mismatch = [], [], [], 0
    for line in lines:
        f = line.rstrip("\n").split("\t")
        if f[0] == "H" and len(f) == 7:
            path, page, start, length, hidden, cover = rel(f[1]), int(f[2]), int(f[3]), int(f[4]), f[5], f[6]
            if path not in pages_cache:
                pages_cache.clear()
                pages_cache[path] = page_texts(P.text(path).read_text(encoding="utf-8", errors="ignore"))
            pt = pages_cache[path].get(page, "")
            a, b = _u16(pt)(start, length)
            same = a is not None and pt[a:b].replace("\t", " ") == hidden
            mismatch += not same
            hs.append([path, str(page), str(start), str(length), fingerprint(pt) if same else "-", cover])
        elif f[0] == "D" and len(f) == 6:
            ds.append([rel(f[1])] + f[2:])
        elif f[0] == "F":
            fails.append(rel(f[1]))
    done = {d[0] for d in ds} | set(fails)
    stopped = [p for p in ready if config.nfc(p) not in done]  # 스캐너가 끝 줄을 못 낸 파일 = 점검 못 함
    if stopped:
        hs = [h for h in hs if h[0] not in {config.nfc(p) for p in stopped}]
    return {"hidden": hs, "scanned": ds, "failed": fails + stopped, "no_text": no_text, "mismatch": mismatch,
            "errors": errors}


def read() -> tuple[list[list[str]], list[list[str]]]:
    P = config.paths()

    def rows(p):
        return [line.split("\t") for line in p.read_text(encoding="utf-8").splitlines()[1:]] if p.exists() else []

    return rows(P.ledger), rows(P.scanned)


def write(hs: list, ds: list) -> None:
    P = config.paths()
    P.redaction_dir.mkdir(parents=True, exist_ok=True)
    hs = sorted(hs, key=lambda h: (h[0], int(h[1]), int(h[2])))
    ds = sorted(ds, key=lambda d: d[0])
    for path, head, rows in ((P.ledger, L_HEAD, hs), (P.scanned, S_HEAD, ds)):
        tmp = path.with_suffix(".tmp")
        tmp.write_text(head + "".join("\t".join(r) + "\n" for r in rows), encoding="utf-8")
        tmp.replace(path)
    reset_cache()


def add(rel_paths: list[str], jobs: int = 4) -> dict:
    """새 PDF만 점검해 원장에 더한다(같은 파일의 예전 줄은 바꿈). 점검하지 못한 파일은 'failed'·'no_text'로 돌려준다."""
    res = scan(rel_paths, jobs)
    hs, ds = read()
    redo = {d[0] for d in res["scanned"]}
    write([h for h in hs if h[0] not in redo] + res["hidden"], [d for d in ds if d[0] not in redo] + res["scanned"])
    return {"scanned": len(res["scanned"]), "groups": len(res["hidden"]),
            "chars": sum(int(d[3]) for d in res["scanned"]), "files_with_hidden_text": len({h[0] for h in res["hidden"]}),
            "failed": res["failed"], "no_text": res["no_text"], "mismatch": res["mismatch"], "errors": res["errors"]}


def run(jobs: int = 6) -> dict:
    """files.jsonl 전체를 점검해 원장을 새로 만든다."""
    P = config.paths()
    res = scan([o["경로"] for o in read_jsonl(P.files)], jobs)
    write(res["hidden"], res["scanned"])
    out = {"scanned": len(res["scanned"]), "failed": len(res["failed"]), "no_text": len(res["no_text"]),
           "unverified": res["mismatch"], "errors": res["errors"]}
    print(json.dumps(out, ensure_ascii=False))
    if res["failed"] or res["no_text"]:
        print("점검하지 못한 파일은 색인에 본문을 넣지 않습니다. 원인을 고친 뒤 kftc redact 를 다시 실행하세요.")
    summary()
    return out


_cache: dict | None = None
_scanned: set | None = None


def load() -> dict[str, dict[int, dict]]:
    """색인용: 경로 → 쪽 → {"spans": [(시작, 길이)], "fps": {쪽지문}, "unverified": bool}."""
    global _cache
    if _cache is None:
        out: dict = defaultdict(dict)
        for h in read()[0]:
            e = out[h[0]].setdefault(int(h[1]), {"spans": [], "fps": set(), "unverified": False})
            e["spans"].append((int(h[2]), int(h[3])))
            if h[4] == "-":
                e["unverified"] = True
            else:
                e["fps"].add(h[4])
        _cache = out
    return _cache


def scanned_paths() -> set[str]:
    global _scanned
    if _scanned is None:
        _scanned = {config.nfc(d[0]) for d in read()[1]}
    return _scanned


def reset_cache() -> None:
    global _cache, _scanned
    _cache = None
    _scanned = None


def summary() -> dict:
    hs, ds = read()
    res = {"files_scanned": len(ds), "pages": sum(int(d[1]) for d in ds), "pages_with_black_boxes": sum(int(d[2]) for d in ds),
           "files_with_hidden_text": len({h[0] for h in hs}), "groups": len(hs), "chars": sum(int(d[3]) for d in ds),
           "unverified_groups": sum(1 for h in hs if h[4] == "-")}
    print(json.dumps(res, ensure_ascii=False))
    return res
