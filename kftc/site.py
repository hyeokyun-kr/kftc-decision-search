"""공정위 사건처리시스템에 묻는 곳은 이 파일 하나다.

예절: 요청은 한 번에 하나씩, 사이에 config.LIST_DELAY·PDF_DELAY초를 쉰다. 실패하면 15·60·180초 기다렸다 다시 묻는다.
이름표(User-Agent)에 이 도구 이름과 저장소 주소를 적는다.
"""
from __future__ import annotations

import http.cookiejar
import signal
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Callable

from . import config
from .parse import ALL, parse_page

WAITS = [15, 60, 180]
REQUESTS = {"list": 0, "pdf": 0}


class Stalled(Exception):
    pass


class deadline:
    """요청 하나의 전체 시간 상한. 유닉스 주 스레드에서만 SIGALRM으로 건다(다른 곳에선 소켓 시간 제한만)."""

    def __init__(self, sec: int = config.REQUEST_LIMIT):
        self.sec = sec
        self.on = hasattr(signal, "SIGALRM") and threading.current_thread() is threading.main_thread()

    def _raise(self, signum, frame):
        raise Stalled(f"요청 하나가 {self.sec}초를 넘김(멈춤)")

    def __enter__(self):
        if self.on:
            self.old = signal.signal(signal.SIGALRM, self._raise)
            signal.alarm(self.sec)
        return self

    def __exit__(self, *exc):
        if self.on:
            signal.alarm(0)
            signal.signal(signal.SIGALRM, self.old)
        return False


def opener() -> urllib.request.OpenerDirector:
    jar = http.cookiejar.CookieJar()
    op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
    op.addheaders = [("User-Agent", config.USER_AGENT), ("Referer", config.LIST_URL)]
    return op


def list_url(code: str, page: int, start: str | None = None, end: str | None = None) -> str:
    q = {"searchKrwd": "", "pageIndex": page}
    if code != ALL:
        q["reprsntVioltTy"] = code
    if start:  # 의결일 기간(하루로 좁힐 때는 start = end)
        q["startRceptDt"] = start
    if end:
        q["endRceptDt"] = end
    return config.LIST_URL + "?" + urllib.parse.urlencode(q)


def fetch_list(op, code: str, page: int, start: str | None = None, end: str | None = None,
               log: Callable[[str], None] = print) -> tuple[str, list[dict], int]:
    """목록 한 쪽 → (HTML, 행, 마지막 쪽)."""
    url = list_url(code, page, start, end)
    for attempt in range(len(WAITS) + 1):
        try:
            REQUESTS["list"] += 1
            with deadline():
                with op.open(url, timeout=60) as r:
                    body = r.read().decode("utf-8", errors="replace")
            time.sleep(config.LIST_DELAY)
            rows, last = parse_page(body)
            if rows is None or "dataTables_paginate" not in body:
                raise ValueError("목록 표가 없는 응답")
            return body, rows, last
        except Exception as e:  # noqa: BLE001
            time.sleep(config.LIST_DELAY)
            if attempt >= len(WAITS):
                raise
            log(f"RETRY 목록 {code} p{page} {start or ''}~{end or ''} ({e}) {WAITS[attempt]}초 뒤 다시")
            time.sleep(WAITS[attempt])
    raise RuntimeError("unreachable")


def new_session():
    """PDF 받기 전에 목록 화면을 한 번 열어 세션 쿠키를 받는다."""
    op = opener()
    with deadline():
        with op.open(config.LIST_URL + "?searchKrwd=&pageIndex=1", timeout=60) as r:
            r.read()
    time.sleep(config.PDF_DELAY)
    return op


def fetch_pdf(op, fid: str, fsn: str, log: Callable[[str], None] = print,
              bad_dir: Path | None = None) -> tuple[object, bytes]:
    """→ (op, PDF 바이트). 세션이 끊겨 PDF 대신 화면이 오면 세션을 새로 열고 다시 받는다."""
    data = urllib.parse.urlencode({"docId": fid, "docSn": fsn}).encode()
    attempt = renew = 0
    while True:
        try:
            REQUESTS["pdf"] += 1
            with deadline():
                with op.open(config.PDF_URL, data=data, timeout=60) as r:
                    body = r.read()
            time.sleep(config.PDF_DELAY)
            if body[:4] == b"%PDF":
                return op, body
            if bad_dir is not None:  # 원인 확인용으로 남김
                bad_dir.mkdir(parents=True, exist_ok=True)
                (bad_dir / f"{fid}-{fsn}.html").write_bytes(body)
            raise ValueError(f"PDF가 아닌 응답({len(body)}바이트, 앞부분 {body[:20]!r})")
        except Exception as e:  # noqa: BLE001
            time.sleep(config.PDF_DELAY)
            # 세션이 10분쯤 지나면 끊겨 307이나 화면(HTML)을 돌려보낸다 → 기다리지 않고 바로 새 세션
            redirect = isinstance(e, urllib.error.HTTPError) and 300 <= e.code < 400
            if (redirect or isinstance(e, ValueError)) and renew < 2:
                renew += 1
                log(f"SESSION 세션 만료로 보임({e}) - 새로 열고 바로 다시")
                try:
                    op = new_session()
                except Exception as e2:  # noqa: BLE001
                    log(f"RETRY 세션 열기 실패({e2})")
                continue
            if attempt >= len(WAITS):
                raise
            log(f"RETRY {fid}-{fsn} ({e}) {WAITS[attempt]}초 뒤 세션 새로 열고 다시")
            time.sleep(WAITS[attempt])
            attempt += 1
            try:
                op = new_session()
            except Exception as e2:  # noqa: BLE001
                log(f"RETRY 세션 열기 실패({e2})")
