"""갱신 전 과정(목록 → PDF → 글자 → 대조 → 가림 → 색인 바꿔 끼우기)을 가짜 사이트로 돌린다(네트워크 없음, macOS).
뒤이어 list build·pdf plan을 다시 돌려도 갱신으로 더한 행·파일이 사라지지 않는지 본다."""
import datetime as dt
import json
import math
import sqlite3
import sys
import zlib
import shutil

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "darwin" or not shutil.which("swiftc"), reason="macOS PDFKit 필요")

SITE_KEYS = ["사건번호", "의결번호", "사건명", "대표조치유형", "의결일", "fileId", "fileSn", "파일명", "PDF링크", "개방문서", "개방문서_id"]


@pytest.fixture()
def fake_site(built, monkeypatch):
    from test_pdfkit_e2e import make_pdf
    from kftc import site
    data = built.parent.parent
    known = [json.loads(line) for line in (data / "list" / "decisions.jsonl").open(encoding="utf-8")]
    rows = [{k: r[k] for k in SITE_KEYS} | {"_code": "04*"} for r in known]
    day = (dt.date.today() - dt.timedelta(days=10)).isoformat()
    rows.append({"사건번호": "2026AB0001", "의결번호": "의결2026-001", "사건명": "시험물산(주)의 부당한 공동행위에 대한 건",
                 "대표조치유형": "과징금", "의결일": day, "fileId": "20261120000001", "fileSn": "1", "파일명": "x.pdf",
                 "PDF링크": True, "개방문서": "", "개방문서_id": "", "_code": "04*"})
    pdf = make_pdf([(720, "Case 2026AB0001 visible line"), (690, "Amount 987654321 won")], [(120, 685, 80, 20)])

    def fetch_list(op, code, page, start=None, end=None, log=print):
        rs = [r for r in rows if (code == "ALL" or r["_code"] == code)
              and (not start or r["의결일"] >= start) and (not end or r["의결일"] <= end)]
        rs.sort(key=lambda r: r["의결일"], reverse=True)
        last = max(1, math.ceil(len(rs) / 10))
        return "<html></html>", [{k: v for k, v in r.items() if k != "_code"} for r in rs[(page - 1) * 10: page * 10]], last

    monkeypatch.setattr(site, "fetch_list", fetch_list)
    monkeypatch.setattr(site, "new_session", lambda: object())
    monkeypatch.setattr(site, "fetch_pdf", lambda op, fid, fsn, log=print, bad_dir=None: (op, pdf))
    return data


def counts(data):
    con = sqlite3.connect(data / "index" / "decisions.sqlite")
    return con.execute("SELECT count(*) FROM decisions").fetchone()[0], con


def test_update_end_to_end_and_rebuilds(fake_site):
    from kftc import listing, pdfs, update
    data = fake_site
    update.main([])
    n, con = counts(data)
    assert n == 5
    doc, status = con.execute("SELECT id, 상태 FROM decisions WHERE 의결번호='의결2026-001'").fetchone()
    assert status == "정상"
    body = zlib.decompress(con.execute("SELECT z FROM page WHERE doc=?", (doc,)).fetchone()[0]).decode()
    assert "987654321" not in body and "■" in body and "visible" in body
    assert any(p.name.startswith("decisions_prev_") for p in (data / "index").iterdir())
    assert (data / "updates" / f"{dt.date.today():%y%m%d}.md").exists()
    list_after = (data / "list" / "decisions.jsonl").read_text(encoding="utf-8")
    files_after = (data / "pdf" / "files.jsonl").read_text(encoding="utf-8")
    assert len(list_after.splitlines()) == 6 and len(files_after.splitlines()) == 5

    update.main([])                                   # 두 번째: 새 것 없음 → 그대로
    assert counts(data)[0] == 5
    assert (data / "list" / "decisions.jsonl").read_text(encoding="utf-8") == list_after

    listing.build()                                   # 원본 화면이 없어도 갱신으로 더한 행을 지우지 않는다
    assert (data / "list" / "decisions.jsonl").read_text(encoding="utf-8").count("의결2026-001") == 1
    pdfs.plan()                                       # 파일목록이 있으면 기존 이름을 바꾸지 않는다
    assert (data / "pdf" / "files.jsonl").read_text(encoding="utf-8") == files_after


def test_update_dry_run_writes_no_data(fake_site):
    from kftc import update
    data = fake_site
    before = (data / "list" / "decisions.jsonl").read_text(encoding="utf-8")
    update.main(["--dry-run"])
    assert (data / "list" / "decisions.jsonl").read_text(encoding="utf-8") == before
    assert counts(data)[0] == 4
    assert not any((data / "updates").glob("*.md"))
