"""자료 폴더 위치와 사이트 예절(요청 간격·이름표).

자료 폴더: 환경변수 KFTC_DATA_DIR → 없으면 지금 폴더의 data/. 명령줄에서는 `python -m kftc --data <폴더>`.

data/
  list/decisions.jsonl     의결서 목록(사이트 목록 한 줄 = 한 행)
  list/summary.json        목록 점검(사이트 건수와 모은 행 수)
  list/raw/                받은 목록 화면 원본(gz). 다시 만들 때 서버에 다시 묻지 않으려고 둔다
  pdf/files.jsonl          받을 PDF 목록(여러 사건이 같은 PDF를 쓰면 한 줄)
  pdf/<연도>/*.pdf         받은 의결서
  text/<연도>/*.txt        PDF에서 뽑은 글자(쪽마다 "=== p.N ===")
  text/review_*.tsv        본문 대조에서 걸린 파일과 분류(사람이 '정상…'으로 고치면 정상으로 색인)
  redaction/ledger.tsv     검은 칠 아래 글자가 있는 자리(쪽·위치만, 글자는 저장하지 않음)
  index/decisions.sqlite   검색 색인(MCP 서버·KR Public Data Hub가 읽음)
  updates/<YYMMDD>.md      갱신 기록
  bin/                     컴파일한 macOS 도구
"""
from __future__ import annotations

import os
import unicodedata
from datetime import datetime
from pathlib import Path

from . import __version__

SITE = "https://case.ftc.go.kr"
LIST_URL = SITE + "/ocp/co/ltfr.do"
PDF_URL = SITE + "/ocp/co/getFileList.do"
REPO_URL = "https://github.com/hyeokyun-kr/kftc-decision-search"
USER_AGENT = f"kftc-decision-search/{__version__} (+{REPO_URL})"
REQUEST_LIMIT = 120  # 요청 하나의 전체 시간 상한(초). 연결은 살아 있는데 데이터가 안 오는 채로 멈추는 경우가 있다


def _seconds(name: str, default: float) -> float:
    try:
        return max(0.0, float(os.environ.get(name, default)))
    except ValueError:
        return default


# 요청은 언제나 한 번에 하나씩. 요청 사이 쉬는 시간(초)은 환경변수로 바꿀 수 있다
LIST_DELAY = _seconds("KFTC_LIST_DELAY", 1.0)
PDF_DELAY = _seconds("KFTC_PDF_DELAY", 1.0)


def nfc(s: str) -> str:
    """파일 이름 비교용. macOS의 일부 디스크(HFS+)는 한글 이름을 NFD로 돌려준다."""
    return unicodedata.normalize("NFC", s)


class Paths:
    def __init__(self, root: Path):
        self.root = Path(root)
        self.list_dir = self.root / "list"
        self.list_jsonl = self.list_dir / "decisions.jsonl"
        self.list_summary = self.list_dir / "summary.json"
        self.list_raw = self.list_dir / "raw"
        self.list_log = self.list_dir / "log.txt"
        self.pdf_dir = self.root / "pdf"
        self.files = self.pdf_dir / "files.jsonl"
        self.pdf_results = self.pdf_dir / "results.jsonl"
        self.pdf_log = self.pdf_dir / "log.txt"
        self.text_dir = self.root / "text"
        self.text_results = self.text_dir / "results.jsonl"
        self.text_log = self.text_dir / "log.txt"
        self.redaction_dir = self.root / "redaction"
        self.ledger = self.redaction_dir / "ledger.tsv"
        self.scanned = self.redaction_dir / "scanned.tsv"
        self.index = self.root / "index" / "decisions.sqlite"
        self.updates = self.root / "updates"
        self.bin = self.root / "bin"

    def pdf(self, rel: str) -> Path:
        return self.pdf_dir / rel

    def text(self, rel: str) -> Path:
        return self.text_dir / (rel[:-4] + ".txt")


def paths() -> Paths:
    env = os.environ.get("KFTC_DATA_DIR")
    return Paths(Path(env).expanduser() if env else Path.cwd() / "data")


def logger(path: Path, stamp: str = "%m-%d %H:%M:%S"):
    """화면과 로그 파일에 같이 적는 함수를 돌려준다."""

    def log(msg: str) -> None:
        line = f"[{datetime.now():{stamp}}] {msg}"
        print(line, flush=True)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as f:
            f.write(line + "\n")

    return log
