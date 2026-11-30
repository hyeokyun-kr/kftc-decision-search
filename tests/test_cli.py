"""명령줄 입력 오류는 알아보기 쉬운 말로 멈춘다(사이트 요청 없음)."""
import pytest

from kftc.__main__ import main


@pytest.mark.parametrize("argv, msg", [
    (["--data"], "--data"),
    (["list", "bulid"], "list"),
    (["pdf", "colect"], "pdf"),
    (["redact", "sumary"], "redact"),
    (["text", "run", "--limit"], "--limit"),
    (["text", "run", "--limit", "x"], "--limit"),
    (["nope"], "모르는 명령"),
])
def test_bad_arguments(argv, msg, tmp_path, monkeypatch):
    monkeypatch.setenv("KFTC_DATA_DIR", str(tmp_path))
    with pytest.raises(SystemExit) as e:
        main(argv)
    assert msg in str(e.value)


def test_search_command(built, capsys):
    main(["search", "관련매출액", "--limit", "1"])
    out = capsys.readouterr().out
    assert "1건" in out and "의결2025-101" in out
