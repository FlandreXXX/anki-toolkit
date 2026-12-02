import json
from pathlib import Path

import pytest

from anki_toolkit.cli.main import main

from .dictionary_fixtures import archive, index, pitch


def test_dictionary_cli_configuration_and_exit_codes(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    directory = tmp_path / "новые словари"
    config = tmp_path / "настройки.json"
    config.write_text(
        json.dumps({"dictionaries": {"data_dir": "relative", "check_for_updates": False}}),
        encoding="utf-8",
    )
    path = archive(tmp_path / "словарь.zip", index("A"), [pitch()])
    base = ["-c", str(config), "--data-dir", str(directory), "--json"]

    def run(code: int, *args: str):
        assert main(["dictionary", *args, *base]) == code
        captured = capsys.readouterr()
        assert captured.err == ""
        return json.loads(captured.out)

    assert main(["dictionary", "catalog", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["sources"][0]["id"] == "kanjium"
    assert main(["dictionary", "verify", "--archive", str(path), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["valid"] is True
    assert run(4, "lookup", "--term", "文句", "--reading", "もんく")["error"]["kind"] == (
        "storage_missing"
    )
    assert not directory.exists()
    assert run(0, "import", str(path), "--id", "sample")["status"] == "installed"
    assert run(0, "list")["installations"][0]["archive"]["statistics"]["variants"] == 1
    assert run(0, "verify", "--id", "sample")["valid"] is True
    assert run(0, "priority", "sample") == {"order": ["sample"]}
    assert run(0, "lookup", "--term", "文句", "--reading", "もんく")["matches"][0]["pitch"] == {
        "position": 0
    }
    assert run(3, "lookup", "--term", "別", "--reading", "べつ")["status"] == "not_found"
    assert run(3, "lookup", "--term", "文句", "--reading", "ぶんく")["status"] == "reading_mismatch"
    assert run(0, "check-updates")["updates"][0]["status"] == "unsupported"
    assert run(0, "update", "sample")["check"]["status"] == "unsupported"
    assert run(0, "rebuild", "sample")["status"] == "rebuilt"
    assert run(0, "remove", "sample")["status"] == "removed"
    assert run(4, "lookup", "--term", "文句", "--reading", "もんく")["status"] == "no_dictionary"
    assert main(["dictionary", "verify"]) == 2
    assert "требуется один из аргументов" in capsys.readouterr().err


def test_dictionary_diagnostics_escape_control_characters(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = archive(tmp_path / "словарь.zip", index("A", title="\u009b31mСловарь"), [pitch(1)])
    command = ["dictionary", "verify", "--archive", str(path)]
    assert main(command) == 0
    output = capsys.readouterr().out
    assert "\u009b" not in output and r"\x9b31m" in output
    assert (
        main(
            [
                "dictionary",
                "import",
                str(path),
                "--data-dir",
                str(tmp_path / "root"),
                "--id",
                "bad\x1b[31m",
            ]
        )
        == 5
    )
    captured = capsys.readouterr()
    assert "\x1b" not in captured.err
    assert r"\x1b[31m" in captured.err
