"""macOS 끝까지 시험: 글자층을 남긴 채 검은 사각형으로 덮은 가짜 PDF → 글자 뽑기 → 가림 점검 → 색인 → 검색.
swiftc가 있는 macOS에서만 돈다(처음엔 Swift 도구 두 개를 컴파일하느라 수십 초 걸린다)."""
import json
import shutil
import sqlite3
import sys
import zlib

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "darwin" or not shutil.which("swiftc"), reason="macOS PDFKit 필요")


def make_pdf(lines: list[tuple[int, str]], boxes: list[tuple[int, int, int, int]], size=(612, 792)) -> bytes:
    """Helvetica 글자 몇 줄과 검은 사각형 몇 개로 된 한 쪽짜리 PDF."""
    ops = [f"BT /F1 14 Tf 72 {y} Td ({s}) Tj ET" for y, s in lines]
    ops += [f"0 0 0 rg {x} {y} {w} {h} re f" for x, y, w, h in boxes]
    stream = "\n".join(ops).encode()
    objs = [b"<< /Type /Catalog /Pages 2 0 R >>",
            b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 %d %d] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>" % size,
            b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream",
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>"]
    out, offs = bytearray(b"%PDF-1.4\n"), []
    for n, body in enumerate(objs, 1):
        offs.append(len(out))
        out += b"%d 0 obj\n" % n + body + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1)
    out += b"".join(b"%010d 00000 n \n" % o for o in offs)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objs) + 1, xref)
    return bytes(out)


def test_black_box_text_is_found_and_masked(tmp_path, monkeypatch):
    monkeypatch.setenv("KFTC_DATA_DIR", str(tmp_path))
    from kftc import index, redaction, search, text
    redaction.reset_cache()
    rel = "2026/2026-01-02_의결2026-001_시험.pdf"
    pdf = tmp_path / "pdf" / rel
    pdf.parent.mkdir(parents=True)
    # 'Amount ' 다음 숫자 아홉 자리 위에 검은 사각형(x 120~200, y 685~705)
    pdf.write_bytes(make_pdf([(720, "Case 2026AB0001 visible line"), (690, "Amount 987654321 won")],
                             [(120, 685, 80, 20)]))
    (tmp_path / "pdf" / "files.jsonl").write_text(json.dumps(
        {"경로": rel, "fileId": "F", "fileSn": "1", "의결일": "2026-01-02", "의결번호": "의결2026-001",
         "사건번호": ["2026AB0001"], "사건명": "시험", "원래파일명": "a.pdf"}, ensure_ascii=False) + "\n", encoding="utf-8")
    (tmp_path / "list").mkdir()
    (tmp_path / "list" / "decisions.jsonl").write_text("", encoding="utf-8")

    text.run()
    raw = (tmp_path / "text" / (rel[:-4] + ".txt")).read_text(encoding="utf-8")
    assert "987654321" in raw                       # 글자 뽑기는 검은 칠을 보지 못한다

    res = redaction.run(jobs=1)
    assert res["scanned"] == 1 and res["unverified"] == 0
    hs, _ = redaction.read()
    assert len(hs) == 1 and hs[0][3] == "9" and hs[0][4] != "-"
    assert "987654321" not in (tmp_path / "redaction" / "ledger.tsv").read_text(encoding="utf-8")

    index.build()
    db = tmp_path / "index" / "decisions.sqlite"
    body = zlib.decompress(sqlite3.connect(db).execute("SELECT z FROM page").fetchone()[0]).decode()
    assert "987654321" not in body and "■■■■■■■■■" in body and "visible" in body
    ix = search.Index(db)
    assert ix.search("987654321", exact=True)["count"] == 0
    assert ix.search("visible")["count"] == 1


def test_very_large_page_is_still_checked(tmp_path, monkeypatch):
    # 1.5배로 그리면 4천만 칸이 넘는 쪽(5000×5000pt)도 건너뛰지 않고 배율을 낮춰 점검한다
    monkeypatch.setenv("KFTC_DATA_DIR", str(tmp_path))
    from kftc import redaction, text
    redaction.reset_cache()
    rel = "2026/big.pdf"
    pdf = tmp_path / "pdf" / rel
    pdf.parent.mkdir(parents=True)
    pdf.write_bytes(make_pdf([(4800, "Amount 987654321 won")], [(120, 4795, 80, 20)], size=(5000, 5000)))
    (tmp_path / "pdf" / "files.jsonl").write_text(json.dumps(
        {"경로": rel, "fileId": "F", "fileSn": "1", "의결일": "2026-01-02", "의결번호": "의결2026-002",
         "사건번호": ["X"], "사건명": "큰 쪽", "원래파일명": "b.pdf"}, ensure_ascii=False) + "\n", encoding="utf-8")
    text.run()
    res = redaction.run(jobs=1)
    hs, ds = redaction.read()
    assert res["failed"] == 0 and len(ds) == 1 and ds[0][2] == "1"
    assert len(hs) == 1 and hs[0][3] == "9" and hs[0][4] != "-"
