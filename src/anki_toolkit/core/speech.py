"""Профили озвучивания. Единицы частоты — Гц, пауз — секунды."""

from dataclasses import asdict, dataclass
from typing import Any
from uuid import UUID

# Предел текста одного запроса озвучивания: общий для разбора карточки,
# валидации подготовки речи и сообщения об ошибке.
AUDIO_TEXT_LIMIT = 300

SYNTHESIS_FIELDS = (
    "style_id",
    "speed",
    "tempo",
    "expression",
    "pitch",
    "volume",
    "before",
    "after",
    "source_rate",
    "source_channels",
)


def _range(name: str, value: float, low: float, high: float) -> None:
    if type(value) not in (int, float) or not low <= value <= high:
        raise ValueError(f"{name} вне диапазона {low}…{high}")


@dataclass(frozen=True, slots=True)
class Band:
    hz: float
    db: float
    q: float

    def __post_init__(self) -> None:
        _range("hz", self.hz, 20, 20000)
        _range("db", self.db, -24, 24)
        _range("q", self.q, 0.1, 30)


@dataclass(frozen=True, slots=True)
class Compressor:
    threshold: float = 0.125893
    ratio: float = 1.5
    attack_ms: float = 10
    release_ms: float = 80
    knee: float = 2.828
    makeup: float = 1

    def __post_init__(self) -> None:
        _range("threshold", self.threshold, 1 / 1024, 1)
        _range("ratio", self.ratio, 1, 20)
        _range("attack_ms", self.attack_ms, 0.01, 2000)
        _range("release_ms", self.release_ms, 0.01, 9000)
        _range("knee", self.knee, 1, 8)
        _range("makeup", self.makeup, 1, 64)


@dataclass(frozen=True, slots=True)
class Profile:
    style_id: int | None = None
    model: str | None = None
    speed: float = 1
    tempo: float = 0.5
    expression: float = 1
    pitch: float = 0
    volume: float = 1
    before: float = 0.08
    after: float = 0.12
    source_rate: int = 44100
    source_channels: int = 1
    normalize: bool = True
    lufs: float = -19
    peak_dbtp: float = -1.5
    eq: tuple[Band, ...] = (Band(650, -1.5, 0.9), Band(2800, 1.5, 0.9))
    compressor: Compressor | None = Compressor()
    format: str = "mp3"
    rate: int = 44100
    channels: int = 1
    kbps: int = 192

    def __post_init__(self) -> None:
        if self.model is not None:
            try:
                if not isinstance(self.model, str) or str(UUID(self.model)) != self.model:
                    raise ValueError
            except ValueError as exc:
                raise ValueError("Укажите канонический UUID модели") from exc
        if self.style_id is not None and (type(self.style_id) is not int or self.style_id < 0):
            raise ValueError("Укажите целый идентификатор стиля")
        _range("speed", self.speed, 0.5, 2)
        _range("tempo", self.tempo, 0, 2)
        _range("expression", self.expression, 0, 2)
        _range("pitch", self.pitch, -0.15, 0.15)
        _range("volume", self.volume, 0, 2)
        _range("before", self.before, 0, 5)
        _range("after", self.after, 0, 5)
        _range("lufs", self.lufs, -70, -5)
        _range("peak_dbtp", self.peak_dbtp, -9, 0)
        self._validate_output()

    def _validate_output(self) -> None:
        if self.format not in ("mp3", "wav") or type(self.normalize) is not bool:
            raise ValueError("Ожидаются format mp3/wav и логический normalize")
        for value in (self.channels, self.source_channels):
            if type(value) is not int or value not in (1, 2):
                raise ValueError("Поддерживаются один или два канала")
        for rate in (self.rate, self.source_rate):
            if type(rate) is not int or rate not in (32000, 44100, 48000):
                raise ValueError("Частота должна быть 32000, 44100 или 48000 Гц")
        if type(self.kbps) is not int or self.kbps not in (
            32,
            40,
            48,
            56,
            64,
            80,
            96,
            112,
            128,
            160,
            192,
            224,
            256,
            320,
        ):
            raise ValueError("Недопустимый битрейт MPEG-1 Layer III")
        if any(b.hz >= min(self.source_rate, self.rate) / 2 for b in self.eq):
            raise ValueError("Полоса EQ достигает частоты Найквиста")

    def synthesis_settings(self) -> dict[str, Any]:
        return {name: getattr(self, name) for name in SYNTHESIS_FIELDS}

    def processing_settings(self) -> dict[str, Any]:
        settings = asdict(self)
        for name in (*SYNTHESIS_FIELDS, "model"):
            settings.pop(name)
        if not self.normalize:
            settings.pop("lufs")
            settings.pop("peak_dbtp")
        if self.format == "wav":
            settings.pop("kbps")
        return settings

    def updated(self, values: dict[str, Any]) -> "Profile":
        if not isinstance(values, dict):
            raise ValueError("Профиль должен быть объектом JSON")
        data = asdict(self) | values
        try:
            if not isinstance(data["eq"], (list, tuple)):
                raise TypeError
            data["eq"] = tuple(Band(**b) for b in data["eq"])
            comp = data["compressor"]
            if comp is not None:
                data["compressor"] = Compressor(**(asdict(self.compressor or Compressor()) | comp))
            return Profile(**data)
        except TypeError as exc:
            raise ValueError("Проверьте ключи профиля, список eq и объект compressor") from exc
