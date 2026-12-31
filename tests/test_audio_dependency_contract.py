"""Согласованность встроенной таблицы колёс psutil с зафиксированной зависимостью."""

import tomllib
from pathlib import Path

from anki_toolkit.anki import audio_ui

ROOT = Path(__file__).resolve().parents[1]
TARGETS = {
    "darwin-x86_64": "cp36-abi3-macosx_10_9_x86_64.whl",
    "darwin-arm64": "cp36-abi3-macosx_11_0_arm64.whl",
    "x86_64": "cp36-abi3-manylinux2010_x86_64.manylinux_2_12_x86_64.manylinux_2_28_x86_64.whl",
    "aarch64": "cp36-abi3-manylinux2014_aarch64.manylinux_2_17_aarch64.manylinux_2_28_aarch64.whl",
    "win32": "cp37-abi3-win_amd64.whl",
}


def test_psutil_wheels_match_uv_lock() -> None:
    lock = tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf-8"))
    package = next(item for item in lock["package"] if item["name"] == "psutil")
    expected = {}
    for target, suffix in TARGETS.items():
        wheel = next(item for item in package["wheels"] if item["url"].endswith(suffix))
        assert f"psutil-{package['version']}-" in wheel["url"]
        expected[target] = (
            wheel["url"],
            wheel["hash"].removeprefix("sha256:"),
            wheel["size"],
        )
    assert expected == audio_ui._WHEELS
