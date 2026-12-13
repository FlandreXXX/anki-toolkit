"""Проверки фиксации входов визуального прогона."""

import json
import sys
from hashlib import sha256
from pathlib import Path

import pytest

from tests.e2e.visual import _mount_path, _sha, _snapshot_file, _write_card_batch


def test_snapshot_keeps_hashed_bytes_after_source_changes(tmp_path: Path) -> None:
    source = tmp_path / "kanjium.zip"
    original = b"verified dictionary bytes"
    source.write_bytes(original)

    snapshot = _snapshot_file(source, tmp_path / "sources" / "kanjium" / source.name)
    source.write_bytes(b"changed after verification")

    assert snapshot.read_bytes() == original
    assert _sha(snapshot) == sha256(original).hexdigest()


def test_card_batch_publishes_all_outputs_after_writes_succeed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    output = tmp_path / "results"
    original_write_text = Path.write_text

    def fail_registry(
        path: Path,
        data: str,
        *,
        encoding: str | None = None,
        errors: str | None = None,
        newline: str | None = None,
    ) -> int:
        if path.name == "guid-registry.json":
            raise OSError("Не удалось записать реестр.")
        return original_write_text(path, data, encoding=encoding, errors=errors, newline=newline)

    monkeypatch.setattr(Path, "write_text", fail_registry)
    with pytest.raises(OSError, match="реестр"):
        _write_card_batch(output, {"complete": True}, [{"guid": "first"}])
    assert not output.exists()

    monkeypatch.setattr(Path, "write_text", original_write_text)
    _write_card_batch(output, {"complete": True}, [{"guid": "first"}])
    assert json.loads((output / "card-batch.json").read_text(encoding="utf-8")) == {
        "complete": True
    }
    assert json.loads((output / "guid-registry.json").read_text(encoding="utf-8")) == [
        {"guid": "first"}
    ]


@pytest.mark.parametrize("repeats", [True, -1, 501, 1])
def test_review_repeats_require_inspection(tmp_path: Path, repeats: int) -> None:
    from tests.e2e.visual import main

    path = tmp_path / "inputs.json"
    path.write_text(json.dumps({"review_repeats": repeats, "pitch_field": "test"}), "utf-8")
    output = tmp_path / "frames"
    with pytest.raises(SystemExit) as exc:
        main(
            [
                "capture",
                "--mode",
                "native",
                "--scenarios",
                "card-back",
                "--theme",
                "inherit",
                "--dpi",
                "96",
                "--viewport",
                "900",
                "600",
                "--inputs",
                str(path),
                "--output",
                str(output),
            ]
        )
    assert exc.value.code == 1
    assert not output.exists()


@pytest.mark.skipif(sys.platform != "win32", reason="Префикс диска задаётся только на Windows.")
def test_native_mount_path_matches_engine_view(tmp_path: Path) -> None:
    path = tmp_path / "visual"
    assert _mount_path(path, None) == str(path.resolve())
    mounted = _mount_path(path, "/mnt/")
    drive, rest = path.as_posix().split(":/", 1)
    assert mounted == f"/mnt/{drive.lower()}/{rest}"
    with pytest.raises(ValueError):
        _mount_path(Path("\\\\server\\share\\visual"), "/mnt")
