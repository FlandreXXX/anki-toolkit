"""Фиксированная шкала и концентрация по независимым итогам."""

from dataclasses import dataclass
from math import floor, fsum, isclose, isfinite, log10


@dataclass(frozen=True, slots=True)
class Profile:
    version: str = "suw-1"
    written: float = 0.7
    lower: float = 0.01
    upper: float = 1000
    beta: float = 0.25
    k: float = 20

    def __post_init__(self):
        values = (self.written, self.lower, self.upper, self.beta, self.k)
        if (
            not all(type(v) in (float, int) and isfinite(v) for v in values)
            or not 1e-10 <= self.written <= 1 - 1e-10
            or not 1e-12 <= self.lower * (1 + 1e-12) < self.upper <= 1e6
            or not 0 <= self.beta <= 10
            or self.k <= 0
        ):
            raise ValueError("Недопустимые параметры шкалы.")


PROFILE = Profile()


@dataclass(frozen=True, slots=True)
class Sample:
    count: int
    tokens: int
    weight: float

    def __post_init__(self):
        if (
            type(self.count) is not int
            or type(self.tokens) is not int
            or not 0 <= self.count <= self.tokens <= 2**63 - 1
            or not self.tokens
            or type(self.weight) not in (int, float)
            or not 1e-12 <= self.weight <= 1
        ):
            raise ValueError("Недопустимое наблюдение.")

    @property
    def contribution(self) -> float:
        return self.count / self.tokens * 1e6 * self.weight


@dataclass(frozen=True, slots=True)
class Calculation:
    pmw: float
    effective_pmw: float
    concentration: float | None
    effective_count: float
    smoothing: float
    points: int


def calculate(samples: tuple[Sample, ...], profile: Profile = PROFILE) -> Calculation:
    if not isclose(fsum(x.weight for x in samples), 1, abs_tol=1e-14, rel_tol=0):
        raise ValueError("Сумма весов должна быть равна единице.")
    pmw = fsum(x.contribution for x in samples)
    if not pmw:
        return Calculation(0, 0, None, 0, 0, 0)
    d = None
    if len(samples) > 1:
        dp = fsum(abs(x.contribution / pmw - x.weight) for x in samples) / 2
        d = min(1.0, dp / (1 - min(x.weight for x in samples)))
    n = (pmw / 1e6) ** 2 / fsum((x.weight / x.tokens) ** 2 * x.count for x in samples)
    s = n / (n + profile.k)
    effective = pmw * 10 ** (-profile.beta * s * (d or 0))
    return Calculation(pmw, effective, d, n, s, points(effective, profile))


def removal_floor(samples: tuple[Sample, ...]) -> int:
    """Минимум при удалении одного употребления с неизменной базой токенов."""
    alternatives = []
    for i, item in enumerate(samples):
        if item.count:
            reduced = Sample(item.count - 1, item.tokens, item.weight)
            alternatives.append(calculate((*samples[:i], reduced, *samples[i + 1 :])).points)
    return min(alternatives)


def points(value: float, profile: Profile = PROFILE) -> int:
    if not isfinite(value) or value < 0:
        raise ValueError("Недопустимая частота.")
    if value <= profile.lower:
        return 0
    if value >= profile.upper:
        return 100
    raw = 100 * log10(value / profile.lower) / log10(profile.upper / profile.lower)
    return max(1, min(99, floor(raw + 0.5)))
