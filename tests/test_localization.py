"""Контракты локализации на границе Anki."""

import ast
import json
import re
import shutil
import sqlite3
import subprocess
from contextlib import closing
from copy import deepcopy
from pathlib import Path

import pytest

from anki_toolkit.anki import localization
from anki_toolkit.anki.localization import MESSAGES, label, locale_for, localize, translate
from anki_toolkit.core.config import Config
from anki_toolkit.core.errors import ConfigValueError, Message
from anki_toolkit.dictionaries import DictionaryError, DictionaryService
from anki_toolkit.dictionaries.storage import ARCHIVES_NAME

# Та же грамматика имени параметра, что и `\{([A-Za-z_]\w*)\}` в format.ts:
# первая буква ASCII, дальше ASCII-слово; `re.ASCII` не даёт кириллице совпасть.
PLACEHOLDERS = re.compile(r"\{([A-Za-z_]\w*)\}", re.ASCII)
# Скобки в примерах запроса — часть текста, а не подстановка.
ILLUSTRATIVE = {"syntax", "pair"}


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
            args = [sorted(PLACEHOLDERS.findall(text)) for text in item.values()]
            if key not in ILLUSTRATIVE:
                assert args[0] == args[1] == args[2], key
            assert not re.search("[а-яё]", item["en"] + item["zh-Hans"], re.I), key


def test_review_english_wording_is_consistent() -> None:
    expected = {
        "reviewSkipCount": "To skip: {skipped}",
        "reviewKeepCount": "Keeping existing values: {kept}",
        "reviewConfirm": "Notes to change: {changes} · Notes with replacements: {replaced}",
        "batchChoices": "Complete: {complete} · Personal: {personal}"
        " · Preliminary: {preliminary} · Ambiguous: {ambiguous}",
        "batchSkipped": "Unchanged: {same} · Protected: {protected} · Unscored: {missing}",
        "reviewDictionary": "Install JMdict from the Dictionaries section to view definitions.",
        "reviewLimit": "Command length limit: {limit} characters.",
    }
    for key, text in expected.items():
        assert label(key, "en") == text
    assert label("deckHelp", "ru") == (
        "Колода и все её подколоды. Для фильтрованных карточек учитывается исходная колода. "
        "Поля общие для всех карточек заметки."
    )
    assert label("ruleReading", "ru") == "Чтение или тональный акцент (необязательно)"
    assert label("ruleReading", "en") == "Reading or pitch accent (optional)"
    assert label("ruleReading", "zh-Hans") == "读音或音高重音（可选）"


def test_undo_failure_message_does_not_promise_single_step() -> None:
    assert "несколько действий" in label("batchFailed", "ru")
    assert "several steps" in label("batchFailed", "en")
    assert "多步撤销" in label("batchFailed", "zh-Hans")


def test_frequency_conflict_reason_is_localized() -> None:
    expected = {
        "ru": "Явные чтения в исходном и дополнительном полях не совпадают.",
        "en": "The explicit readings in the source field and the additional field do not match.",
        "zh-Hans": "源字段与附加字段中的显式读音不一致。",
    }
    for locale, text in expected.items():
        reply = {"ok": True, "value": {"cases": [{"reason": "freqReadingConflict"}]}}
        assert localize(reply, locale)["value"]["cases"][0]["reason"] == text


def test_illustrative_braces_are_never_substituted() -> None:
    """Скобки примеров запроса остаются текстом, а не подстановкой."""
    for key in ILLUSTRATIVE:
        source = label(key, "ru")
        for locale in ("ru", "en", "zh-Hans"):
            assert translate(source, locale) == label(key, locale)
            assert label(key, locale).count("{") == source.count("{"), key
        # Английский пример пишется ASCII-именем, поэтому проверяется отдельно:
        # даже совпадающее с ключом каталога имя остаётся частью примера.
        english = translate(source, "en")
        assert PLACEHOLDERS.findall(english)
        assert english == label(key, "en")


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
    assert projected["sources"][2]["issue"] == "index_mismatch"
    assert projected["sources"][2]["issueMessage"] == "Index does not match the sources."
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


def test_issue_stays_machine_value_and_is_described_separately() -> None:
    value = {
        "sources": [
            {"id": "jmdict", "state": "archive_missing", "issue": "archive_missing"},
            {"id": "user", "state": "index_unavailable", "issue": "storage_corrupt"},
            {"id": "other", "state": "index_mismatch", "issue": "extra_code"},
            {"id": "mine", "state": "installed", "issue": None},
        ]
    }
    for locale, expected in (
        ("en", ("Source archive missing.", "Storage is corrupt.", "Unknown")),
        ("ru", ("Исходный архив отсутствует.", "Хранилище повреждено.", "Неизвестен")),
        ("zh-Hans", ("缺少原始压缩包。", "存储已损坏。", "未知")),
    ):
        projected = localize({"ok": True, "value": deepcopy(value)}, locale)["value"]["sources"]
        assert [row["issue"] for row in projected] == [
            "archive_missing",
            "storage_corrupt",
            "extra_code",
            None,
        ]
        assert tuple(row["issueMessage"] for row in projected[:3]) == expected
        # Поле присутствует всегда, чтобы тип моста совпадал с фактическим ответом.
        assert projected[3]["issueMessage"] is None


def test_messages_of_one_kind_keep_distinct_reasons() -> None:
    assert translate("Такая пара уже есть в словаре.", "en", "conflict") == (
        "This pair is already in the dictionary."
    )
    assert translate("Снимок изменился.", "en", "conflict") == "The snapshot has changed."
    assert translate("Снимок изменился.", "en") == "The snapshot has changed."
    assert translate("Хранилище ещё не создано.", "en", "conflict") == (
        "Storage has not been created yet."
    )


def test_reverse_index_is_limited_to_diagnostics() -> None:
    """Одинаковые строки интерфейса не участвуют в разрешении причин."""
    native = json.loads((Path(localization.__file__).parent / "native.json").read_text("utf-8"))
    assert len(localization._KEYS) == len(native)
    literals = [item["ru"] for item in native.values()]
    assert len(set(literals)) == len(literals)
    assert "байт" not in localization._KEYS
    assert "{count} вар." not in localization._KEYS
    assert translate("байт", "en", "conflict") == "Conflicting changes."


def test_missing_template_and_parameters_stay_safe(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    unknown = Message("Неизвестный шаблон {value}.", {"value": "x"})
    assert translate(unknown, "en", "conflict") == "Conflicting changes."
    assert translate(unknown, "en") == "Could not complete the operation."
    assert translate(unknown, "ru") == "Не удалось выполнить операцию."
    monkeypatch.setitem(
        MESSAGES,
        "bounds",
        {"ru": "от {low} до {high}", "en": "between {start} and {high}.", "zh-Hans": ""},
    )
    broken = Message("значение должно быть в диапазоне от {low} до {high}", {"low": 0, "high": 8})
    assert translate(broken, "en") == "Could not complete the operation."
    assert translate(broken, "ru") == "от 0 до 8"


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


def test_composite_user_diagnostic_keeps_its_reason(tmp_path: Path) -> None:
    """Отказ по контуру сохраняет запись и объяснение на выбранном языке."""
    service = DictionaryService(tmp_path)
    service.save_user_entry("客", "きャく", ("HHL",))
    with closing(sqlite3.connect(tmp_path / ARCHIVES_NAME)) as db, db:
        db.execute("UPDATE sources SET manifest = json_remove(manifest, '$.user_contours')")
    with pytest.raises(DictionaryError) as failure:
        service.user_entries()
    original = failure.value.to_json()
    assert original["kind"] == "conflict"
    assert "деления на моры" in str(original["message"])
    for locale, reason in (
        ("ru", "деления на моры"),
        ("en", "mora segmentation version"),
        ("zh-Hans", "分拍版本"),
    ):
        error = {"kind": original["kind"], "message": original["message"], "location": None}
        message = localize({"ok": False, "error": error}, locale)["error"]["message"]
        assert "客 — きャく" in message
        assert reason in message


def _audio_error_calls() -> list[tuple[Path, int, ast.Call]]:
    root = Path(__file__).resolve().parents[1] / "src" / "anki_toolkit"
    files = [*list((root / "audio").glob("*.py")), root / "anki" / "audio_ui.py"]
    calls = []
    for path in files:
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id == "AudioError"
            ):
                calls.append((path, node.lineno, node))
    return calls


def _audio_error_argument(path: Path, line: int, call: ast.Call, name: str) -> str:
    argument = (
        call.args[0]
        if name == "kind" and call.args
        else next((item.value for item in call.keywords if item.arg == name), None)
    )
    if not isinstance(argument, ast.Constant) or not isinstance(argument.value, str):
        raise AssertionError(f"AudioError {name} должен быть строковым литералом: {path}:{line}")
    return argument.value


_AUDIO_REASONS = [
    "audioHubChanged",
    "audioHubMetadata",
    "audioCatalogMissing",
    "audioCatalogInvalid",
    "audioHubUnavailable",
    "audioHubHttp",
    "audioDownloadUnavailable",
    "audioDownloadHttp",
    "audioManifestMismatch",
    "audioManifestInvalid",
    "audioPendingModel",
    "audioStyleMissing",
    "audioVoiceUnavailable",
]
_TRANSPORT_REASONS = {
    "audioHubUnavailable",
    "audioHubHttp",
    "audioDownloadUnavailable",
    "audioDownloadHttp",
}


def test_audio_error_kinds_have_localized_messages() -> None:
    kinds = set()
    reasons = set()
    for path, line, call in _audio_error_calls():
        kinds.add(_audio_error_argument(path, line, call, "kind"))
        if any(
            item.arg == "reason"
            and isinstance(item.value, ast.Constant)
            and isinstance(item.value.value, str)
            for item in call.keywords
        ):
            reasons.add(_audio_error_argument(path, line, call, "reason"))
    assert "model" in kinds
    assert "busy" in kinds
    assert "closed" in kinds
    assert reasons == set(_AUDIO_REASONS) - _TRANSPORT_REASONS
    aliases = {"audio.accent": "audio.errorAccent", "audio.reading": "audio.errorReading"}
    for kind in kinds:
        key = aliases.get(f"audio.{kind}", f"audio.{kind}")
        assert key in MESSAGES, kind
        for locale in ("en", "zh-Hans"):
            assert MESSAGES[key].get(locale), (key, locale)


@pytest.mark.parametrize("reason", _AUDIO_REASONS)
@pytest.mark.parametrize("locale", ["en", "zh-Hans"])
def test_audio_error_reason_gives_specific_translation(reason: str, locale: str) -> None:
    original = {"kind": "audio.model", "message": "Исходная диагностика", "reason": reason}
    error = localize({"ok": False, "error": original}, locale)["error"]
    assert error["message"] == MESSAGES[reason][locale]
    assert error["message"] != MESSAGES["audio.model"][locale]
    assert error["reason"] == reason


@pytest.mark.parametrize("kind", ["audio.model", "audio.integrity", "audio.running", "audio.http"])
@pytest.mark.parametrize("locale", ["en", "zh-Hans"])
def test_audio_error_category_survives_localization(kind: str, locale: str) -> None:
    original = {"kind": kind, "message": "Исходная диагностика"}
    error = localize({"ok": False, "error": deepcopy(original)}, locale)["error"]
    assert error["kind"] == kind
    assert error["message"] == MESSAGES[kind][locale]
    assert error["message"] != MESSAGES["audio.uiFailure"][locale]
