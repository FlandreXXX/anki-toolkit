"""Контракты локализации на границе Anki."""

import json
import re
import shutil
import subprocess
from copy import deepcopy
from pathlib import Path

import pytest

from anki_toolkit.anki import localization
from anki_toolkit.anki.localization import MESSAGES, label, locale_for, localize, translate
from anki_toolkit.core.config import Config
from anki_toolkit.core.errors import ConfigValueError, Message


@pytest.mark.parametrize(
    ("code", "locale"),
    [
        ("ru_RU", "ru"),
        ("ru-RU", "ru"),
        ("ru", "ru"),
        ("en_US", "en"),
        ("en-GB", "en"),
        ("en_GB", "en"),
        ("zh_CN", "zh-Hans"),
        ("zh-CN", "zh-Hans"),
        ("zh-Hans", "zh-Hans"),
        ("zh-Hans-CN", "zh-Hans"),
        ("ZH_sg", "zh-Hans"),
        ("zh-TW", "en"),
        ("zh_Hant", "en"),
        ("zh-Hant-CN", "en"),
        ("zh-HK", "en"),
        ("zh", "en"),
        ("ja_JP", "en"),
        (None, "en"),
    ],
)
def test_host_language(code: str | None, locale: str) -> None:
    assert locale_for(code) == locale


def test_catalogs_are_complete_and_parameters_match() -> None:
    root = Path(localization.__file__).parent
    known = set()
    for name in ("messages", "native", "contour"):
        messages = json.loads((root / f"{name}.json").read_text("utf-8"))
        assert not known.intersection(messages)
        known.update(messages)
        for key, item in messages.items():
            assert item.keys() == {"ru", "en", "zh-Hans"}, key
            assert all(value.strip() for value in item.values()), key
            # Фигурные скобки в примерах запросов содержат японское написание.
            args = [sorted(re.findall(r"\{([a-zA-Z]+)\}", text)) for text in item.values()]
            if key not in {"syntax", "pair"}:
                assert args[0] == args[1] == args[2], key
            assert not re.search("[а-яё]", item["en"] + item["zh-Hans"], re.I), key


def test_missing_translation(monkeypatch: pytest.MonkeyPatch) -> None:
    sample = {"ru": "Оригинал", "en": "Original", "zh-Hans": ""}
    monkeypatch.setitem(MESSAGES, "exampleFallback", sample)
    assert label("exampleFallback", "zh-Hans") == "Original"
    del sample["en"]
    assert label("exampleFallback", "zh-Hans") == "Оригинал"
    assert label("exampleFallback", "en") == "Оригинал"


def test_web_formatter() -> None:
    node = shutil.which("node")
    assert node, "Для проверки форматирования нужен Node.js."
    subprocess.run([node, str(Path(__file__).with_name("localization.mjs"))], check=True)


def test_reasons_and_data_are_distinct() -> None:
    original = "Снимок изменился."
    value = {
        "sources": [
            {"id": "user", "title": "Пользовательский словарь", "state": "installed"},
            {"id": "mine", "title": original, "state": "absent"},
            {
                "id": "jmdict",
                "attribution": MESSAGES["edrdg"]["ru"],
                "state": "index_mismatch",
                "issue": "index_mismatch",
            },
        ],
        "readings": [{"diagnostic": {"code": "invalid_input", "message": MESSAGES["kana"]["ru"]}}],
        "check": {"error": {"kind": "conflict", "message": original, "location": "辞書.zip"}},
    }
    projected = localize({"ok": True, "value": deepcopy(value)}, "en")["value"]
    assert projected["sources"][0]["title"] == "User Dictionary"
    assert projected["sources"][1]["title"] == original
    assert projected["sources"][2]["attribution"] == "JMdict data provided by EDRDG."
    assert projected["sources"][2]["issue"] == label("index_mismatch", "en")
    assert projected["readings"][0]["diagnostic"]["message"] == label("kana", "en")
    assert projected["check"]["error"] == {
        "kind": "conflict",
        "location": "辞書.zip",
        "message": "The snapshot has changed.",
    }
    error = {"kind": "conflict", "message": "Такая пара уже есть в словаре."}
    assert localize({"ok": False, "error": error}, "en")["error"]["message"] == (
        "This pair is already in the dictionary."
    )
    assert translate("Traceback", "en") == "Could not complete the operation."


def test_dynamic_diagnostic_preserves_protocol() -> None:
    with pytest.raises(ConfigValueError) as failure:
        Config.from_mapping({"display": {"outline_width": -1}})
    original = failure.value.to_json()
    assert isinstance(original["message"], Message)
    assert "диапазоне" in json.loads(json.dumps(original))["message"]
    error = localize({"ok": False, "error": deepcopy(original)}, "en")["error"]
    assert error["parameter"] == "display.outline_width"
    assert error["message"] == "The value must be between 0.0 and 8.0."
    assert "диапазоне" in original["message"]
