"""Подготовка произношения и синтез через уже работающий AivisSpeech."""

import json
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from threading import Event
from typing import Any
from urllib.parse import urlencode

from anki_toolkit.core.config import Config
from anki_toolkit.core.speech import AUDIO_TEXT_LIMIT, Profile
from anki_toolkit.dictionaries import DictionaryService, ErrorKind
from anki_toolkit.modules.pitch_accent import (
    Analysis,
    Contour,
    Diagnostic,
    Mora,
    RequestAnalysis,
    analyze_request,
    interpret,
)
from anki_toolkit.modules.pitch_accent.reading import ReadingRequest, parse_request

from . import models, service
from .dsp import pcm
from .transport import AudioError, request


@dataclass(frozen=True)
class Pronunciation:
    text: str
    analysis: Analysis | RequestAnalysis | None = None
    reading: str | None = None
    variant: int | None = None
    notation: str | None = None
    limitation: str | None = None
    accent: int | str | None = None


@dataclass(frozen=True)
class Prepared:
    endpoint: str
    version: str
    voice: dict[str, Any]
    pronunciation: Pronunciation
    query: dict[str, Any]
    profile: Profile
    timeout: int


_KATA = str.maketrans({n: n + 96 for n in range(0x3041, 0x3097)})
_ALIASES = str.maketrans({"ヅ": "ズ", "ヂ": "ジ", "ヲ": "オ", "ヰ": "イ", "ヱ": "エ"})
_VOWELS = {
    c: v
    for v, row in (
        ("ア", "アカガサザタダナハバパマヤラワャァヮ"),
        ("イ", "イキギシジチヂニヒビピミリィ"),
        ("ウ", "ウクグスズツヅヌフブプムユルヴュゥ"),
        ("エ", "エケゲセゼテデネヘベペメレェ"),
        ("オ", "オコゴソゾトドノホボポモヨロヲョォ"),
    )
    for c in row
}
_BENIGN_DICTIONARY_ERRORS = frozenset({ErrorKind.NOT_CONFIGURED, ErrorKind.STORAGE_MISSING})


def _canonical(text: str) -> str:
    return text.translate(_ALIASES)


def _mora_kana(parts: list[str], mora: Mora) -> str:
    if mora.text not in "ゝゞヽヾ":
        return mora.text.translate(_KATA)
    if not parts:
        raise AudioError("reading", "Знак повтора не может начинать чтение")
    if mora.text in "ゝヽ":
        return parts[-1]
    base = unicodedata.normalize("NFD", parts[-1])[0]
    text = unicodedata.normalize("NFC", base + "\u3099")
    return text if len(text) == 1 else parts[-1]


def _kana(morae: tuple[Mora, ...]) -> list[str]:
    parts = []
    for mora in morae:
        text = _mora_kana(parts, mora)
        if text == "ー":
            if not parts or parts[-1][-1] not in _VOWELS:
                raise AudioError("reading", "Укажите долгий гласный явно")
            text = _VOWELS[parts[-1][-1]]
        parts.append(text)
    return parts


def _position(contour: Contour, count: int) -> int:
    for position in (0, *contour.downsteps[:1], count):
        standard = interpret(position, count)
        if standard.tones == contour.tones and contour.following_tone in (
            None,
            standard.following_tone,
        ):
            return position or count
    raise AudioError(
        "contour", "Контур нельзя передать одной фразой. Укажите --accent или --engine-accent"
    )


def _variant(item: Analysis, selected: int | None) -> tuple[int | str, Contour]:
    if type(selected) is not int or not 0 <= selected < len(item.variants):
        raise AudioError("variant", "Нет такого варианта акцента")
    position = item.variants[selected].match.pitch["position"]
    contour = item.variants[selected].contour
    if contour is None:
        raise AudioError("contour", "Вариант непригоден. Укажите --accent или --engine-accent")
    return position, contour


def _reject_invalid_accent(
    item: Analysis,
    accent: int | None,
    variant: int | None,
    engine_accent: bool,
) -> None:
    if item.status == "invalid_accent" and accent is None and variant is None and not engine_accent:
        raise AudioError(
            "accent",
            "Словарный акцент непригоден для озвучивания. Исправьте словарную запись "
            "или явно выберите акцент движка",
        )


def _argument_contour(
    item: Analysis,
    count: int,
    accent: int | None,
    selected: int | None,
) -> tuple[int | str, Contour]:
    if accent is None:
        return _variant(item, selected)
    try:
        return accent, interpret(accent, count)
    except ValueError as exc:
        raise AudioError("input", str(exc)) from exc


def _word(
    result: Analysis | RequestAnalysis,
    term: str,
    accent: int | None,
    variant: int | None,
    engine_accent: bool,
) -> Pronunciation:
    item = result if isinstance(result, Analysis) else next(iter(result.analyses), None)
    if not item or not item.parsed or not item.morae:
        if accent is not None or variant is not None:
            raise AudioError("reading", "Для выбора акцента укажите чтение{написание}")
        return Pronunciation(term, result, limitation="Чтение и акцент определяет движок")
    parts = _kana(item.morae)
    reading = "".join(parts)
    selected = item.selected if variant is None else variant
    _reject_invalid_accent(item, accent, variant, engine_accent)
    if engine_accent or (accent is None and selected is None):
        return Pronunciation(reading, result, reading, limitation="Акцент определяет движок")
    if accent is not None:
        selected = None
    position, contour = _argument_contour(item, len(parts), accent, selected)
    pos = _position(contour, len(parts))
    parts[pos - 1] += "'"
    note = None
    if pos == len(parts):
        note = "В изоляции нет различия хэйбан и одака. Для одной моры API задаёт высокий тон."
    return Pronunciation(term, result, reading, selected, "".join(parts), note, position)


def _dictionary_failure(result: Analysis | RequestAnalysis) -> Diagnostic | None:
    if isinstance(result, RequestAnalysis):
        if result.status != "dictionary_error":
            return None
        diagnostics = (result.diagnostic, *(item.diagnostic for item in result.analyses))
    else:
        diagnostics = (result.diagnostic,)
    for diagnostic in diagnostics:
        if (
            diagnostic is not None
            and diagnostic.dictionary_kind is not None
            and diagnostic.dictionary_kind not in _BENIGN_DICTIONARY_ERRORS
        ):
            return diagnostic
    if isinstance(result, RequestAnalysis) and result.status == "dictionary_error":
        return Diagnostic("dictionary_error", "Ошибка словарного хранилища")
    return None


def _check_dictionary(
    result: Analysis | RequestAnalysis,
    parsed: ReadingRequest,
    accent: int | None,
    engine_accent: bool,
) -> None:
    failure = _dictionary_failure(result)
    if failure is None:
        return
    if parsed.mode == "single" and (accent is not None or engine_accent):
        return
    raise AudioError("dictionary", f"Ошибка словаря: {failure.message}")


def analyze(
    config: Config,
    text: str,
    mode: str = "word",
    *,
    accent: int | None = None,
    variant: int | None = None,
    engine_accent: bool = False,
) -> Pronunciation:
    if not text.strip() or len(text) > AUDIO_TEXT_LIMIT or "\x00" in text:
        raise AudioError(
            "input",
            f"Нужно 1–{AUDIO_TEXT_LIMIT} символов. Разделите длинный текст по смыслу",
        )
    choices = sum((accent is not None, variant is not None, engine_accent))
    if choices > 1 or (mode == "sentence" and choices):
        raise AudioError("input", "Выберите один способ задания акцента только для слова")
    if mode == "sentence":
        return Pronunciation(text)
    if mode != "word":
        raise AudioError("input", "Укажите режим word или sentence")
    value = text if "{" in text or "}" in text else "{" + text + "}"
    try:
        parsed = parse_request(value)
    except ValueError as exc:
        raise AudioError("input", str(exc)) from exc
    if parsed.mode not in ("auto", "single"):
        raise AudioError("input", "Для синтеза выберите одно чтение")
    directory = config.dictionaries.data_dir
    result = analyze_request(value, DictionaryService(Path(directory) if directory else None))
    if result.status == "invalid_input":
        raise AudioError("input", "Некорректное чтение или написание")
    _check_dictionary(result, parsed, accent, engine_accent)
    return _word(result, parsed.term, accent, variant, engine_accent)


def _voice(endpoint: str, p: Profile, cancel: Event | None = None) -> dict[str, Any]:
    if p.style_id is None:
        raise AudioError(
            "voice",
            "Выберите стиль голоса в настройках профиля",
            reason="audioStyleMissing",
        )
    matches = [
        {
            "model": m.uuid,
            "name": m.name,
            "version": m.version,
            "speaker": speaker["uuid"],
            "speaker_name": speaker["name"],
            "style": style,
        }
        for m in models.installed(endpoint, cancel=cancel).values()
        for speaker in m.speakers
        for style in speaker["styles"]
        if isinstance(style, dict) and style.get("id") == p.style_id and style.get("type") == "talk"
    ]
    if len(matches) != 1 or (p.model and matches[0]["model"] != p.model):
        raise AudioError(
            "voice",
            "Модель или стиль недоступны либо идентификатор стиля неоднозначен. "
            "Выберите стиль в настройках профиля",
            reason="audioVoiceUnavailable",
        )
    return matches[0]


def _phrases(data: Any) -> list[dict[str, Any]]:
    try:
        if not isinstance(data, list) or not data:
            raise ValueError
        for phrase in data:
            moras = phrase["moras"]
            accent = phrase["accent"]
            if (
                not isinstance(moras, list)
                or type(accent) is not int
                or not 1 <= accent <= len(moras)
            ):
                raise ValueError
            if not all(isinstance(m["text"], str) and m["text"] for m in moras):
                raise ValueError
    except (KeyError, TypeError, ValueError) as exc:
        raise AudioError("incompatible", "Некорректные акцентные фразы AivisSpeech") from exc
    return data


def prepare(
    config: Config,
    pronunciation: Pronunciation,
    profile: Profile,
    *,
    cancel: Event | None = None,
) -> Prepared:
    state = service.status(config.audio, cancel=cancel)
    if state["state"] != "ready" and state["state"] != "external":
        raise AudioError("unavailable", "Запустите движок или укажите адрес внешнего сервера")
    endpoint = state["endpoint"]
    voice = _voice(endpoint, profile, cancel)
    timeout = config.audio.timeout

    def post(route: str, text: str, **extra: str) -> Any:
        params = urlencode({"speaker": profile.style_id, "text": text, **extra})
        return request(
            f"{endpoint}/{route}?{params}",
            "POST",
            timeout=timeout,
            operation=route,
            cancel=cancel,
        )

    query = post("audio_query", pronunciation.text)
    if not isinstance(query, dict):
        raise AudioError("incompatible", "Ожидался AudioQuery")
    phrases = _phrases(query.get("accent_phrases"))
    if notation := pronunciation.notation:
        phrases = _phrases(post("accent_phrases", notation, is_kana="true"))
        if len(phrases) != 1 or _canonical(
            "".join(m["text"] for m in phrases[0]["moras"][: phrases[0]["accent"]])
        ) != _canonical(notation.split("'")[0]):
            raise AudioError("accent", "Движок изменил заданную позицию акцента")
    actual = "".join(m["text"] for phrase in phrases for m in phrase["moras"])
    if pronunciation.reading and _canonical(actual) != _canonical(pronunciation.reading):
        raise AudioError("reading", f"Движок вернул {actual}. Проверьте чтение и задайте --accent")
    synthesis = profile.synthesis_settings()
    query.update(
        accent_phrases=phrases,
        kana=pronunciation.text,
        speedScale=synthesis["speed"],
        tempoDynamicsScale=synthesis["tempo"],
        intonationScale=synthesis["expression"],
        pitchScale=synthesis["pitch"],
        volumeScale=synthesis["volume"],
        prePhonemeLength=synthesis["before"],
        postPhonemeLength=synthesis["after"],
        outputSamplingRate=synthesis["source_rate"],
        outputStereo=synthesis["source_channels"] == 2,
    )
    return Prepared(endpoint, state["version"], voice, pronunciation, query, profile, timeout)


def synthesize(plan: Prepared, *, cancel: Event | None = None) -> bytes:
    data = request(
        f"{plan.endpoint}/synthesis?speaker={plan.profile.style_id}",
        "POST",
        body=json.dumps(plan.query, allow_nan=False).encode(),
        headers={"Content-Type": "application/json"},
        binary=True,
        timeout=plan.timeout,
        operation="synthesis",
        cancel=cancel,
    )
    if not isinstance(data, bytes):
        raise AudioError("wav", "Нет WAV в ответе движка")
    rate, channels, _ = pcm(data)
    if (rate, channels) != (plan.profile.source_rate, plan.profile.source_channels):
        raise AudioError("wav", "Движок изменил частоту или число каналов")
    return data
