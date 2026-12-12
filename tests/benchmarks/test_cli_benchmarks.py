"""Измерения разбора диагностики argparse на разных размерах входа."""

import pytest
from pytest_benchmark.fixture import BenchmarkFixture

from anki_toolkit.cli.main import _localize_usage_message, _split_invalid_choice

# Размеры отличаются вчетверо: линейный разбор растёт так же, а сверхлинейный —
# квадратично и кубически, поэтому бывший шаблон на этих данных непригоден.
_SIZES = (200, 800, 3200)

_VALUE_START = len(": invalid choice: ")


@pytest.mark.parametrize("separators", _SIZES)
def test_split_scans_unterminated_value(benchmark: BenchmarkFixture, separators: int) -> None:
    """Литерал значения не закрыт: разбор сканирует весь вход и только затем отклоняет его."""
    message = (
        "argument <команда>: invalid choice: '"
        + "a: invalid choice: b (choose from c" * separators
        + ")"
    )
    value_start = message.index(": invalid choice: ") + _VALUE_START
    # Сканирование не может закончиться раньше конца: кавычка только открывающая,
    # а закрывающая скобка в конце исключает отказ по неполному формату.
    assert message[value_start] == "'"
    assert message.count("'") == 1
    assert message.endswith(")")
    benchmark.extra_info.update(separators=separators, characters=len(message))

    assert benchmark(_split_invalid_choice, message) is None


@pytest.mark.parametrize("separators", _SIZES)
def test_split_repeated_separators_without_closing_paren(
    benchmark: BenchmarkFixture, separators: int
) -> None:
    """Близкий к формату вход без закрывающей скобки: прежний шаблон перебирал здесь все пары."""
    message = "argument " + "a: invalid choice: b (choose from c" * separators
    benchmark.extra_info.update(separators=separators, characters=len(message))

    assert benchmark(_split_invalid_choice, message) is None


@pytest.mark.parametrize("size", (2_000, 20_000))
def test_localize_recognized_message_with_long_value(
    benchmark: BenchmarkFixture, size: int
) -> None:
    """Распознанный формат: локализуется всё сообщение вместе с длинным значением."""
    value = "x" * size
    message = f"argument <команда>: invalid choice: '{value}' (choose from 'config', 'dictionary')"
    expected = (
        f"аргумент <команда>: недопустимое значение '{value}' (допустимо: 'config', 'dictionary')"
    )
    benchmark.extra_info.update(characters=len(message))

    assert benchmark(_localize_usage_message, message) == expected
