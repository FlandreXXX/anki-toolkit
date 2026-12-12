"""Проверки фиксации входов визуального прогона."""

from hashlib import sha256
from pathlib import Path

from tests.e2e.visual import _sha, _snapshot_file


def test_snapshot_keeps_hashed_bytes_after_source_changes(tmp_path: Path) -> None:
    source = tmp_path / "kanjium.zip"
    original = b"verified dictionary bytes"
    source.write_bytes(original)

    snapshot = _snapshot_file(source, tmp_path / "sources" / "kanjium" / source.name)
    source.write_bytes(b"changed after verification")

    assert snapshot.read_bytes() == original
    assert _sha(snapshot) == sha256(original).hexdigest()
