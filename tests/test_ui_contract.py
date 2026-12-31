"""Проверка общей границы между диспетчеризацией Python и интерфейсом TypeScript."""

import ast
import json
import re
import shutil
import subprocess
from pathlib import Path
from typing import get_args, get_type_hints

import pytest

from anki_toolkit.core.config import AUDIO_RANGES, DISPLAY_RANGES
from anki_toolkit.core.speech import (
    BAND_RANGES,
    BITRATES,
    COMPRESSOR_RANGES,
    FORMATS,
    PROFILE_RANGES,
    SAMPLE_CHANNELS,
    SAMPLE_RATES,
)
from anki_toolkit.dictionaries.model import Progress

ROOT = Path(__file__).resolve().parents[1]
ANKI = ROOT / "src" / "anki_toolkit" / "anki"
FRONTEND = ROOT / "frontend" / "src"


def _case_actions(tree: ast.AST, method: str) -> set[str]:
    node = next(
        node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef) and node.name == method
    )
    return {
        pattern.value.value
        for pattern in ast.walk(node)
        if isinstance(pattern, ast.MatchValue)
        and isinstance(pattern.value, ast.Constant)
        and isinstance(pattern.value.value, str)
    }


def test_bridge_actions_have_one_dispatch_path() -> None:
    node = shutil.which("node")
    assert node
    actions = set(
        json.loads(
            subprocess.check_output(
                [node, "--enable-source-maps", str(Path(__file__).with_name("bridge.mjs"))]
            )
        )
    )
    dialog = ast.parse((ANKI / "config_dialog.py").read_text(encoding="utf-8"))
    model = ast.parse((ANKI / "ui_model.py").read_text(encoding="utf-8"))
    groups = {
        target.id: ast.literal_eval(node.value)
        for node in dialog.body
        if isinstance(node, ast.Assign)
        for target in node.targets
        if isinstance(target, ast.Name) and target.id in {"_BACKGROUND", "_BATCH"}
    }
    background = groups["_BACKGROUND"]
    batch = groups["_BATCH"]
    local = _case_actions(dialog, "_local")
    assert _case_actions(model, "run") == background.keys()
    assert not local & background.keys()
    assert batch == {"scan", "fill", "batchPage", "reviewPage", "reviewApply", "reviewEdit"}
    assert not batch & (local | background.keys())
    assert actions == local | background.keys() | batch | {"import", "audio"}
    assert {action for action, group in background.items() if group == "mutation"} == {
        "priority",
        "saveEntry",
        "installMorphology",
        "removeEntry",
        "install",
        "verify",
        "rebuild",
        "removeSource",
        "update",
    }


def test_text_resolution_consumer_typechecks() -> None:
    node = shutil.which("node")
    assert node
    tsc = ROOT / "frontend" / "node_modules" / "typescript" / "bin" / "tsc"
    assert tsc.is_file()
    consumer = ROOT / "tests" / "resolution-consumer.ts"
    source = consumer.read_text(encoding="utf-8")
    assert not re.search(r"\b(score|replace|protected|replacements)\b", source)
    result = subprocess.run(
        [
            node,
            str(tsc),
            "--noEmit",
            "--strict",
            "--target",
            "ES2022",
            "--lib",
            "ES2022,DOM",
            "--module",
            "ESNext",
            "--moduleResolution",
            "bundler",
            "--skipLibCheck",
            str(consumer),
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_progress_uses_python_phases_and_units() -> None:
    bridge = (FRONTEND / "bridge.ts").read_text(encoding="utf-8")
    hints = get_type_hints(Progress)
    for ts_name, field in (("Phase", "phase"), ("Unit", "unit")):
        literals = bridge.split(f"export type {ts_name} = ", 1)[1].split(";", 1)[0]
        assert set(re.findall(r"'(\w+)'", literals)) == set(get_args(hints[field]))


def test_frontend_display_ranges_match_config_validation() -> None:
    contour = (FRONTEND / "lib" / "pitch" / "contour.ts").read_text(encoding="utf-8")
    table = contour.split("export const displayRanges = {", 1)[1].split("} as const", 1)[0]
    assert {
        key: (float(low), float(high))
        for key, low, high in re.findall(r"(\w+): \[([\d.]+), ([\d.]+)\]", table)
    } == DISPLAY_RANGES


def test_frontend_audio_limits_match_profile_validation() -> None:
    validation = (FRONTEND / "audio-validation.ts").read_text(encoding="utf-8")
    for component in ("App.svelte", "Effects.svelte", "Speech.svelte"):
        assert "from './audio-validation'" in (FRONTEND / component).read_text(encoding="utf-8")

    def numbers(value: str) -> float:
        if "/" in value:
            numerator, denominator = value.split("/", 1)
            return float(numerator) / float(denominator)
        return float(value)

    def ranges(name: str) -> dict[str, tuple[float, float]]:
        block = validation.split(f"export const {name} = {{", 1)[1].split("} as const;", 1)[0]
        return {
            key: (numbers(low), numbers(high))
            for key, low, high in re.findall(r"(\w+):\[([^,]+),([^\]]+)\]", block)
        }

    assert ranges("PROFILE_RANGES") == {
        key: (float(low), float(high)) for key, (low, high) in PROFILE_RANGES.items()
    }
    compression = ranges("COMPRESSOR_RANGES")
    for key, (low, high) in COMPRESSOR_RANGES.items():
        assert (compression[key][0], compression[key][1]) == pytest.approx(
            (low, high), rel=0, abs=1e-6
        )
    assert ranges("BAND_RANGES") == {
        key: (float(low), float(high)) for key, (low, high) in BAND_RANGES.items()
    }
    assert ranges("AUDIO_RANGES") == {
        key: (float(low), float(high)) for key, (low, high) in AUDIO_RANGES.items()
    }

    def values(name: str) -> list[str]:
        table = validation.split(f"export const {name} = [", 1)[1].split("]", 1)[0]
        return re.findall(r"-?\w+", table)

    assert tuple(map(int, values("SAMPLE_RATES"))) == SAMPLE_RATES
    assert tuple(map(int, values("SAMPLE_CHANNELS"))) == SAMPLE_CHANNELS
    assert tuple(map(int, values("BITRATES"))) == BITRATES
    assert tuple(value.strip("'\"") for value in values("FORMATS")) == FORMATS


def test_frontend_audio_validation_contract() -> None:
    node = shutil.which("node")
    assert node, "Для проверки валидации нужен Node.js."
    subprocess.run(
        [node, str(Path(__file__).with_name("audio_validation.mjs"))],
        check=True,
    )
