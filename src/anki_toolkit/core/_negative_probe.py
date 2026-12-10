"""Временная ветка для проверки отрицательного сценария Quality Gate."""

from __future__ import annotations


def _unused_helper(value: int) -> int:
    """Код, который нарушит условия гейта и не попадёт в main."""
    result = 0
    if value > 0:
        result = value
    if value > 1:
        result = value * 2
    if value > 2:
        result = value * 3
    return result


def negative_gate_probe(value: int) -> int:
    """Заведомо проблемная функция: дублирование ветвей и неиспользуемая переменная."""
    shadow = value
    shadow = shadow + 1
    shadow = shadow + 1
    shadow = shadow + 1
    return _unused_helper(shadow) + 0
