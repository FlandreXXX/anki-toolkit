"""Команда анализа японского акцента и представление результата."""

from __future__ import annotations

import argparse
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import TYPE_CHECKING, Any

from anki_toolkit.core.config import DictionariesConfig
from anki_toolkit.core.diagnostics import TRACE_BYTES, TRACE_LIMIT

from .arguments import local_path
from .dictionary import EXIT_INVALID, EXIT_NOT_FOUND, EXIT_UNAVAILABLE, error_code, match_payload

if TYPE_CHECKING:
    from anki_toolkit.modules.pitch_accent import Analysis, RequestAnalysis


def add_commands(
    parser: argparse.ArgumentParser, add_common: Callable[[argparse.ArgumentParser], None]
) -> None:
    actions = parser.add_subparsers(dest="pitch_command", metavar="<действие>", required=True)
    command = actions.add_parser("analyze", help="разобрать чтение и найти точный акцент")
    command.add_argument(
        "field",
        metavar="ЗАПРОС",
        help="{написание}, чтение{написание}, чтение,чтение{написание} или *{написание}",
    )
    add_common(command)
    batch = actions.add_parser("analyze-batch", help="пакетный анализ JSONL")
    add_common(batch)
    batch.add_argument("--input", type=local_path, required=True)
    batch.add_argument("--output", type=local_path, required=True)
    batch.add_argument("--problems", action="store_true")
    for action in (command, batch):
        action.add_argument("--trace-output", type=local_path)
        action.add_argument("--trace-component", action="append", default=[])
        action.add_argument("--trace-request", action="append", default=[])
        action.add_argument("--trace-limit", type=int, default=TRACE_LIMIT)
        action.add_argument("--trace-bytes", type=int, default=TRACE_BYTES)
        action.add_argument("--detailed", action="store_true")
        action.add_argument("--profile", type=local_path)


def run(value: str, config: DictionariesConfig) -> tuple[int, Analysis | RequestAnalysis]:
    from anki_toolkit.core.diagnostics import current
    from anki_toolkit.dictionaries import DictionaryService, ErrorKind
    from anki_toolkit.modules.pitch_accent import (
        Analysis,
        Diagnostic,
        RequestAnalysis,
        analyze_request,
    )
    from anki_toolkit.modules.pitch_accent.reading import parse_request

    path = Path(config.data_dir) if config.data_dir is not None else None
    try:
        result = analyze_request(value, DictionaryService(path))
    except KeyboardInterrupt:
        diagnostic = Diagnostic("cancelled", "Анализ отменён.", ErrorKind.CANCELLED)
        try:
            request = parse_request(value)
        except ValueError:
            result = RequestAnalysis("dictionary_error", value, diagnostic=diagnostic)
        else:
            result = (
                Analysis("dictionary_unavailable", value, diagnostic=diagnostic)
                if request.mode == "single"
                else RequestAnalysis(
                    "dictionary_error", value, request.mode, request.term, diagnostic=diagnostic
                )
            )
    if trace := current.get():
        trace.event(
            "pitch",
            "result",
            result.status,
            reason=result.diagnostic.code if result.diagnostic else None,
            analysis=json_document(result) if trace.detailed else None,
        )
    return _result_code(result), result


def _result_code(result: Analysis | RequestAnalysis) -> int:
    if result.diagnostic is not None and result.diagnostic.dictionary_kind is not None:
        return error_code(result.diagnostic.dictionary_kind)
    return {
        "found": 0,
        "not_found": EXIT_NOT_FOUND,
        "reading_mismatch": EXIT_NOT_FOUND,
        "dictionary_unavailable": EXIT_UNAVAILABLE,
        "invalid_accent": EXIT_INVALID,
        "invalid_input": EXIT_INVALID,
        "partial": 0,
        "no_accent": EXIT_NOT_FOUND,
        "no_accent_dictionary": EXIT_UNAVAILABLE,
        "reading_not_found": EXIT_NOT_FOUND,
        "no_reading_dictionary": EXIT_UNAVAILABLE,
        "dictionary_error": max(
            (
                error_code(item.diagnostic.dictionary_kind)
                for item in getattr(result, "analyses", ())
                if item.diagnostic is not None and item.diagnostic.dictionary_kind is not None
            ),
            default=EXIT_UNAVAILABLE,
        ),
    }[result.status]


def json_document(result: Analysis | RequestAnalysis) -> dict[str, Any]:
    from anki_toolkit.modules.pitch_accent import RequestAnalysis

    if isinstance(result, RequestAnalysis):
        body = match_payload(result)
        body["analyses"] = [json_document(item) for item in result.analyses]
        return {"schema_version": 2, **body}
    body = match_payload(result)
    parsed = body.pop("parsed")
    return {
        "schema_version": 1,
        "term": parsed["term"] if parsed else None,
        "reading": parsed["reading"] if parsed else None,
        "normalized_term": parsed["normalized_term"] if parsed else None,
        "display_reading": parsed["display_reading"] if parsed else None,
        **body,
    }


def lines(result: Analysis | RequestAnalysis) -> Iterator[str]:
    from anki_toolkit.modules.pitch_accent import RequestAnalysis

    if isinstance(result, RequestAnalysis):
        if result.diagnostic is not None:
            yield result.diagnostic.message
        alternatives = [item.reading for item in result.candidates if item.decision != "selected"]
        if alternatives:
            yield "Другие чтения — " + ", ".join(alternatives)
        for item in result.analyses:
            yield from lines(item)
        return
    if result.parsed is not None:
        yield f"{result.parsed.term} — {result.parsed.display_reading}"
    if result.morae:
        yield "Моры — " + "・".join(mora.text for mora in result.morae)
    if result.diagnostic is not None:
        yield result.diagnostic.message
    if result.selected is not None:
        variant = result.variants[result.selected]
        assert variant.contour is not None
        following = variant.contour.following_tone or "не задан"
        yield f"Акцент — {''.join(variant.contour.tones)}, следующий тон — {following}."
        yield f"Источник — {variant.match.source_id}, ревизия {variant.match.revision}."
        if result.selected:
            yield f"Перед выбранным акцентом пропущено непригодных вариантов — {result.selected}."
