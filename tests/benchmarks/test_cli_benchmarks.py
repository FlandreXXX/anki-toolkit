"""Измерения разбора диагностики argparse на разных размерах входа."""

import pytest
from pytest_benchmark.fixture import BenchmarkFixture

from anki_toolkit.cli.main import _localize_usage_message

# Размеры отличаются вчетверо: линейный разбор растёт так же, а сверхлинейный —
# квадратично и кубически, поэтому бывший шаблон на этих данных непригоден.
_SIZES = (200, 800, 3200)


@pytest.mark.parametrize("separators", _SIZES)
def test_unrecognized_message(benchmark: BenchmarkFixture, separators: int) -> None:
    """Неуспешное сопоставление: разделители повторяются, закрывающей скобки нет."""
    message = "argument " + "a: invalid choice: b (choose from c" * separators
    benchmark.extra_info.update(separators=separators, characters=len(message))

    assert benchmark(_localize_usage_message, message) == message


@pytest.mark.parametrize("size", (2_000, 20_000))
def test_recognized_message_with_long_value(benchmark: BenchmarkFixture, size: int) -> None:
    """Распознанный формат: разбор проходит строковое значение целиком."""
    message = (
        "argument <команда>: invalid choice: '"
        + "x" * size
        + "' (choose from 'config', 'dictionary', 'pitch')"
    )
    benchmark.extra_info.update(characters=len(message))

    assert benchmark(_localize_usage_message, message).startswith("аргумент <команда>:")
