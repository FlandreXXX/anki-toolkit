"""Обработка коротких записей. Измерительные ветви не меняют выходной сигнал."""

import io
import json
import math
import re
import shutil
import subprocess
import sys
import tempfile
import wave
from array import array
from dataclasses import dataclass
from pathlib import Path

from anki_toolkit.core.speech import Profile

from .transport import AudioError

# WAV PCM16 120 с при 96 кГц и двух каналах занимает меньше 47 МиБ.
MAX_SECONDS = 120
DECODE_SECONDS = MAX_SECONDS + 1
DEFAULT_BINS = 128
MAX_BINS = 4096
MAX_SOURCE_BYTES = 64 * 1024 * 1024


def check_source_size(size: int) -> None:
    if size > MAX_SOURCE_BYTES:
        raise AudioError("file", f"Файл дорожки больше {MAX_SOURCE_BYTES // (1024 * 1024)} МиБ")


def check_bins(bins: int) -> None:
    if type(bins) is not int or not 0 <= bins <= MAX_BINS:
        raise AudioError("input", f"Число интервалов должно быть от 0 до {MAX_BINS}")


@dataclass(frozen=True)
class Track:
    format: str
    rate: int
    channels: int
    seconds: float
    lufs: float
    peak_dbtp: float
    envelope: list[tuple[float, float]]


@dataclass(frozen=True)
class Processing:
    source: Track
    output: Track
    profile: Profile
    gain_db: float
    deviation_lu: float | None
    attempts: int


def _data_chunk_size(data: bytes) -> int | None:
    if len(data) < 12 or data[:4] != b"RIFF" or data[8:12] != b"WAVE":
        return None
    end = 8 + int.from_bytes(data[4:8], "little")
    if end > len(data):
        return None
    offset = 12
    found: int | None = None
    while offset < end:
        if offset + 8 > end:
            return None
        name = data[offset : offset + 4]
        size = int.from_bytes(data[offset + 4 : offset + 8], "little")
        payload = offset + 8
        if payload + size > end:
            return None
        if name == b"data" and found is None:
            found = size
        offset = payload + size + (size & 1)
    return found if offset == end else None


def pcm(data: bytes) -> tuple[int, int, bytes]:
    try:
        with wave.open(io.BytesIO(data), "rb") as wav:
            rate, channels, count = wav.getframerate(), wav.getnchannels(), wav.getnframes()
            declared = _data_chunk_size(data)
            if (
                wav.getsampwidth() != 2
                or channels not in (1, 2)
                or not 8000 <= rate <= 96000
                or count > rate * MAX_SECONDS
                or declared is None
                or declared % (2 * channels)
            ):
                raise ValueError
            samples = wav.readframes(count)
            if len(samples) != 2 * count * channels or not any(samples):
                raise ValueError
            return rate, channels, samples
    except (wave.Error, EOFError, RuntimeError, ValueError) as exc:
        raise AudioError(
            "wav",
            (
                f"Требуется неповреждённый непустой WAV PCM16 до {MAX_SECONDS} с, "
                "8–96 кГц, с одним или двумя каналами"
            ),
        ) from exc


def _track(
    fmt: str, rate: int, channels: int, raw: bytes, levels: tuple[float, float], bins: int
) -> Track:
    check_bins(bins)
    samples = array("h" if fmt == "wav-source" else "f")
    samples.frombytes(raw)
    if sys.byteorder != "little":
        samples.byteswap()
    frames = len(samples) // channels
    if not frames or len(samples) % channels:
        raise AudioError("signal", "Пустая или неполная дорожка")
    scale = 32768 if samples.typecode == "h" else 1
    bins = min(frames, bins)
    envelope = []
    for i in range(bins):
        block = samples[i * frames // bins * channels : (i + 1) * frames // bins * channels]
        envelope.append((min(block) / scale, max(block) / scale))
    return Track(fmt.removesuffix("-source"), rate, channels, frames / rate, *levels, envelope)


def _filters(p: Profile) -> str:
    layout = "mono" if p.channels == 1 else "stereo"
    chain = [f"aformat=sample_fmts=fltp:sample_rates={p.rate}:channel_layouts={layout}"]
    chain.extend(f"equalizer=f={b.hz}:t=q:w={b.q}:g={b.db}" for b in p.eq)
    if c := p.compressor:
        chain.append(
            f"acompressor=threshold={c.threshold}:ratio={c.ratio}:attack={c.attack_ms}"
            f":release={c.release_ms}:knee={c.knee}:makeup={c.makeup}:detection=rms"
        )
    return ",".join(chain)


def _meter(label: str) -> str:
    return (
        f"[{label}]aresample=192000,apad=whole_dur=0.5,loudnorm@{label}=print_format=json,anullsink"
    )


def _levels(log: str, label: str) -> tuple[float, float]:
    match = re.search(rf"\[loudnorm@{label} @ [^\]]+\]\s*(\{{[^{{}}]+\}})", log)
    if not match:
        raise AudioError("measurement", "FFmpeg не вернул измерение loudnorm")
    result = json.loads(match[1])
    loudness, peak = float(result["input_i"]), float(result["input_tp"])
    if not math.isfinite(loudness) or not math.isfinite(peak):
        raise AudioError("signal", "Тишина или сигнал ниже порога измерения LUFS")
    return loudness, peak


class Processor:
    def __init__(self, ffmpeg: str = "ffmpeg", ffprobe: str = "ffprobe"):
        self.ffmpeg = ffmpeg
        self.ffprobe = ffprobe

    @staticmethod
    def _run(tool: str, args: list[str], data: bytes = b"") -> tuple[bytes, str]:
        exe = shutil.which(tool)
        if not exe:
            raise AudioError("tool", f"Не найден инструмент {tool}")
        try:
            run = subprocess.run(
                [exe, *args], input=data, capture_output=True, timeout=90, check=False
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise AudioError("tool", f"Ошибка запуска или тайм-аут {tool}") from exc
        log = run.stderr.decode("utf8", "replace")
        if run.returncode:
            raise AudioError("processing", f"{tool}: проверьте фильтры, кодек и файл. {log[-750:]}")
        return run.stdout, log

    def _decode(self, args: list[str], graph: str, data: bytes = b"") -> tuple[bytes, str]:
        return self._run(
            self.ffmpeg,
            [
                "-hide_banner",
                "-nostats",
                "-xerror",
                *args,
                "-filter_complex",
                graph,
                "-map",
                "[out]",
                "-f",
                "f32le",
                "pipe:1",
            ],
            data,
        )

    def measure(self, path: Path, bins: int = DEFAULT_BINS) -> Track:
        with tempfile.TemporaryDirectory() as folder:
            snapshot = Path(folder) / "track"
            total = 0
            try:
                with path.open("rb") as source, snapshot.open("wb") as target:
                    while chunk := source.read(1024 * 1024):
                        total += len(chunk)
                        check_source_size(total)
                        target.write(chunk)
            except OSError as exc:
                raise AudioError(
                    "file", f"Не удалось прочитать файл или сохранить снимок {path}: {exc}"
                ) from exc
            info, _ = self._run(
                self.ffprobe,
                [
                    "-v",
                    "error",
                    "-protocol_whitelist",
                    "file",
                    "-format_whitelist",
                    "wav,mp3",
                    "-show_entries",
                    "stream=codec_name,sample_rate,channels",
                    "-select_streams",
                    "a:0",
                    "-of",
                    "json",
                    str(snapshot),
                ],
            )
            streams = json.loads(info)["streams"]
            if not streams or streams[0]["codec_name"] not in ("mp3", "pcm_s16le"):
                raise AudioError("format", "Нужен MP3 или PCM16 WAV")
            stream = streams[0]
            fmt = "mp3" if stream["codec_name"] == "mp3" else "wav"
            rate, channels = int(stream["sample_rate"]), stream["channels"]
            if channels not in (1, 2) or not 8000 <= rate <= 96000:
                raise AudioError("format", "Поддерживаются моно и стерео, 8–96 кГц")
            raw, log = self._decode(
                ["-f", fmt, "-t", str(DECODE_SECONDS), "-i", str(snapshot)],
                "[0:a]asplit[out][final];" + _meter("final"),
            )
            if len(raw) > MAX_SECONDS * rate * channels * 4:
                raise AudioError("duration", f"Дорожка длиннее {MAX_SECONDS} с")
            return _track(fmt, rate, channels, raw, _levels(log, "final"), bins)

    def process(
        self, data: bytes, p: Profile, bins: int = DEFAULT_BINS
    ) -> tuple[bytes, Processing]:
        check_source_size(len(data))
        rate, channels, samples = pcm(data)
        if any(b.hz >= rate / 2 for b in p.eq):
            raise AudioError("eq", "Частота EQ слишком высока для исходного WAV")
        graph = (
            "[0:a]asplit[src][d];"
            + _meter("src")
            + ";[d]"
            + _filters(p)
            + ",asplit[out][mix];"
            + _meter("mix")
        )
        audio, log = self._decode(["-f", "wav", "-i", "pipe:0"], graph, data)
        source = _track("wav-source", rate, channels, samples, _levels(log, "src"), bins)
        loudness, peak = _levels(log, "mix")
        gain = min(p.lufs - loudness, p.peak_dbtp - peak) if p.normalize else 0
        codec = (
            ["-c:a", "libmp3lame", "-b:a", f"{p.kbps}k"]
            if p.format == "mp3"
            else ["-c:a", "pcm_s16le"]
        )
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / f"clip.{p.format}"
            for attempt in range(1, 4):
                self._run(
                    self.ffmpeg,
                    [
                        "-v",
                        "error",
                        "-y",
                        "-f",
                        "f32le",
                        "-ar",
                        str(p.rate),
                        "-ac",
                        str(p.channels),
                        "-i",
                        "pipe:0",
                        "-af",
                        f"volume={gain}dB",
                        *codec,
                        str(path),
                    ],
                    audio,
                )
                output = self.measure(path, bins)
                if abs(output.seconds - source.seconds) > 0.01:
                    raise AudioError("duration", "Изменилась длительность записи")
                if (output.format, output.rate, output.channels) != (p.format, p.rate, p.channels):
                    raise AudioError("format", "Формат готовой записи отличается от заданного")
                if not p.normalize or output.peak_dbtp <= p.peak_dbtp:
                    delta = round(output.lufs - p.lufs, 2) if p.normalize else None
                    return path.read_bytes(), Processing(source, output, p, gain, delta, attempt)
                gain -= output.peak_dbtp - p.peak_dbtp + 0.2
        raise AudioError("peak", "Не удалось соблюсти потолок True Peak после кодирования")
