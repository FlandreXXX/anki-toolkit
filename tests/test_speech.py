"""Контракт озвучивания без скачивания моделей и без Anki."""

import argparse
import hashlib
import io
import json
import math
import os
import shutil
import sqlite3
import struct
import subprocess
import sys
import threading
import time
import wave
from concurrent.futures import CancelledError
from contextlib import contextmanager, suppress
from dataclasses import replace
from pathlib import Path
from threading import Event, Thread
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock
from urllib.parse import parse_qs, urlsplit

import psutil
import pytest

from anki_toolkit.anki import audio_ui, card_audio
from anki_toolkit.audio import cache, dsp, runtime, service, speech, transport
from anki_toolkit.audio import generation as generation_module
from anki_toolkit.audio.dsp import Processing, Processor, Track, pcm
from anki_toolkit.audio.executor import DaemonExecutor
from anki_toolkit.audio.generation import GenerationQueue, Operation, Request
from anki_toolkit.audio.transport import AudioError
from anki_toolkit.cli.main import main
from anki_toolkit.core.config import Config, default_config
from anki_toolkit.core.errors import ConfigError, ConfigUnknownKeyError, ConfigValueError
from anki_toolkit.core.speech import Band, Compressor, Profile
from anki_toolkit.dictionaries import DictionaryService

from .audio_http import Server as HttpServer
from .audio_http import json_route
from .audio_server import UID, Handler, Server, make_entry
from .dictionary_fixtures import archive, index, jmdict_file, pitch

tools = pytest.mark.skipif(
    not (shutil.which("ffmpeg") and shutil.which("ffprobe")), reason="Нужны FFmpeg и FFprobe"
)
# Первый синтез через localhost включает DNS, проверку peer и HTTP стенда,
# поэтому ожидание должно покрывать задержки загруженного раннера.
_LOCALHOST_QUEUE_TIMEOUT = 30


def tone(amplitude=9000):
    data = io.BytesIO()
    with wave.open(data, "wb") as stream:
        stream.setparams((1, 2, 44100, 0, "NONE", ""))
        stream.writeframes(
            b"".join(
                struct.pack("<h", int(amplitude * math.sin(2 * math.pi * i / 49)))
                for i in range(8820)
            )
        )
    return data.getvalue()


def tone_at(rate, channels, frames, amplitude=9000):
    data = io.BytesIO()
    with wave.open(data, "wb") as stream:
        stream.setparams((channels, 2, rate, 0, "NONE", ""))
        values = [
            struct.pack("<h", int(amplitude * math.sin(2 * math.pi * i / 49)))
            for i in range(frames)
        ]
        stream.writeframes(b"".join(value * channels for value in values))
    return data.getvalue()


def mixed_tone(rate=44100, seconds=1):
    frames = rate * seconds
    half = frames // 2
    values = []
    for i in range(frames):
        amplitude = 5000 if i < half else 500
        values.append(
            int(
                amplitude
                * (math.sin(2 * math.pi * 200 * i / rate) + math.sin(2 * math.pi * 2000 * i / rate))
            )
        )
    data = io.BytesIO()
    with wave.open(data, "wb") as stream:
        stream.setparams((1, 2, rate, 0, "NONE", ""))
        stream.writeframes(struct.pack(f"<{len(values)}h", *values))
    return data.getvalue()


def samples_of(data):
    return struct.unpack(f"<{len(data) // 2}h", data)


def component(samples, rate, frequency, start=0, end=None):
    window = samples[start:end]
    real = sum(
        value * math.cos(2 * math.pi * frequency * i / rate) for i, value in enumerate(window)
    )
    imag = sum(
        value * math.sin(2 * math.pi * frequency * i / rate) for i, value in enumerate(window)
    )
    return math.hypot(real, imag) * 2 / len(window)


def rms(samples, start, end):
    window = samples[start:end]
    return math.sqrt(sum(value * value for value in window) / len(window))


def measurements(data):
    rate, _, raw = pcm(data)
    samples = samples_of(raw)
    loud = int(rate * 0.15), int(rate * 0.4)
    quiet = int(rate * 0.7), int(rate * 0.95)
    spectrum = component(samples, rate, 2000, *loud) / component(samples, rate, 200, *loud)
    dynamics = rms(samples, *loud) / rms(samples, *quiet)
    return spectrum, dynamics


def riff_wav(channels, data, junk=None):
    fmt = struct.pack("<HHIIHH", 1, channels, 44100, 44100 * channels * 2, channels * 2, 16)
    body = b"fmt " + struct.pack("<I", len(fmt)) + fmt
    if junk is not None:
        body += b"JUNK" + struct.pack("<I", 1000) + junk
    body += b"data" + struct.pack("<I", len(data)) + data
    return b"RIFF" + struct.pack("<I", len(body) + 4) + b"WAVE" + body


def oversized_riff(wav):
    return wav[:4] + struct.pack("<I", len(wav)) + wav[8:]


def with_tail(wav, tail):
    body = wav[12:] + tail
    return b"RIFF" + struct.pack("<I", len(body) + 4) + b"WAVE" + body


@pytest.mark.parametrize(
    "bad",
    [
        {"speed": 0},
        {"pitch": 0.16},
        {"expression": True},
        {"tempo": 3},
        {"volume": -1},
        {"before": -1},
        {"after": None},
        {"channels": 1.0},
        {"source_rate": 0},
        {"kbps": 193},
        {"model": "x"},
        {"style_id": -1},
        {"normalize": 1},
        {"filter": "anull"},
        {"eq": {}},
        {"eq": [{"hz": 17000, "db": 3, "q": 1}], "rate": 32000},
        {"compressor": {"knee": 0}},
        {"compressor": {"attack_ms": -2}},
        {"lufs": float("nan")},
        {"peak_dbtp": 1},
        {"format": "ogg"},
        [],
    ],
)
def test_bad_profiles(bad):
    with pytest.raises(ConfigError):
        Config.from_mapping({"audio": {"profiles": {"test": bad}}})


@pytest.mark.parametrize(
    ("profile", "parameter"),
    [
        ({"bogus": 1}, "audio.profiles.voice.bogus"),
        ({"compressor": {"bogus": 1}}, "audio.profiles.voice.compressor.bogus"),
        ({"eq": [{"hz": 650, "db": 0, "q": 1, "bogus": 1}]}, "audio.profiles.voice.eq[0].bogus"),
    ],
)
def test_profile_unknown_key_is_typed(profile, parameter):
    with pytest.raises(ConfigUnknownKeyError) as captured:
        Config.from_mapping({"audio": {"profiles": {"voice": profile}}})
    assert captured.value.kind == "unknown_key"
    assert captured.value.parameter == parameter


def test_invalid_profile_value_keeps_parameter():
    with pytest.raises(ConfigValueError) as captured:
        Config.from_mapping({"audio": {"profiles": {"voice": {"speed": 0}}}})
    assert captured.value.kind == "invalid_value"
    assert captured.value.parameter == "audio.profiles"


@pytest.mark.parametrize("key", ("word_profile", "sentence_profile"))
@pytest.mark.parametrize("value", ("missing", 123))
def test_invalid_profile_reference_names_parameter(key, value):
    with pytest.raises(ConfigValueError) as captured:
        Config.from_mapping({"audio": {"profiles": {"voice": {}}, key: value}})
    assert captured.value.kind == "invalid_value"
    assert captured.value.parameter == f"audio.{key}"


def test_profiles(tmp_path, capsys):
    path = tmp_path / "voice.json"
    values = {
        "слово": {"style_id": 13, "model": UID, "compressor": {"ratio": 3}},
        "фраза": {"tempo": 0.9},
    }
    for key, value in (
        ("profiles", values),
        ("word_profile", "слово"),
        ("sentence_profile", "фраза"),
    ):
        assert main(["config", "set", "audio." + key, json.dumps(value), "-c", str(path)]) == 0
        capsys.readouterr()
    config = Config.from_mapping(json.loads(path.read_text(encoding="utf8")))
    profile = config.audio.profile("word")
    assert profile.style_id == 13
    assert profile.compressor
    assert profile.compressor.ratio == 3
    assert config.audio.profile("sentence").tempo == 0.9
    assert Config.from_mapping({"audio": {"word_profile": None}}).audio.profile("word") == Profile()
    changed = profile.updated({"compressor": {"attack_ms": 22}}).compressor
    assert changed
    assert changed.ratio == 3
    assert changed.attack_ms == 22
    assert main(["config", "reset", "audio.word_profile", "-c", str(path)]) == 0
    assert (
        Config.from_mapping(json.loads(path.read_text(encoding="utf8"))).audio.profile("word")
        == Profile()
    )
    with pytest.raises(ValueError):
        config.audio.profile("word", "другой")
    with pytest.raises(ConfigError):
        Config.from_mapping({"audio": {"profiles": []}})


def test_voice_errors_keep_concrete_reasons(monkeypatch):
    endpoint = "http://127.0.0.1:10101"
    with pytest.raises(AudioError) as error:
        speech._voice(endpoint, Profile(style_id=None))
    assert error.value.reason == "audioStyleMissing"
    monkeypatch.setattr(speech.models, "installed", lambda endpoint, cancel=None: {})
    with pytest.raises(AudioError) as error:
        speech._voice(endpoint, Profile(style_id=7))
    assert error.value.reason == "audioVoiceUnavailable"


def test_dictionary_choices(tmp_path, capsys):
    service = DictionaryService(tmp_path)
    service.save_user_entry("空く", "あく", (0, 1))
    service.save_user_entry("空く", "すく", (1,))
    service.save_user_entry("電源を切る", "でんげんをきる", ("LHHLLLL", "HHLLHLLL"))
    config = Config.from_mapping({"dictionaries": {"data_dir": str(tmp_path)}})
    assert speech.analyze(config, "あく{空く}").notation == "アク'"
    assert speech.analyze(config, "すく{空く}").notation == "ス'ク"
    assert speech.analyze(config, "あく{空く}", variant=1).notation == "ア'ク"
    assert speech.analyze(config, "電源を切る").notation == "デンゲ'ンヲキル"
    with pytest.raises(AudioError, match="одной фразой"):
        speech.analyze(config, "電源を切る", variant=1)
    assert speech.analyze(config, "電源を切る", engine_accent=True).notation is None
    assert main(["audio", "analyze", "{空く}", "--data-dir", str(tmp_path), "--json"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert {c["reading"] for c in report["analysis"]["candidates"]} == {"あく", "すく"}
    assert report["variant"] == 0


@pytest.mark.parametrize(
    ("value", "accent", "expected"),
    [
        ("あめ{雨}", 1, "ア'メ"),
        ("あめ{飴}", 0, "アメ'"),
        ("あめ{雨}", 2, "アメ'"),
        ("キョー{今日}", 1, "キョ'オ"),
        ("コーヒー{珈琲}", 3, "コオヒ'イ"),
        ("がっこう{学校}", 2, "ガッ'コウ"),
    ],
)
def test_explicit(value, accent, expected):
    result = speech.analyze(default_config(), value, accent=accent)
    assert result.notation == expected
    assert result.accent == accent
    assert bool(result.limitation) == expected.endswith("'")


def test_no_guess():
    config = default_config()
    assert speech.analyze(config, "猫星語").reading is None
    assert speech.analyze(config, "ねこ{猫星語}").reading == "ネコ"
    options: dict[str, Any]
    for value, options in (
        ("", {}),
        ("字" * 301, {}),
        ("*{雨}", {}),
        ("あめ{雨}", {"variant": 7}),
        ("雨", {"accent": 1}),
        ("雨", {"mode": "sentence", "accent": 1}),
    ):
        with pytest.raises(AudioError):
            speech.analyze(config, value, **options)


def test_analyze_wraps_input_errors():
    config = default_config()
    options: dict[str, Any]
    for value, options in (
        ("{語", {}),
        ("あめ{雨}", {"accent": 3}),
        ("あめ{雨}", {"accent": -1}),
    ):
        with pytest.raises(AudioError) as captured:
            speech.analyze(config, value, **options)
        assert captured.value.kind == "input"


def test_reading_aliases_and_iteration_marks():
    config = default_config()
    assert speech.analyze(config, "つづく{続く}").reading == "ツヅク"
    assert speech.analyze(config, "つづく{続く}", accent=2).notation == "ツヅ'ク"
    assert speech.analyze(config, "はなぢ{鼻血}").reading == "ハナヂ"
    assert speech.analyze(config, "を{乎}").reading == "ヲ"
    assert speech.analyze(config, "ゐ{井}").reading == "ヰ"
    assert speech.analyze(config, "かゝ{書}", accent=2).reading == "カカ"
    assert speech.analyze(config, "かゝ{書}", accent=2).notation == "カカ'"
    assert speech.analyze(config, "さゞ{笹}", accent=2).reading == "サザ"
    assert speech.analyze(config, "さゞ{笹}", accent=2).notation == "サザ'"


@pytest.mark.parametrize(
    ("reading", "expected"),
    [
        ("かゝ", "カカ"),
        ("カヽ", "カカ"),
        ("さゞ", "サザ"),
        ("サヾ", "サザ"),
        ("がゞ", "ガガ"),
        ("ガヾ", "ガガ"),
    ],
)
def test_iteration_marks_for_voiced_and_both_scripts(reading, expected):
    result = speech.analyze(default_config(), f"{reading}{{仮名}}", accent=2)
    assert result.reading == expected
    assert result.notation == expected + "'"


def test_dictionary_storage_error_is_operation_error(tmp_path, capsys):
    (tmp_path / "archives.sqlite3").write_bytes(b"damaged")
    config = Config.from_mapping({"dictionaries": {"data_dir": str(tmp_path)}})
    for value in ("{空く}", "あく{空く}"):
        with pytest.raises(AudioError) as captured:
            speech.analyze(config, value)
        assert captured.value.kind == "dictionary"
        assert "Ошибка словаря" in str(captured.value)
    explicit = speech.analyze(config, "あく{空く}", accent=1)
    assert explicit.reading == "アク"
    assert explicit.notation == "ア'ク"
    assert main(["audio", "analyze", "{空く}", "--data-dir", str(tmp_path), "--json"]) == 4
    error = json.loads(capsys.readouterr().out)["error"]
    assert error["kind"] == "dictionary"
    assert "Ошибка словаря" in error["message"]
    missing = Config.from_mapping({"dictionaries": {"data_dir": str(tmp_path / "missing")}})
    assert speech.analyze(missing, "猫星語").reading is None
    assert speech.analyze(missing, "あく{空く}", accent=1).reading == "アク"


def test_prepare_accepts_canonical_engine_moras(monkeypatch):
    config = default_config()
    monkeypatch.setattr(
        speech.service,
        "status",
        lambda audio, **_: {
            "state": "ready",
            "endpoint": "http://127.0.0.1:10101",
            "version": "1.3.1",
        },
    )
    monkeypatch.setattr(speech, "_voice", lambda endpoint, profile, cancel=None: {"model": "test"})
    monkeypatch.setattr(
        speech,
        "request",
        lambda url, method, **kwargs: {
            "accent_phrases": [
                {"moras": [{"text": "ツ"}, {"text": "ズ"}, {"text": "ク"}], "accent": 1}
            ]
        },
    )
    plan = speech.prepare(config, speech.analyze(config, "つづく{続く}"), Profile(style_id=1))
    assert plan.pronunciation.reading == "ツヅク"
    assert plan.query["accent_phrases"][0]["moras"][1]["text"] == "ズ"


def test_prepare_accepts_canonical_prefix_with_explicit_accent(monkeypatch):
    config = default_config()
    monkeypatch.setattr(
        speech.service,
        "status",
        lambda audio, **_: {
            "state": "ready",
            "endpoint": "http://127.0.0.1:10101",
            "version": "1.3.1",
        },
    )
    monkeypatch.setattr(speech, "_voice", lambda endpoint, profile, cancel=None: {"model": "test"})
    monkeypatch.setattr(
        speech,
        "request",
        lambda url, method, **kwargs: (
            [{"moras": [{"text": "ツ"}, {"text": "ズ"}, {"text": "ク"}], "accent": 2}]
            if "/accent_phrases?" in url
            else {
                "accent_phrases": [
                    {"moras": [{"text": "ツ"}, {"text": "ズ"}, {"text": "ク"}], "accent": 2}
                ]
            }
        ),
    )
    pronunciation = speech.analyze(config, "つづく{続く}", accent=2)
    assert pronunciation.notation == "ツヅ'ク"
    plan = speech.prepare(config, pronunciation, Profile(style_id=1))
    assert plan.pronunciation.reading == "ツヅク"
    assert plan.pronunciation.notation == "ツヅ'ク"
    assert [mora["text"] for mora in plan.query["accent_phrases"][0]["moras"]] == [
        "ツ",
        "ズ",
        "ク",
    ]


@pytest.fixture
def engine(tmp_path, monkeypatch):
    monkeypatch.setattr(speech.service.runtime, "root", lambda: tmp_path)
    requests = []

    class SpeechHandler(Handler):
        def do_POST(self):
            url = urlsplit(self.path)
            params = parse_qs(url.query)
            requests.append((url.path, params))
            phrases = [{"moras": [{"text": "ア"}, {"text": "メ"}], "accent": 1}]
            if url.path == "/audio_query":
                self.answer(200, {"accent_phrases": phrases, "kana": params["text"][0]})
            elif url.path == "/accent_phrases":
                self.answer(200, phrases)
            else:
                requests.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
                data = tone()
                self.send_response(200)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

    with Server(0) as server:
        server.RequestHandlerClass = SpeechHandler
        server.models[UID] = make_entry(UID)
        server.models[UID]["speakers"][0]["speaker"]["styles"][0]["type"] = "talk"
        thread = Thread(target=server.serve_forever, args=(0.03,))
        thread.start()
        try:
            yield ["--endpoint", f"http://127.0.0.1:{server.server_port}", "--json"], requests
        finally:
            server.shutdown()
            thread.join()


def test_transport_and_cli(engine, tmp_path, capsys):
    opts, requests = engine
    out = tmp_path / "raw.wav"
    args = [
        "audio",
        "synthesize",
        "あめ{雨}",
        "--accent",
        "1",
        "--style-id",
        "13",
        "--model",
        UID,
        "--settings",
        '{"speed":1.4,"tempo":0.1}',
        "-o",
        str(out),
        *opts,
    ]
    assert main(args) == 0
    result = json.loads(capsys.readouterr().out)
    assert out.read_bytes() == tone()
    assert requests[1] == (
        "/accent_phrases",
        {"text": ["ア'メ"], "speaker": ["13"], "is_kana": ["true"]},
    )
    assert requests[2] == ("/synthesis", {"speaker": ["13"]})
    query = requests[3]
    assert query == result["request"]["query"]
    assert query["kana"] == "雨"
    assert query["speedScale"] == 1.4
    assert query["tempoDynamicsScale"] == 0.1
    assert main(args) == 4
    assert len(requests) == 4
    capsys.readouterr()
    sentence = "雨だ。飴は？"
    assert (
        main(["audio", "prepare", sentence, "--mode", "sentence", "--style-id", "13", *opts]) == 0
    )
    assert requests[-1][1]["text"] == [sentence]
    assert json.loads(capsys.readouterr().out)["request"]["query"]["kana"] == sentence


def test_engine_errors(engine, capsys):
    opts, _ = engine
    for value, extra, kind in [
        ("雨", [], "voice"),
        ("雨", ["--style-id", "99"], "voice"),
        ("あめ{雨}", ["--style-id", "13", "--accent", "2"], "accent"),
        ("すく{空く}", ["--style-id", "13"], "reading"),
        ("雨", ["--settings", "[]"], "input"),
    ]:
        assert main(["audio", "prepare", value, *opts, *extra]) == 4
        assert json.loads(capsys.readouterr().out)["error"]["kind"] == kind
    for data in ([], [{}], [{"moras": [], "accent": 0}]):
        with pytest.raises(AudioError):
            speech._phrases(data)


@tools
def test_short_audio_and_peak(tmp_path):
    dsp = Processor()
    data = tone()
    encoded, report = dsp.process(data, Profile(lufs=-6, peak_dbtp=-8, channels=2, rate=48000), 4)
    assert report.source.seconds == 0.2
    assert report.source.envelope[0] == (-8995 / 32768, 8995 / 32768)
    assert report.output.seconds == pytest.approx(0.2, abs=0.001)
    assert report.output.peak_dbtp <= -8
    assert report.output.lufs < -8
    assert report.deviation_lu is not None
    assert report.deviation_lu < 0
    path = tmp_path / "final.mp3"
    path.write_bytes(encoded)
    assert dsp.measure(path, 4) == report.output
    dry, other = dsp.process(
        data, Profile(format="wav", normalize=False, eq=(), compressor=None), 0
    )
    assert pcm(dry) == pcm(data)
    assert other.output.envelope == []
    assert other.gain_db == 0


@tools
def test_eq_boost_and_cut():
    dsp = Processor()
    data = mixed_tone()
    dry, _ = dsp.process(data, Profile(format="wav", normalize=False, eq=(), compressor=None), 0)
    assert pcm(dry) == pcm(data)
    dry_spectrum, _ = measurements(dry)
    for db in (12, -12):
        encoded, _ = dsp.process(
            data,
            Profile(format="wav", normalize=False, eq=(Band(2000, db, 1.0),), compressor=None),
            0,
        )
        spectrum, _ = measurements(encoded)
        assert spectrum == pytest.approx(dry_spectrum * 10 ** (db / 20), rel=0.2)


@tools
def test_effects_toggle_and_reprocess_same_wav():
    dsp = Processor()
    data = mixed_tone()
    compressor = Compressor(threshold=0.05, ratio=4, attack_ms=5, release_ms=50, knee=1, makeup=1)
    profiles = {
        "dry": Profile(format="wav", normalize=False, eq=(), compressor=None),
        "eq": Profile(format="wav", normalize=False, eq=(Band(2000, 12, 1.0),), compressor=None),
        "comp": Profile(format="wav", normalize=False, eq=(), compressor=compressor),
        "both": Profile(
            format="wav",
            normalize=False,
            eq=(Band(2000, 12, 1.0),),
            compressor=compressor,
        ),
    }
    measured = {
        name: measurements(dsp.process(data, profile, 0)[0]) for name, profile in profiles.items()
    }
    dry_spectrum, dry_dynamics = measured["dry"]
    eq_spectrum, eq_dynamics = measured["eq"]
    comp_spectrum, comp_dynamics = measured["comp"]
    both_spectrum, both_dynamics = measured["both"]
    assert eq_spectrum == pytest.approx(dry_spectrum * 10 ** (12 / 20), rel=0.2)
    assert comp_spectrum == pytest.approx(dry_spectrum, rel=0.2)
    assert comp_dynamics < dry_dynamics * 0.8
    assert eq_dynamics == pytest.approx(dry_dynamics, rel=0.15)
    assert both_spectrum > dry_spectrum * 2
    assert both_dynamics < dry_dynamics * 0.8


@tools
def test_generate_reprocess(engine, tmp_path, capsys):
    opts, requests = engine
    path = tmp_path / "clip.mp3"
    raw = tmp_path / "raw.wav"
    assert (
        main(
            [
                "audio",
                "generate",
                "あめ{雨}",
                "--style-id",
                "13",
                "--raw",
                str(raw),
                "-o",
                str(path),
                *opts,
            ]
        )
        == 0
    )
    assert json.loads(capsys.readouterr().out)["processing"]["output"]["format"] == "mp3"
    total = len(requests)
    config = tmp_path / "speech.json"
    config.write_text('{"audio":{"profiles":{"test":{"format":"wav","lufs":-30}}}}')
    other = tmp_path / "other.wav"
    assert (
        main(
            ["audio", "process", str(raw), "-o", str(other), "--profile", "test", "-c", str(config)]
        )
        == 0
    )
    capsys.readouterr()
    assert main(["audio", "measure", str(other), "--bins", "5", "--json"]) == 0
    track = json.loads(capsys.readouterr().out)
    assert len(track["envelope"]) == 5
    assert track["lufs"] == pytest.approx(-30, abs=0.2)
    assert len(requests) == total


def test_audio_errors(tmp_path, capsys):
    with pytest.raises(AudioError, match="Требуется неповреждённый"):
        pcm(b"")
    for bad in (b"", b"RIFF", tone(0), tone()[:-1]):
        with pytest.raises(AudioError):
            pcm(bad)
    path = tmp_path / "test.wav"
    path.write_bytes(tone())
    output = tmp_path / "test.mp3"
    assert (
        main(
            [
                "audio",
                "process",
                str(path),
                "-o",
                str(output),
                "--ffmpeg",
                "absent-ffmpeg",
                "--json",
            ]
        )
        == 4
    )
    assert json.loads(capsys.readouterr().out)["error"]["kind"] == "tool"
    assert not output.exists()
    processor = Processor(ffprobe="absent-ffprobe")
    with pytest.raises(AudioError):
        processor.measure(path)


def test_write_failure(engine, tmp_path, capsys):
    opts, _ = engine
    output = tmp_path / "absent" / "voice.wav"
    assert main(["audio", "synthesize", "雨", "--style-id", "13", "-o", str(output), *opts]) == 4
    error = json.loads(capsys.readouterr().out)["error"]
    assert error["kind"] == "file"
    assert error["message"].startswith("Не удалось записать файл")
    assert str(output) in error["message"]
    assert not output.exists()


def test_save_preserves_os_error_diagnostics(monkeypatch, tmp_path):
    from anki_toolkit.cli import speech as cli_speech

    def fail(*args, **kwargs):
        raise OSError("диск переполнен")

    monkeypatch.setattr(cli_speech, "NamedTemporaryFile", fail)
    with pytest.raises(AudioError) as captured:
        cli_speech._save(tmp_path / "voice.wav", b"data")
    assert captured.value.kind == "file"
    assert "Не удалось записать файл" in str(captured.value)
    assert "диск переполнен" in str(captured.value)


def test_cli_error_messages(tmp_path, capsys):
    assert main(["audio", "prepare", "雨", "--settings", "{", "--json"]) == 4
    error = json.loads(capsys.readouterr().out)["error"]
    assert error == {
        "kind": "input",
        "message": "Параметры --settings содержат некорректный JSON",
    }
    missing = tmp_path / "missing.wav"
    output = tmp_path / "output.mp3"
    assert main(["audio", "process", str(missing), "-o", str(output), "--json"]) == 4
    error = json.loads(capsys.readouterr().out)["error"]
    assert error["kind"] == "file"
    assert error["message"].startswith("Не удалось прочитать файл")
    assert str(missing) in error["message"]
    assert not output.exists()
    assert main(["audio", "measure", str(missing), "--json"]) == 4
    error = json.loads(capsys.readouterr().out)["error"]
    assert error["kind"] == "file"
    assert error["message"].startswith("Не удалось прочитать файл")
    assert str(missing) in error["message"]


@pytest.mark.parametrize("error", [ValueError("сбой"), OSError("сбой")])
def test_old_audio_errors_propagate(monkeypatch, error):
    from anki_toolkit.audio import service
    from anki_toolkit.cli import audio

    def fail(*args, **kwargs):
        raise error

    monkeypatch.setattr(service, "execute", fail)
    args = argparse.Namespace(action="status", json=True)
    config = default_config()
    with pytest.raises(type(error)):
        audio.run(args, config)


@pytest.mark.parametrize("bins", (-1, 4097))
def test_bins_limit_is_operation_error(tmp_path, capsys, bins):
    path = tmp_path / "clip.wav"
    path.write_bytes(tone())
    assert main(["audio", "measure", str(path), "--bins", str(bins), "--json"]) == 4
    error = json.loads(capsys.readouterr().out)["error"]
    assert error["kind"] == "input"
    assert "от 0 до 4096" in error["message"]


def test_source_size_limit_is_not_duration_error(tmp_path, monkeypatch, capsys):
    import anki_toolkit.audio.dsp as dsp_module

    monkeypatch.setattr(dsp_module, "MAX_SOURCE_BYTES", 1024 * 1024)
    path = tmp_path / "large.wav"
    path.write_bytes(b"\0" * (1024 * 1024 + 1))
    processor = dsp_module.Processor()
    with pytest.raises(AudioError) as captured:
        processor.measure(path)
    assert captured.value.kind == "file"
    assert "Файл дорожки больше 1 МиБ" in str(captured.value)
    assert "длин" not in str(captured.value).lower()
    output = tmp_path / "output.mp3"
    assert main(["audio", "process", str(path), "-o", str(output), "--json"]) == 4
    error = json.loads(capsys.readouterr().out)["error"]
    assert error["kind"] == "file"
    assert "Файл дорожки больше 1 МиБ" in error["message"]
    assert not output.exists()
    data = path.read_bytes()
    profile = Profile()
    with pytest.raises(AudioError) as captured:
        processor.process(data, profile, 0)
    assert captured.value.kind == "file"
    assert "Файл дорожки больше 1 МиБ" in str(captured.value)


@tools
def test_measure_format_message(tmp_path):
    path = tmp_path / "narrow.wav"
    path.write_bytes(tone_at(4000, 1, 1000))
    processor = Processor()
    with pytest.raises(AudioError, match="Поддерживаются моно и стерео"):
        processor.measure(path)


@tools
def test_codec_failure(tmp_path, monkeypatch, capsys):
    import subprocess

    original = subprocess.run

    def missing_encoder(cmd, **kwargs):
        if "libmp3lame" in cmd:
            cmd[cmd.index("libmp3lame")] = "missing_encoder"
        return original(cmd, **kwargs)

    monkeypatch.setattr(subprocess, "run", missing_encoder)
    source = tmp_path / "source.wav"
    source.write_bytes(tone())
    output = tmp_path / "output.mp3"
    assert main(["audio", "process", str(source), "-o", str(output), "--json"]) == 4
    error = json.loads(capsys.readouterr().out)["error"]
    assert error["kind"] == "processing"
    assert "missing_encoder" in error["message"]
    assert not output.exists()


def test_output_conflict_keeps_previous_file(tmp_path):
    from anki_toolkit.cli.speech import _save

    path = tmp_path / "voice.wav"
    path.write_bytes(b"previous")
    with pytest.raises(FileExistsError):
        _save(path, b"new")
    assert path.read_bytes() == b"previous"
    assert list(tmp_path.iterdir()) == [path]


def test_output_revalidation_is_operation_error(engine, tmp_path, capsys, monkeypatch):
    import anki_toolkit.cli.speech as cli_speech

    opts, _ = engine
    original = cli_speech.local_path
    calls = 0

    def flaky(value, **kwargs):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise argparse.ArgumentTypeError(
                "Укажите прямой локальный путь без переходов вверх и ссылок."
            )
        return original(value, **kwargs)

    monkeypatch.setattr(cli_speech, "local_path", flaky)
    output = tmp_path / "voice.wav"
    assert main(["audio", "synthesize", "雨", "--style-id", "13", "-o", str(output), *opts]) == 4
    error = json.loads(capsys.readouterr().out)["error"]
    assert error["kind"] == "output"
    assert not output.exists()


def test_measure_revalidation_is_operation_error(tmp_path, capsys, monkeypatch):
    import anki_toolkit.cli.speech as cli_speech

    source = tmp_path / "source.wav"
    source.write_bytes(tone())
    original = cli_speech.local_path
    calls = 0

    def flaky(value, **kwargs):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise argparse.ArgumentTypeError(
                "Укажите прямой локальный путь без переходов вверх и ссылок."
            )
        return original(value, **kwargs)

    monkeypatch.setattr(cli_speech, "local_path", flaky)
    assert main(["audio", "measure", str(source), "--json"]) == 4
    error = json.loads(capsys.readouterr().out)["error"]
    assert error["kind"] == "file"


@tools
def test_measure_uses_single_snapshot(tmp_path, monkeypatch):
    first = tmp_path / "first.wav"
    first.write_bytes(tone())
    original = Processor._run
    calls = 0

    def swapping_run(tool, args, data=b"", cancel=None):
        nonlocal calls
        result = original(tool, args, data, cancel)
        calls += 1
        if calls == 1:
            first.write_bytes(tone_at(48000, 2, 9600))
        return result

    monkeypatch.setattr(Processor, "_run", staticmethod(swapping_run))
    track = Processor().measure(first, 4)
    assert (track.format, track.rate, track.channels) == ("wav", 44100, 1)
    assert track.seconds == pytest.approx(0.2, abs=0.001)


def test_pcm_rejects_broken_chunks():
    odd_frame = riff_wav(1, b"\x01\x02" * 10 + b"\x03")
    with pytest.raises(AudioError):
        pcm(odd_frame)
    truncated_junk = riff_wav(1, b"\x01\x02" * 20, junk=b"")
    with pytest.raises(AudioError):
        pcm(truncated_junk)
    overlong_container = oversized_riff(riff_wav(1, b"\x01\x00" * 20))
    with pytest.raises(AudioError):
        pcm(overlong_container)
    valid = riff_wav(1, b"\x01\x00" * 20)
    assert len(pcm(with_tail(valid, b"LIST" + struct.pack("<I", 4) + b"INFO"))[2]) == 40
    malformed_tail = with_tail(valid, b"LIST" + struct.pack("<I", 1000))
    with pytest.raises(AudioError):
        pcm(malformed_tail)


class CountingProcessor(Processor):
    def __init__(self):
        super().__init__()
        self.calls = 0

    def process(self, data, p, bins=0, *, cancel=None):
        self.calls += 1
        track = Track("wav", 44100, 1, 0.2, -19, -2, [])
        return data, Processing(track, track, p, 0, None, 1)


@pytest.fixture
def generation(engine, tmp_path):
    opts, requests = engine
    config = Config.from_mapping(
        {
            "audio": {
                "endpoint": opts[1],
                "profiles": {
                    "a": {"style_id": 13, "format": "wav"},
                    "b": {"style_id": 13, "format": "wav"},
                },
                "word_profile": "a",
                "sentence_profile": "b",
            },
            "dictionaries": {"data_dir": str(tmp_path / "dict")},
        }
    )
    return config, requests, CountingProcessor()


def test_audio_support(tmp_path, monkeypatch):
    from zipfile import ZipFile

    stream = io.BytesIO()
    with ZipFile(stream, "w") as archive_file:
        archive_file.writestr("psutil/__init__.py", "")
    payload = stream.getvalue()
    monkeypatch.setattr(audio_ui.platform, "machine", lambda: "AMD64")
    monkeypatch.setattr(audio_ui.sys, "platform", "win32")
    monkeypatch.setattr(audio_ui.sysconfig, "get_config_var", lambda _: 0)
    monkeypatch.setattr(
        audio_ui.PublicTransport, "fetch", lambda self, url, out, size, op: out.write(payload)
    )
    with pytest.raises(AudioError, match="сумма"):
        audio_ui._install_support(tmp_path, Event())
    assert not (tmp_path / "psutil").exists()
    monkeypatch.setitem(
        audio_ui._WHEELS,
        "win32",
        ("https://example.org", hashlib.sha256(payload).hexdigest(), len(payload)),
    )
    audio_ui._install_support(tmp_path, Event())
    assert (tmp_path / "psutil/__init__.py").is_file()
    with pytest.raises(AudioError, match="перезапустите"):
        audio_ui._install_support(tmp_path, Event())


def test_load_psutil_invalidates_import_cache(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(card_audio, "invalidate_caches", lambda: calls.append("invalidate"))
    monkeypatch.setattr(card_audio, "import_module", lambda name: calls.append(name))
    card_audio.load_psutil(tmp_path)
    assert calls == ["invalidate", "psutil"]


def test_audio_window_operations(generation, tmp_path, monkeypatch):
    config, _, _ = generation
    assert config.audio.enabled
    with pytest.raises(ConfigValueError):
        Config.from_mapping({"audio": {"enabled": 1}})
    assert not Config.from_mapping({"audio": {"enabled": False}}).audio.enabled

    def run(action, **args):
        return audio_ui.run(config, tmp_path, {"operation": action, **args}, Event())

    assert run("status")["engine"]["state"] == "external"
    assert run("list")["models"][0]["uuid"] == UID
    source = f"https://hub.aivis-project.com/aivm-models/{UID}"
    assert run("list")["models"][0]["source_url"] == source
    assert run("check", value=UID)["model"]["uuid"] == UID
    assert run("check", value=UID)["model"]["source_url"] == source
    assert run("stats")["cache"]["limit"] == 512 * 1024**2
    for invalid in ("recover", "remove", 1):
        with pytest.raises(ValueError):
            run(invalid)
    with pytest.raises(ValueError):
        run("preview", profile={}, text="", mode="word")
    with pytest.raises(AudioError, match="Внешним"):
        run("stop")
    monkeypatch.setattr(service, "execute", lambda *a, **kw: {"uuid": UID})
    assert run("hub", value=UID)["hub"]["uuid"] == UID
    assert run("load", value=UID)["details"]["uuid"] == UID


def test_audio_window_add_cancel_interrupts_prepare(generation, tmp_path, monkeypatch):
    config, _, _ = generation
    entered, cancel = Event(), Event()

    def slow_prepare(source, notify, *, cancel=None, expected=None):
        entered.set()
        assert cancel is not None
        assert cancel.wait(5)
        raise AudioError("closed", "Операция отменена")

    monkeypatch.setattr(audio_ui.models, "prepare", slow_prepare)
    errors = []

    def call():
        try:
            audio_ui.run(
                config,
                tmp_path,
                {"operation": "add", "value": audio_ui.models.HUB + UID},
                cancel,
            )
        except BaseException as exc:
            errors.append(exc)

    worker = Thread(target=call)
    worker.start()
    try:
        assert entered.wait(5)
        started = time.monotonic()
        cancel.set()
        worker.join(5)
        assert not worker.is_alive()
        assert time.monotonic() - started < 2
    finally:
        cancel.set()
        worker.join(2)
    assert len(errors) == 1
    assert errors[0].kind == "closed"


def test_audio_window_add_passes_expected_catalog(generation, tmp_path, monkeypatch):
    config, _, _ = generation
    seen = {}

    def execute(audio, action, value="", *, cancel=None, expected=None):
        seen.update(action=action, value=value, expected=expected)
        return {"installed": []}

    monkeypatch.setattr(service, "execute", execute)
    audio_ui.run(
        config, tmp_path, {"operation": "add", "value": UID, "expected": "digest"}, Event()
    )
    assert seen == {"action": "add", "value": UID, "expected": "digest"}
    with pytest.raises(ValueError):
        audio_ui.run(config, tmp_path, {"operation": "add", "value": UID, "expected": ""}, Event())


def test_stop_engines_waits_for_synthesis(monkeypatch):
    stopped = Event()
    errors = []

    def stop(audio, action, value="", *, engines=None, timeout=None, **kwargs):
        stopped.set()
        return {"state": "stopped"}

    monkeypatch.setattr(service, "execute", stop)
    assert generation_module._try_acquire_synthesis()

    def run():
        try:
            generation_module.stop_engines(default_config().audio, {"token"})
        except BaseException as exc:
            errors.append(exc)

    worker = Thread(target=run)
    try:
        worker.start()
        assert not stopped.wait(0.2)
    finally:
        generation_module._release_synthesis()
    worker.join(2)
    assert not worker.is_alive()
    assert not errors
    assert stopped.is_set()


def test_stop_engines_respects_timeout(monkeypatch):
    stopped = Mock()
    audio = default_config().audio
    monkeypatch.setattr(service, "execute", stopped)
    assert generation_module._try_acquire_synthesis()
    try:
        with pytest.raises(AudioError) as error:
            generation_module.stop_engines(audio, {"token"}, timeout=0.05)
    finally:
        generation_module._release_synthesis()
    stopped.assert_not_called()
    assert error.value.kind == "busy"


def test_stop_engines_cancel_while_synthesis_running(monkeypatch):
    audio = default_config().audio
    cancel = Event()
    results = []
    calls = []
    done = Event()

    def execute(
        audio_arg,
        action,
        value="",
        *,
        engines: set[str] | None = None,
        timeout=None,
        **kwargs,
    ):
        calls.append((audio_arg, action, set(engines or ()), timeout))
        done.set()
        return {"state": "stopped"}

    monkeypatch.setattr(service, "execute", execute)
    assert generation_module._try_acquire_synthesis()

    def run():
        results.append(generation_module.stop_engines(audio, {"token"}, cancel=cancel))

    worker = Thread(target=run)
    try:
        worker.start()
        time.sleep(0.1)
        cancel.set()
        worker.join(2)
        assert not worker.is_alive()
        assert results == [{"state": "unowned"}]
        assert not done.is_set()
    finally:
        generation_module._release_synthesis()
        cancel.set()
        worker.join(2)
    assert done.wait(2)
    assert len(calls) == 1
    assert calls[0][:3] == (audio, "stop", {"token"})
    assert 0 < calls[0][3] <= 5.0
    assert generation_module.shutdown_stops(2)


def test_deferred_stop_retries_and_logs_failure(monkeypatch, caplog):
    audio = default_config().audio
    calls = []
    done = Event()

    def execute(
        audio_arg,
        action,
        value="",
        *,
        engines: set[str] | None = None,
        timeout=None,
        **kwargs,
    ):
        calls.append((action, set(engines or ())))
        if len(calls) == 1:
            raise AudioError("busy", "Занято")
        done.set()
        return {"state": "stopped"}

    monkeypatch.setattr(service, "execute", execute)
    caplog.set_level("ERROR")
    generation_module._schedule_stop(audio, {"token"})
    assert done.wait(3)
    assert calls == [("stop", {"token"}), ("stop", {"token"})]
    assert "Не удалось остановить движок" in caplog.text
    assert generation_module.shutdown_stops(2)


def test_shutdown_stops_reports_pending(monkeypatch):
    audio = default_config().audio
    execute = Mock(return_value={"state": "stopped"})
    monkeypatch.setattr(service, "execute", execute)
    assert generation_module._try_acquire_synthesis()
    cancel = Event()
    cancel.set()
    try:
        assert generation_module.stop_engines(audio, {"token"}, cancel=cancel) == {
            "state": "unowned"
        }
        assert not generation_module.shutdown_stops(0.05)
    finally:
        generation_module._release_synthesis()
    assert generation_module.shutdown_stops(2)
    execute.assert_called_once()
    assert execute.call_args.args == (audio, "stop")
    assert execute.call_args.kwargs["engines"] == {"token"}
    assert 0 < execute.call_args.kwargs["timeout"] <= 5.0


@tools
def test_audio_window_preview(generation, tmp_path):
    config, requests, _ = generation
    args = {
        "operation": "preview",
        "text": "雨です。",
        "mode": "sentence",
        "profile": {"style_id": 13, "format": "wav"},
    }
    original = audio_ui.run(config, tmp_path, args, Event())
    assert original["source"]["media"] != original["output"]["media"]
    assert original["output"]["envelope"]
    requests.clear()
    args["profile"]["lufs"] = -24
    changed = audio_ui.run(config, tmp_path, args, Event())
    assert not requests
    assert original["source"] == changed["source"]
    assert original["output"]["media"] != changed["output"]["media"]
    assert config.audio.profile("sentence").lufs == -19
    assert cache.maintain(0)["source_bytes"] == len(tone())
    assert audio_ui.run(config, tmp_path, {"operation": "clear"}, Event())["cache"]["entries"] == 0


def test_preview_stops_engine_it_started(tmp_path, monkeypatch):
    config = Config.from_mapping(
        {
            "audio": {
                "profiles": {"a": {"style_id": 13}},
                "word_profile": "a",
            }
        }
    )
    stopped = []

    class FakeQueue:
        def __init__(self, config, *, engines: set[str] | None = None, cancel=None, **kwargs):
            assert engines is not None
            self.engines = engines
            self.owner = "owner"
            self.processor = SimpleNamespace(
                listenable=lambda path, *, cancel=None: (
                    Track("wav", 16000, 1, 1.0, -20.0, -2.0, []),
                    b"mp3",
                )
            )

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def submit(self, request):
            self.engines.add("token")
            recording = SimpleNamespace(source="source", path=tmp_path / "output.wav")
            return SimpleNamespace(result=lambda: recording)

    @contextmanager
    def transaction(*args, **kwargs):
        yield None

    monkeypatch.setattr(generation_module, "GenerationQueue", FakeQueue)
    monkeypatch.setattr(audio_ui.cache, "transaction", transaction)
    monkeypatch.setattr(audio_ui.cache, "lookup", lambda *args: (tmp_path / "source.wav", {}))

    def execute(audio, action, value="", *, engines=None, **kwargs):
        stopped.append((action, set(engines) if engines is not None else None))
        return {"state": "stopped"}

    monkeypatch.setattr(service, "execute", execute)
    result = audio_ui._preview(
        config,
        {"text": "雨", "mode": "word", "profile": {"style_id": 13}},
        Event(),
    )
    assert result["source"]["media"]
    assert result["output"]["media"]
    assert stopped == [("stop", {"token"})]


def test_cache_effective_inputs(generation, monkeypatch, tmp_path):
    config, requests, processor = generation
    request = Request("あめ{雨}", accent=1)
    with GenerationQueue(config, processor=processor) as queue:
        result = queue.submit(request).result(5)
        assert result.origin == "generated"
        assert result.path.read_bytes() == tone()
        assert processor.calls == 1
    requests.clear()
    profile = config.audio.profile("word", "b")
    with GenerationQueue(config, processor=processor) as queue:
        with monkeypatch.context() as patch:
            patch.setattr(speech, "analyze", lambda *a, **kw: pytest.fail("Лишний разбор"))
            patch.setattr(speech.service, "status", lambda *_: pytest.fail("Лишний HTTP"))
            hit = queue.submit(
                replace(request, profile=replace(profile, speed=1.0, kbps=64))
            ).result(5)
            assert hit.origin == "hit"
            assert hit.path == result.path
            assert processor.calls == 1
            effects = queue.submit(replace(request, profile=replace(profile, eq=()))).result(5)
            assert effects.origin == "source"
            assert effects.key != hit.key
        assert processor.calls == 2
        assert not requests
        DictionaryService(tmp_path / "dict").save_user_entry("空く", "あく", (1,))
        assert queue.submit(request).result(5).origin == "hit"
        assert not requests
        changed = queue.submit(replace(request, profile=replace(profile, pitch=0.1))).result(5)
        assert changed.source != result.source
        assert queue.submit(replace(request, force=True)).result(5).origin == "generated"
        for other in (
            Request("あめ{雨}", engine_accent=True),
            Request("雨", "sentence"),
            Request("雨？", "sentence"),
            Request("雨！", "sentence"),
        ):
            assert queue.submit(other).result(5).origin == "generated"
        for other in (
            Request("あめ{雨}", accent=2),
            Request("すく{空く}"),
            replace(request, profile=replace(profile, style_id=99)),
        ):
            operation = queue.submit(other)
            with pytest.raises(AudioError):
                operation.result(5)


def test_cache_recovery_and_budget(generation, tmp_path, monkeypatch):
    config, requests, processor = generation
    request = Request("雨", "sentence")
    part = cache.directory() / ("1" * 64 + ".part")
    with GenerationQueue(config, processor=processor) as queue:
        result = queue.submit(request).result(5)
        requests.clear()
        part.write_bytes(b"unfinished")
        assert cache.maintain(0, clear=True)["entries"] == 2
        assert not part.exists()
        result.path.write_bytes(bytes(result.path.stat().st_size))
        assert queue.submit(request).result(5).origin == "source"
        result.path.unlink()
        assert queue.submit(request).result(5).origin == "source"
        assert not requests
        result.path.unlink()
        (result.path.parent / (result.source + ".wav")).unlink()
        assert queue.submit(request).result(5).origin == "generated"
        assert requests
    stats = cache.maintain(len(tone()), prune=True)
    assert stats["removed"] == 1
    assert stats["sources"] == 0
    assert stats["bytes"] == len(tone())
    with GenerationQueue(config, processor=processor) as queue:
        assert queue.submit(request).result(5).origin == "hit"
    assert cache.maintain(0, clear=True)["entries"] == 0
    assert not result.path.exists()
    with GenerationQueue(config, processor=processor) as queue:
        with monkeypatch.context() as patch:

            def interrupt(*args):
                raise OSError("Прервано")

            patch.setattr(type(tmp_path), "replace", interrupt)
            operation = queue.submit(request)
            with pytest.raises(AudioError, match="Прервано"):
                operation.result(5)
        assert cache.maintain(0)["entries"] == 0
        assert queue.submit(request).result(5).origin == "generated"


def test_cache_maintenance_cancel_interrupts_lock_wait(generation):
    cache.directory().mkdir(parents=True, exist_ok=True)
    lock = sqlite3.connect(cache.directory() / "index.sqlite")
    try:
        lock.execute("BEGIN IMMEDIATE")
        cancel = Event()
        errors = []

        def call():
            try:
                cache.maintain(0, clear=True, cancel=cancel)
            except BaseException as exc:
                errors.append(exc)

        worker = Thread(target=call)
        worker.start()
        try:
            time.sleep(0.1)
            started = time.monotonic()
            cancel.set()
            worker.join(5)
            assert not worker.is_alive()
            assert time.monotonic() - started < 2
        finally:
            cancel.set()
            worker.join(2)
        assert len(errors) == 1
        assert errors[0].kind == "closed"
    finally:
        lock.rollback()
        lock.close()


def _fill_cache(count):
    keys = []
    with cache.transaction() as db:
        for number in range(count):
            key = hashlib.sha256(f"cache-clip-{number}".encode()).hexdigest()
            cache.publish(db, key, key, "wav", f"clip {number}".encode(), {}, "0" * 32)
            keys.append(key)
    return keys


@pytest.mark.parametrize("clear", [True, False])
def test_cache_maintenance_cancel_mid_delete_keeps_index_consistent(generation, monkeypatch, clear):
    keys = _fill_cache(cache._PRUNE_BATCH + 5)
    cancel = Event()
    deleted = []
    real_unlink = Path.unlink

    def unlink(self, *args, **kwargs):
        result = real_unlink(self, *args, **kwargs)
        if self.parent == cache.directory() and self.suffix in (".wav", ".mp3"):
            deleted.append(self)
            if len(deleted) == 2:
                cancel.set()
        return result

    with monkeypatch.context() as patch:
        patch.setattr(Path, "unlink", unlink)
        with pytest.raises(AudioError) as captured:
            cache.maintain(0, clear=clear, prune=not clear, cancel=cancel)
    assert captured.value.kind == "closed"
    assert len(deleted) == 2
    with cache.transaction() as db:
        rows = db.execute("SELECT key,format FROM clips").fetchall()
    indexed = {f"{key}.{fmt}" for key, fmt in rows}
    files = {
        path.name
        for path in cache.directory().iterdir()
        if path.suffix in (".wav", ".mp3", ".part")
    }
    assert indexed <= files
    assert all(path.name not in indexed for path in deleted)
    assert len(indexed) == len(keys) - cache._PRUNE_BATCH
    assert len(files) == len(indexed) + cache._PRUNE_BATCH - len(deleted)
    with cache.transaction() as db:
        for key, _ in rows:
            assert cache.lookup(db, key, "0" * 32)
    stats = cache.maintain(0, clear=clear, prune=not clear)
    assert stats["entries"] == 0
    assert stats["removed"] == len(indexed)
    assert not any(path.suffix in (".wav", ".mp3", ".part") for path in cache.directory().iterdir())


def test_cache_reopen_after_interrupted_clear(generation, monkeypatch):
    config, _, processor = generation
    request = Request("雨")
    _fill_cache(cache._PRUNE_BATCH)
    with cache.transaction() as db:
        db.execute("UPDATE clips SET used=0")
    with GenerationQueue(config, processor=processor) as queue:
        result = queue.submit(request).result(5)
        assert result.origin == "generated"
    cancel = Event()
    deleted = []
    real_unlink = Path.unlink

    def unlink(self, *args, **kwargs):
        result = real_unlink(self, *args, **kwargs)
        if self.parent == cache.directory() and self.suffix in (".wav", ".mp3"):
            deleted.append(self)
            if len(deleted) == 2:
                cancel.set()
        return result

    with monkeypatch.context() as patch:
        patch.setattr(Path, "unlink", unlink)
        with pytest.raises(AudioError) as captured:
            cache.maintain(0, clear=True, cancel=cancel)
    assert captured.value.kind == "closed"
    assert len(deleted) == 2
    with cache.transaction() as db:
        rows = db.execute("SELECT key,format FROM clips").fetchall()
    assert len(rows) == 2
    indexed = {f"{key}.{fmt}" for key, fmt in rows}
    assert all(cache._path(key, fmt).is_file() for key, fmt in rows)
    orphans = [
        path
        for path in cache.directory().iterdir()
        if path.suffix in (".wav", ".mp3") and path.name not in indexed
    ]
    assert orphans
    with GenerationQueue(config, processor=processor) as queue:
        assert queue.submit(request).result(5).origin == "hit"
    cache._mark_stale()
    assert cache.stale()
    cache.repair_stale()
    assert not cache.stale()
    stats = cache.maintain(0, clear=True)
    assert stats["entries"] == 0
    assert stats["removed"] == 2
    assert not any(path.suffix in (".wav", ".mp3", ".part") for path in cache.directory().iterdir())
    with cache.transaction() as db:
        assert db.execute("SELECT count(*) FROM bindings").fetchone()[0] == 0


def test_concurrent_prune_recomputes_excess(generation, monkeypatch):
    size = 1024 * 1024
    with cache.transaction() as db:
        for number in range(10):
            key = hashlib.sha256(f"concurrent-{number}".encode()).hexdigest()
            cache.publish(db, key, key, "wav", b"x" * size, {}, "0" * 32)
    limit = 8 * size
    barrier = threading.Barrier(2)
    real_prune = cache._prune

    def synchronized_prune(*args, **kwargs):
        barrier.wait(timeout=5)
        return real_prune(*args, **kwargs)

    errors: list[BaseException] = []
    results: list[dict[str, int]] = []

    def prune() -> None:
        try:
            results.append(cache.maintain(limit, prune=True))
        except BaseException as exc:
            errors.append(exc)

    with monkeypatch.context() as patch:
        patch.setattr(cache, "_prune", synchronized_prune)
        workers = [Thread(target=prune) for _ in range(2)]
        for worker in workers:
            worker.start()
        for worker in workers:
            worker.join(10)
        assert not any(worker.is_alive() for worker in workers)
    assert not errors
    assert len(results) == 2
    assert sum(item["removed"] for item in results) == 2
    stats = cache.maintain(limit)
    assert stats["bytes"] == limit


def test_queue_order_failure_and_cancellation(generation, monkeypatch):
    config, _, processor = generation
    started, release = Event(), Event()
    order = []
    original = speech.synthesize

    def synthesize(plan, *, cancel=None):
        text = plan.pronunciation.text
        order.append(text)
        if text == "一":
            started.set()
            assert release.wait(5)
        if text == "二":
            raise AudioError("timeout", "Истекло время")
        return original(plan, cancel=cancel)

    monkeypatch.setattr(speech, "synthesize", synthesize)
    with GenerationQueue(config, capacity=4, processor=processor) as queue:
        first = queue.submit(Request("一"))
        assert started.wait(5)
        assert first.state == "running"
        second = queue.submit(Request("二"), background=True)
        cancelled = queue.submit(Request("四"), background=True)
        third = queue.submit(Request("三"))
        duplicate = queue.submit(Request("一"))
        assert duplicate.id != first.id
        assert duplicate.job_id == first.job_id
        with pytest.raises(AudioError, match="заполнена"):
            queue.submit(Request("五"))
        assert first.cancel()
        assert cancelled.cancel()
        assert first.state == "cancelled"
        release.set()
        assert duplicate.result(5).origin == "generated"
        assert third.result(5).origin == "generated"
        with pytest.raises(AudioError, match="Истекло"):
            second.result(5)
        assert second.state == "error"
        assert queue.submit(Request("五")).result(5).origin == "generated"
        assert order == ["一", "三", "二", "五"]
    with pytest.raises(AudioError, match="закрыта"):
        queue.submit(Request("六"))


def test_cancel_waiting_frees_queue_capacity(generation, monkeypatch):
    config, _, processor = generation
    entered, release = Event(), Event()
    original = speech.synthesize

    def synthesize(plan, *, cancel=None):
        if plan.pronunciation.text == "一":
            entered.set()
            assert release.wait(5)
        return original(plan, cancel=cancel)

    monkeypatch.setattr(speech, "synthesize", synthesize)
    queue = GenerationQueue(config, capacity=2, processor=processor)
    try:
        first = queue.submit(Request("一"))
        assert entered.wait(5)
        waiting = queue.submit(Request("二"), background=True)
        assert waiting.cancel()
        third = queue.submit(Request("三"))
        release.set()
        assert first.result(5).origin == "generated"
        assert third.result(5).origin == "generated"
    finally:
        release.set()
        queue.close()


def test_known_voice_changes(generation):
    config, _, processor = generation
    endpoint = config.audio.endpoint
    assert endpoint
    with GenerationQueue(config, processor=processor) as queue:
        request = Request("雨")
        result = queue.submit(request).result(5)
        cache.observe_engine("https://example.org", "other")
        catalog = speech.models.installed(endpoint)
        assert queue.submit(request).result(5).origin == "hit"
        cache.observe_models(endpoint, {UID: replace(catalog[UID], version="2")}, complete=False)
        assert queue.submit(request).result(5).origin == "generated"
        cache.observe_engine(endpoint, result.identity["engine"] + "1")
        assert queue.submit(request).result(5).origin == "generated"
        cache.invalidate(endpoint, UID)
        assert queue.submit(request).result(5).origin == "generated"
        cache.observe_models(endpoint, {}, complete=True)
        assert queue.submit(request).result(5).origin == "generated"


def test_cache_hit_updates_source_usage(generation):
    config, _, processor = generation
    request = Request("雨")
    with GenerationQueue(config, processor=processor) as queue:
        result = queue.submit(request).result(5)
        with cache.transaction() as db:
            db.execute("UPDATE clips SET used=0")
        assert queue.submit(request).result(5).origin == "hit"
        with cache.transaction() as db:
            used = dict(db.execute("SELECT key,used FROM clips").fetchall())
        assert used[result.key] > 0
        assert used[result.source] > 0


def test_cache_invalidation_uses_canonical_local_endpoint(generation):
    config, _, processor = generation
    port = urlsplit(config.audio.endpoint).port
    assert port
    local = replace(config, audio=replace(config.audio, endpoint=f"http://localhost:{port}"))
    with GenerationQueue(local, processor=processor) as queue:
        first = queue.submit(Request("雨")).result(_LOCALHOST_QUEUE_TIMEOUT)
        assert first.identity["endpoint"] == f"http://127.0.0.1:{port}"
        cache.invalidate(f"http://127.0.0.1:{port}", UID)
        assert queue.submit(Request("雨")).result(_LOCALHOST_QUEUE_TIMEOUT).origin == "generated"


def test_localhost_peer_change_invalidates_binding(generation, monkeypatch):
    config, _, processor = generation
    port = urlsplit(config.audio.endpoint).port
    assert port
    local = replace(config, audio=replace(config.audio, endpoint=f"http://localhost:{port}"))
    with GenerationQueue(local, processor=processor) as queue:
        request = Request("雨")
        first = queue.submit(request).result(_LOCALHOST_QUEUE_TIMEOUT)
        assert first.identity["endpoint"] == f"http://127.0.0.1:{port}"
        with monkeypatch.context() as patch:

            def no_peer(*args):
                raise AssertionError("Попадание в кэш не должно разрешать адрес")

            patch.setattr(transport, "endpoint_peer", no_peer)
            assert queue.submit(request).result(_LOCALHOST_QUEUE_TIMEOUT).origin == "hit"
        cache.observe_engine(f"http://[::1]:{port}", "2.0.0", configured=local.audio.endpoint)
        assert queue.submit(request).result(_LOCALHOST_QUEUE_TIMEOUT).origin == "generated"


def test_late_synthesis_does_not_publish_invalidated_binding(generation, monkeypatch):
    config, _, processor = generation
    entered, release = Event(), Event()
    original = speech.synthesize

    def blocked(plan, *, cancel=None):
        entered.set()
        assert release.wait(5)
        return original(plan)

    monkeypatch.setattr(speech, "synthesize", blocked)
    try:
        with GenerationQueue(config, processor=processor) as queue:
            operation = queue.submit(Request("雨"))
            assert entered.wait(5)
            cache.observe_engine(config.audio.endpoint, "2.0.0", timeout=0)
            release.set()
            assert operation.result(5).origin == "generated"
            with cache.transaction() as db:
                assert db.execute("SELECT count(*) FROM bindings").fetchone()[0] == 0
    finally:
        release.set()


def test_model_update_during_prepare_still_publishes_binding(generation, monkeypatch):
    config, _, processor = generation
    original = speech.models.installed
    changed = False

    def installed(endpoint, *, cancel=None):
        nonlocal changed
        catalog = original(endpoint, cancel=cancel)
        if not changed:
            changed = True
            updated = {UID: replace(catalog[UID], version=f"{catalog[UID].version}-new")}
            cache.observe_models(endpoint, updated, complete=False)
            return updated
        return catalog

    monkeypatch.setattr(speech.models, "installed", installed)
    with GenerationQueue(config, processor=processor) as queue:
        request = Request("雨")
        assert queue.submit(request).result(5).origin == "generated"
        assert queue.submit(request).result(5).origin == "hit"


def test_operation_state_checks_done_before_cancel():
    class RacingFuture:
        def __init__(self):
            self.cancelled_called = False

        def cancelled(self):
            self.cancelled_called = True
            return False

        def done(self):
            return self.cancelled_called

        def exception(self):
            raise CancelledError

    operation = Operation(SimpleNamespace(id="job", state="running"))  # type: ignore[arg-type]
    operation._future = RacingFuture()  # type: ignore[assignment]
    assert operation.state == "running"


def test_owner_claims_track_live_queues(generation):
    owner = "a" * 32
    stream = cache.claim(owner)
    try:
        assert cache._owner_alive(owner)
        assert owner in cache._active_owners()
    finally:
        cache.release(owner, stream)
    assert not cache._owner_alive(owner)
    assert owner not in cache._active_owners()


def test_corrupt_cache_does_not_block_direct_operations(generation):
    config, _, processor = generation
    cache.directory().mkdir(parents=True, exist_ok=True)
    (cache.directory() / "index.sqlite").write_bytes(b"damaged")
    assert speech.service.status(config.audio)["state"] == "external"
    assert speech.models.installed(config.audio.endpoint)
    plan = speech.prepare(
        config, speech.analyze(config, "あめ{雨}", accent=1), config.audio.profile("word")
    )
    assert speech.synthesize(plan)
    with GenerationQueue(config, processor=processor) as queue:
        operation = queue.submit(Request("雨"))
        with pytest.raises(AudioError) as captured:
            operation.result(5)
    assert captured.value.kind == "cache"
    assert cache.maintain(0, clear=True)["entries"] == 0
    with GenerationQueue(config, processor=processor) as queue:
        assert queue.submit(Request("雨")).result(5).origin == "generated"


def test_observe_failure_marks_cache_stale_and_recovers(generation, monkeypatch):
    config, _, processor = generation
    with GenerationQueue(config, processor=processor) as queue:
        assert queue.submit(Request("雨")).result(5).origin == "generated"
        with monkeypatch.context() as patch:

            def locked(*args, **kwargs):
                raise AudioError("cache", "database is locked")

            patch.setattr(cache, "transaction", locked)
            cache.observe_engine(config.audio.endpoint, "2.0.0")
            cache.observe_models(config.audio.endpoint, {}, complete=True)
        assert cache.stale()
        assert queue.submit(Request("雨")).result(5).origin == "generated"
        assert not cache.stale()
        assert queue.submit(Request("雨")).result(5).origin == "hit"


def test_stale_marker_write_failure_blocks_hit_until_repair(generation, monkeypatch):
    config, _, processor = generation
    request = Request("雨")
    with GenerationQueue(config, processor=processor) as queue:
        assert queue.submit(request).result(5).origin == "generated"
        real_mkdir = Path.mkdir
        real_unlink = Path.unlink

        def fail_mkdir(self, *args, **kwargs):
            if self.name == cache._STALE:
                raise OSError("диск переполнен")
            return real_mkdir(self, *args, **kwargs)

        def fail_unlink(self, *args, **kwargs):
            if self.name == cache._INDEX:
                raise OSError("диск переполнен")
            return real_unlink(self, *args, **kwargs)

        def locked(*args, **kwargs):
            raise AudioError("cache", "database is locked")

        with monkeypatch.context() as patch:
            patch.setattr(cache, "transaction", locked)
            patch.setattr(Path, "mkdir", fail_mkdir)
            patch.setattr(Path, "unlink", fail_unlink)
            cache.observe_models(config.audio.endpoint, {}, complete=True)
        assert cache.stale()
        assert queue.submit(request).result(5).origin == "generated"
        assert not cache.stale()
        assert queue.submit(request).result(5).origin == "hit"


def test_unreadable_stale_markers_block_hit(generation, monkeypatch):
    config, _, processor = generation
    request = Request("雨")
    with GenerationQueue(config, processor=processor) as queue:
        assert queue.submit(request).result(5).origin == "generated"
        cache._mark_stale()
        real_iterdir = Path.iterdir

        def fail_iterdir(self):
            if self.name == cache._STALE:
                raise PermissionError("нет доступа")
            return real_iterdir(self)

        with monkeypatch.context() as patch:
            patch.setattr(Path, "iterdir", fail_iterdir)
            operation = queue.submit(request)
            with pytest.raises(AudioError) as captured:
                operation.result(5)
        assert captured.value.kind == "cache"
        assert queue.submit(request).result(5).origin == "generated"
        assert queue.submit(request).result(5).origin == "hit"


def test_clear_removes_stale_bindings_of_pinned_clips(generation, monkeypatch):
    config, _, processor = generation
    request = Request("雨")
    with GenerationQueue(config, processor=processor) as queue:
        first = queue.submit(request).result(5)
        with monkeypatch.context() as patch:

            def locked(*args, **kwargs):
                raise AudioError("cache", "database is locked")

            patch.setattr(cache, "transaction", locked)
            cache.invalidate(config.audio.endpoint, UID)
        assert cache.stale()
        before = cache.generation()
        assert cache.maintain(0, clear=True)["entries"] == 2
        assert cache.generation() > before
        assert not cache.stale()
        assert first.path.exists()
        assert queue.submit(request).result(5).origin == "generated"


def test_repair_stale_keeps_marker_if_transaction_fails(generation, monkeypatch):
    config, _, processor = generation
    request = Request("雨")
    with GenerationQueue(config, processor=processor) as queue:
        queue.submit(request).result(5)
        cache._mark_stale()
        real = cache.transaction

        @contextmanager
        def failing(*args, **kwargs):
            with real(*args, **kwargs) as db:
                yield db
                raise AudioError("cache", "диск переполнен")

        with monkeypatch.context() as patch:
            patch.setattr(cache, "transaction", failing)
            with pytest.raises(AudioError):
                cache.repair_stale()
        assert cache.stale()
        assert queue.submit(request).result(5).origin == "generated"
        assert not cache.stale()


def test_probe_ignores_locked_cache(generation):
    config, _, processor = generation
    request = Request("雨")
    with GenerationQueue(config, processor=processor) as queue:
        assert queue.submit(request).result(5).origin == "generated"
        db = sqlite3.connect(cache.directory() / "index.sqlite")
        try:
            db.execute("BEGIN IMMEDIATE")
            started = time.monotonic()
            result = speech.service.probe(config.audio.endpoint, 1.0)
            assert result["version"]
            assert time.monotonic() - started < 2.5
            assert not cache.stale()
            assert cache._pending_observations()
        finally:
            db.rollback()
            db.close()
        assert queue.submit(request).result(5).origin == "hit"
        assert not cache._pending_observations()


def test_deferred_engine_observation_invalidates_changed_engine(generation):
    config, _, processor = generation
    request = Request("雨")
    with GenerationQueue(config, processor=processor) as queue:
        assert queue.submit(request).result(5).origin == "generated"
        db = sqlite3.connect(cache.directory() / "index.sqlite")
        try:
            db.execute("BEGIN IMMEDIATE")
            cache.observe_engine(config.audio.endpoint, "2.0.0", timeout=0)
            assert cache._pending_observations()
        finally:
            db.rollback()
            db.close()
        assert queue.submit(request).result(5).origin == "generated"
        assert not cache._pending_observations()
        assert queue.submit(request).result(5).origin == "hit"


@tools
def test_cached_cli(engine, capsys, tmp_path):
    opts, requests = engine
    out = tmp_path / "copy.mp3"
    args = ["audio", "get", "雨", "--style-id", "13", *opts]
    assert main([*args, "-o", str(out)]) == 0
    assert json.loads(capsys.readouterr().out)["origin"] == "generated"
    assert out.read_bytes()
    requests.clear()
    assert main([*args, "--ffmpeg", "absent"]) == 0
    assert json.loads(capsys.readouterr().out)["origin"] == "hit"
    assert main([*args, "--settings", '{"format":"wav"}']) == 0
    assert json.loads(capsys.readouterr().out)["origin"] == "source"
    assert not requests
    assert main([*args, "--background", "雨", "--interactive", "すく{空く}"]) == 4
    assert [r["state"] for r in json.loads(capsys.readouterr().out)["results"]] == [
        "success",
        "success",
        "error",
    ]
    assert main(["audio", "cache", "--clear", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["removed"] == 3


@tools
def test_cached_cli_copy_conflict_keeps_other_results(engine, capsys, tmp_path, monkeypatch):
    import anki_toolkit.cli.speech as cli_speech

    opts, _ = engine
    out = tmp_path / "copy.mp3"
    original = cli_speech._save

    def conflicted(path, data):
        if path == out:
            path.write_bytes(b"other")
        return original(path, data)

    monkeypatch.setattr(cli_speech, "_save", conflicted)
    result = main(
        ["audio", "get", "雨", "--style-id", "13", *opts, "--background", "雪", "-o", str(out)]
    )
    assert result == 4
    document = json.loads(capsys.readouterr().out)
    assert document["failed"] == 1
    assert [item["state"] for item in document["results"]] == ["error", "success"]
    assert document["results"][0]["error"]["kind"] == "file"
    assert out.read_bytes() == b"other"


def test_cache_hit_during_generation_and_shutdown(generation, monkeypatch):
    config, _, processor = generation
    entered, release = Event(), Event()
    original = speech.synthesize

    def blocked(plan, *, cancel=None):
        entered.set()
        assert release.wait(5)
        return original(plan, cancel=cancel)

    queue = GenerationQueue(config, processor=processor)
    try:
        hit = queue.submit(Request("雨")).result(5)
        monkeypatch.setattr(speech, "synthesize", blocked)
        active = queue.submit(Request("雪"))
        assert entered.wait(5)
        assert queue.submit(Request("雨")).result(3).path == hit.path
        waiting = queue.submit(Request("風"))
        closer = Thread(target=queue.close)
        closer.start()
        with pytest.raises(CancelledError):
            waiting.result(3)
        release.set()
        closer.join(5)
        assert not closer.is_alive()
        assert active.state == "success"
    finally:
        release.set()
        queue.close()


def test_closing_queue_cancels_running_generation(generation, monkeypatch):
    config, requests, processor = generation
    entered = Event()

    def blocked(plan, *, cancel=None):
        entered.set()
        assert cancel is not None
        while not cancel.is_set():
            time.sleep(0.01)
        raise AudioError("closed", "Операция отменена")

    monkeypatch.setattr(speech, "synthesize", blocked)
    queue = GenerationQueue(config, processor=processor)
    try:
        operation = queue.submit(Request("雨"))
        assert entered.wait(5)
        queue.close(cancel=True)
        with pytest.raises(AudioError) as captured:
            operation.result(5)
        assert captured.value.kind == "closed"
        assert not any(route == "/synthesis" for route, *_ in requests)
    finally:
        queue.close()


def test_request_and_engine_wait_stop_on_cancel():
    cancel = Event()
    cancel.set()
    with pytest.raises(AudioError) as request_error:
        transport.request("http://127.0.0.1:1/api", cancel=cancel)
    assert request_error.value.kind == "closed"
    run = service.Running(0, 0.0, "", "", 0, "cpu", 1)
    with pytest.raises(AudioError) as wait_error:
        service.wait(run, 5, cancel=cancel)
    assert wait_error.value.kind == "closed"


def test_processor_run_cancels_subprocess(monkeypatch):
    cancel = Event()
    real_popen = dsp.subprocess.Popen
    processes = []
    flags = []

    def record_popen(*args, **kwargs):
        flags.append(kwargs.get("creationflags"))
        process = real_popen(*args, **kwargs)
        processes.append(process)
        return process

    def trigger():
        time.sleep(0.2)
        cancel.set()

    timer = Thread(target=trigger)
    timer.start()
    monkeypatch.setattr("anki_toolkit.audio.dsp.shutil.which", lambda _: sys.executable)
    monkeypatch.setattr(dsp.subprocess, "Popen", record_popen)
    started = time.monotonic()
    try:
        with pytest.raises(AudioError) as captured:
            Processor._run(
                sys.executable,
                ["-c", "import time; time.sleep(10)"],
                cancel=cancel,
            )
        timer.join(5)
        assert captured.value.kind == "closed"
        assert time.monotonic() - started < 5
        assert processes
        assert flags == [runtime.FLAGS]
        assert processes[0].poll() is not None
    finally:
        cancel.set()
        timer.join(5)
        for process in processes:
            if process.poll() is None:
                process.kill()
                process.wait(5)


def test_processor_run_hides_console_without_cancellation(monkeypatch):
    calls = []

    def fake_run(*args, **kwargs):
        calls.append(kwargs)
        return subprocess.CompletedProcess(args[0], 0, b"out", b"")

    monkeypatch.setattr("anki_toolkit.audio.dsp.shutil.which", lambda _: sys.executable)
    monkeypatch.setattr(dsp.subprocess, "run", fake_run)
    assert Processor._run(sys.executable, ["-version"]) == (b"out", "")
    assert calls == [
        {
            "input": b"",
            "capture_output": True,
            "timeout": dsp.FFMPEG_TIMEOUT,
            "check": False,
            "creationflags": runtime.FLAGS,
        }
    ]


def test_kill_tree_falls_back_without_psutil(monkeypatch):
    monkeypatch.setitem(sys.modules, "psutil", None)
    process = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(10)"])
    try:
        dsp.kill_tree(process, timeout=5)
        assert process.poll() is not None
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(5)


def test_processor_timeout_stops_inherited_output_children(monkeypatch, tmp_path):
    pidfile = tmp_path / "child.pid"
    script = _stdout_holding_child(pidfile)
    real_popen = dsp.subprocess.Popen
    processes = []

    def record_popen(*args, **kwargs):
        process = real_popen(*args, **kwargs)
        processes.append(process)
        return process

    monkeypatch.setattr("anki_toolkit.audio.dsp.shutil.which", lambda _: sys.executable)
    monkeypatch.setattr(dsp.subprocess, "Popen", record_popen)
    monkeypatch.setattr(dsp, "FFMPEG_TIMEOUT", 1)
    child_pid: int | None = None
    started = time.monotonic()
    try:
        with pytest.raises(AudioError) as captured:
            Processor._run(
                sys.executable,
                ["-c", script],
                cancel=Event(),
            )
        elapsed = time.monotonic() - started
        assert captured.value.kind == "tool"
        assert elapsed < 5
        assert pidfile.exists()
        child_pid = int(pidfile.read_text())
        assert _wait_dead(child_pid)
    finally:
        _cleanup_test_processes(processes, pidfile)


def test_closed_queue_failed_pin_cleanup_is_pruned(generation, monkeypatch):
    config, _, processor = generation
    request = Request("雨")
    queue = GenerationQueue(config, processor=processor)
    queue.submit(request).result(5)

    def locked(*args, **kwargs):
        raise AudioError("cache", "database is locked")

    with monkeypatch.context() as patch:
        patch.setattr(cache, "transaction", locked)
        queue.close()
    with cache.transaction() as db:
        assert db.execute("SELECT count(*) FROM pins").fetchone()[0] > 0
    assert cache.maintain(0, prune=True)["entries"] == 0
    with cache.transaction() as db:
        assert db.execute("SELECT count(*) FROM pins").fetchone()[0] == 0


def test_corrupt_reset_waits_for_active_queue(generation):
    config, _, processor = generation
    queue = GenerationQueue(config, processor=processor)
    try:
        cache.directory().mkdir(parents=True, exist_ok=True)
        (cache.directory() / "index.sqlite").write_bytes(b"damaged")
        clip = cache.directory() / ("a" * 64 + ".wav")
        clip.write_bytes(b"active")
        with pytest.raises(AudioError) as captured:
            cache.maintain(0, clear=True)
        assert captured.value.kind == "cache"
        assert clip.exists()
    finally:
        queue.close()
    assert cache.maintain(0, clear=True)["entries"] == 0
    assert not clip.exists()


def test_dictionary_stamp_ignores_journal_race(generation, tmp_path, monkeypatch):
    config, _, processor = generation
    dictionary = DictionaryService(tmp_path / "dict")
    dictionary.save_user_entry("雨", "あめ", (1,))
    request = Request("あめ{雨}")
    with GenerationQueue(config, processor=processor) as queue:
        assert queue.submit(request).result(5).origin == "generated"
        (tmp_path / "dict" / "archives.sqlite3-journal").write_bytes(b"journal")
        with monkeypatch.context() as patch:
            patch.setattr(speech, "analyze", lambda *args, **kwargs: pytest.fail("Лишний разбор"))
            assert queue.submit(request).result(5).origin == "hit"


def test_profile_parts_cover_all_fields():
    profile = Profile()
    synthesis = profile.synthesis_settings()
    processing = profile.processing_settings()
    fields = set(Profile.__dataclass_fields__)
    assert set(synthesis) | set(processing) | {"model"} == fields
    assert not set(synthesis) & set(processing)
    wav = Profile(normalize=False, format="wav")
    assert "lufs" not in wav.processing_settings()
    assert "kbps" not in wav.processing_settings()


def test_cache_schema_version_is_explicit(generation):
    with cache.transaction() as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == cache.SCHEMA_VERSION
    db = sqlite3.connect(cache.directory() / "index.sqlite")
    try:
        db.execute("PRAGMA user_version = 999")
        db.commit()
    finally:
        db.close()
    with pytest.raises(AudioError) as captured:
        cache.maintain(0, clear=True)
    assert captured.value.kind == "cache"


def test_dictionary_change_and_processing_retry(generation, tmp_path, monkeypatch):
    config, requests, processor = generation
    dictionary = DictionaryService(tmp_path / "dict")
    request = Request("あめ{雨}")
    with GenerationQueue(config, processor=processor) as queue:
        initial = queue.submit(request).result(5)
        dictionary.save_user_entry("雨", "あめ", (1,))
        with monkeypatch.context() as patch:

            def failed(*args, **kwargs):
                raise AudioError("dsp", "Ошибка обработки")

            patch.setattr(processor, "process", failed)
            operation = queue.submit(request)
            with pytest.raises(AudioError, match="Ошибка обработки"):
                operation.result(5)
        requests.clear()
        retry = queue.submit(request).result(5)
        assert not requests
        assert retry.origin == "source"
        assert retry.source != initial.source
        with cache.transaction() as db:
            db.execute("UPDATE clips SET report='{' WHERE key=?", (retry.key,))
        assert queue.submit(request).result(5).origin == "source"


def test_missing_style_and_local_start(generation, monkeypatch):
    config, _, processor = generation
    local = replace(config, audio=replace(config.audio, endpoint=None))
    calls = []

    def start(audio, action, *, engines, cancel=None):
        assert engines is None
        calls.append(action)
        return {"state": "ready", "restart_required": True}

    monkeypatch.setattr(speech.service, "execute", start)
    with GenerationQueue(local, processor=processor) as queue:
        operation = queue.submit(Request("雨", profile=Profile()))
        with pytest.raises(AudioError, match="настройках профиля"):
            operation.result(5)
        assert not calls
        operation = queue.submit(Request("雨"))
        with pytest.raises(AudioError, match="настройки"):
            operation.result(5)
        assert calls == ["start"]
        with pytest.raises(AudioError, match="режим"):
            queue.submit(Request("雨", mode="unknown"))
    with pytest.raises(ConfigValueError):
        Config.from_mapping({"audio": {"cache_mib": 0}})


def test_automatic_pronunciation_on_cached_cards(generation, monkeypatch):
    config, _, processor = generation
    requests = [Request("あめ{雨}"), Request("{雨}"), Request("雨。", "sentence")]
    with GenerationQueue(config, processor=processor) as queue:
        originals = [queue.submit(r).result(5) for r in requests]
        assert [r.identity["automatic"] for r in originals] == ["accent", "reading", ""]
    monkeypatch.setattr(speech, "analyze", lambda *a, **kw: pytest.fail("Лишний разбор"))
    with GenerationQueue(config, processor=processor) as queue:
        hits = [queue.submit(r).result(5) for r in requests]
        assert [r.identity["automatic"] for r in hits] == ["accent", "reading", ""]
        assert all(r.origin == "hit" for r in hits)


def test_transport_cancel_interrupts_established_response_wait():
    entered, release = Event(), Event()

    def slow(handler):
        entered.set()
        assert release.wait(5)
        handler.send_json(200, {"ok": True})

    errors = []
    with HttpServer({"/slow": slow}) as server:
        cancel = Event()

        def call():
            try:
                transport.request(f"http://127.0.0.1:{server.port}/slow", timeout=60, cancel=cancel)
            except BaseException as exc:
                errors.append(exc)

        worker = Thread(target=call)
        worker.start()
        try:
            assert entered.wait(5)
            started = time.monotonic()
            cancel.set()
            worker.join(5)
            assert not worker.is_alive()
            assert time.monotonic() - started < 2
        finally:
            release.set()
    assert len(errors) == 1
    assert isinstance(errors[0], AudioError)
    assert errors[0].kind == "closed"


def test_transport_cancel_interrupts_name_resolution(monkeypatch):
    entered, release = Event(), Event()

    def resolve(*_args, **_kwargs):
        entered.set()
        assert release.wait(5)
        return []

    monkeypatch.setattr(transport.socket, "getaddrinfo", resolve)
    errors = []
    cancel = Event()

    def call():
        try:
            transport.request("http://example.invalid:80/", timeout=60, cancel=cancel)
        except BaseException as exc:
            errors.append(exc)

    worker = Thread(target=call)
    worker.start()
    try:
        assert entered.wait(5)
        started = time.monotonic()
        cancel.set()
        worker.join(5)
        assert not worker.is_alive()
        assert time.monotonic() - started < 2
    finally:
        release.set()
    assert len(errors) == 1
    assert errors[0].kind == "closed"


def test_probe_cancel_interrupts_localhost_resolution(monkeypatch):
    entered, release = Event(), Event()

    def resolve(host, port, *_args, **_kwargs):
        if host == "localhost":
            entered.set()
            assert release.wait(5)
        return []

    monkeypatch.setattr(transport.socket, "getaddrinfo", resolve)
    cancel = Event()
    errors = []

    def call():
        try:
            service.probe("http://localhost:10101", 60, cancel=cancel)
        except BaseException as exc:
            errors.append(exc)

    worker = Thread(target=call)
    worker.start()
    try:
        assert entered.wait(5)
        started = time.monotonic()
        cancel.set()
        worker.join(5)
        assert not worker.is_alive()
        assert time.monotonic() - started < 2
    finally:
        release.set()
        worker.join(2)
    assert len(errors) == 1
    assert isinstance(errors[0], AudioError)
    assert errors[0].kind == "closed"


def test_probe_deadline_interrupts_localhost_resolution(monkeypatch):
    entered, release = Event(), Event()

    def resolve(host, port, *_args, **_kwargs):
        if host == "localhost":
            entered.set()
            assert release.wait(5)
        return []

    monkeypatch.setattr(transport.socket, "getaddrinfo", resolve)
    started = time.monotonic()
    try:
        with pytest.raises(AudioError) as captured:
            service.probe("http://localhost:10101", 0.15)
        assert captured.value.kind == "unavailable"
        assert entered.is_set()
        assert time.monotonic() - started < 2
    finally:
        release.set()


def test_dns_resolution_uses_bounded_workers(monkeypatch):
    calls = []
    entered = [Event() for _ in range(transport.DNS_WORKERS)]
    release = Event()

    def resolve(host, port, *_args, **_kwargs):
        index = len(calls)
        calls.append((host, port))
        if index < len(entered):
            entered[index].set()
        assert release.wait(5)
        return []

    monkeypatch.setattr(transport.socket, "getaddrinfo", resolve)
    try:
        for slot in range(transport.DNS_WORKERS):
            cancel = Event()
            errors = []

            def call(cancel=cancel, errors=errors):
                try:
                    transport.request("http://example.invalid:80/", timeout=5, cancel=cancel)
                except BaseException as exc:
                    errors.append(exc)

            worker = Thread(target=call, daemon=True)
            worker.start()
            assert entered[slot].wait(5)
            cancel.set()
            worker.join(5)
            assert not worker.is_alive()
            assert len(errors) == 1
            assert isinstance(errors[0], AudioError)
            assert errors[0].kind == "closed"

        started = time.monotonic()
        with pytest.raises(AudioError) as captured:
            transport.request("http://example.invalid:80/", timeout=0.2)
        assert captured.value.kind == "unavailable"
        assert time.monotonic() - started < 1.5
        assert len(calls) == transport.DNS_WORKERS
        names = [
            thread.name
            for thread in threading.enumerate()
            if thread.name.startswith("anki-toolkit-dns-")
        ]
        assert len(names) == transport.DNS_WORKERS
    finally:
        release.set()


def test_engine_probe_cancellation_kills_owned_subprocess(tmp_path, monkeypatch):
    root = tmp_path / "audio"
    monkeypatch.setattr(runtime, "root", lambda: root)
    engine = tmp_path / "engine"
    engine.mkdir()
    (engine / runtime.RUN).write_text("stub", encoding="utf8")
    (engine / "engine_manifest.json").write_text(
        json.dumps({"uuid": runtime.ENGINE_ID, "version": "1.3.1"}), encoding="utf8"
    )
    started, release = Event(), Event()
    real_popen = subprocess.Popen
    processes = []

    def popen(_args, **kwargs):
        process = real_popen(
            [sys.executable, "-c", "import time; time.sleep(30)"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            stdin=subprocess.DEVNULL,
            creationflags=kwargs.get("creationflags", 0),
        )
        processes.append(process)
        started.set()
        return process

    monkeypatch.setattr(runtime.subprocess, "Popen", popen)
    cancel = Event()
    errors = []

    def call():
        try:
            runtime.inspect(engine / runtime.RUN, probe=True, cancel=cancel)
        except BaseException as exc:
            errors.append(exc)

    worker = Thread(target=call)
    worker.start()
    try:
        assert started.wait(5)
        started_at = time.monotonic()
        cancel.set()
        worker.join(5)
        assert not worker.is_alive()
        assert time.monotonic() - started_at < 2
        assert processes[0].poll() is not None
    finally:
        release.set()
    assert len(errors) == 1
    assert errors[0].kind == "closed"


def test_engine_probe_drains_large_help_output(tmp_path, monkeypatch):
    engine = tmp_path / "engine"
    engine.mkdir()
    (engine / runtime.RUN).write_text("stub", encoding="utf8")
    (engine / "engine_manifest.json").write_text(
        json.dumps({"uuid": runtime.ENGINE_ID, "version": "1.3.1"}), encoding="utf8"
    )
    real_popen = subprocess.Popen

    def popen(_args, **kwargs):
        script = (
            "import sys; sys.stdout.write('x' * 300000 + '--cpu_num_threads'); sys.stdout.flush()"
        )
        return real_popen(
            [sys.executable, "-c", script],
            stdout=kwargs.get("stdout"),
            stderr=kwargs.get("stderr"),
            stdin=kwargs.get("stdin"),
            creationflags=kwargs.get("creationflags", 0),
        )

    monkeypatch.setattr(runtime.subprocess, "Popen", popen)
    monkeypatch.setattr(runtime, "ENGINE_HELP_TIMEOUT", 5)
    started = time.monotonic()
    info = runtime.inspect(engine / runtime.RUN, probe=True)
    assert info["executable"] == str(engine / runtime.RUN)
    assert time.monotonic() - started < 4


def _engine_with_stub(tmp_path):
    engine = tmp_path / "engine"
    engine.mkdir()
    (engine / runtime.RUN).write_text("stub", encoding="utf8")
    (engine / "engine_manifest.json").write_text(
        json.dumps({"uuid": runtime.ENGINE_ID, "version": "1.3.1"}), encoding="utf8"
    )
    return engine


def _stdout_holding_child(pidfile):
    return (
        "import subprocess, sys, time\n"
        "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)'])\n"
        f"open({str(pidfile)!r}, 'w').write(str(child.pid))\n"
        "time.sleep(30)\n"
    )


def _wait_dead(pid):
    deadline = time.monotonic() + 2
    while psutil.pid_exists(pid) and time.monotonic() < deadline:
        time.sleep(0.02)
    return not psutil.pid_exists(pid)


def _cleanup_test_processes(processes, pidfile):
    for process in processes:
        if process.poll() is None:
            process.kill()
            process.wait(5)
    if pidfile.exists():
        pid = int(pidfile.read_text())
        with suppress(psutil.Error):
            psutil.Process(pid).kill()


def test_engine_probe_timeout_with_inherited_stdout_child(tmp_path, monkeypatch):
    engine = _engine_with_stub(tmp_path)
    pidfile = tmp_path / "child.pid"
    script = _stdout_holding_child(pidfile)
    real_popen = subprocess.Popen
    processes = []

    def popen(_args, **kwargs):
        process = real_popen(
            [sys.executable, "-c", script],
            stdout=kwargs.get("stdout"),
            stderr=kwargs.get("stderr"),
            stdin=kwargs.get("stdin"),
            creationflags=kwargs.get("creationflags", 0),
        )
        processes.append(process)
        return process

    monkeypatch.setattr(runtime.subprocess, "Popen", popen)
    monkeypatch.setattr(runtime, "ENGINE_HELP_TIMEOUT", 0.5)
    started = time.monotonic()
    try:
        with pytest.raises(AudioError) as captured:
            runtime.inspect(engine / runtime.RUN, probe=True)
        assert captured.value.kind == "runtime"
        assert time.monotonic() - started < 3
        assert pidfile.exists()
        assert _wait_dead(int(pidfile.read_text()))
    finally:
        _cleanup_test_processes(processes, pidfile)


def test_engine_probe_cancel_with_inherited_stdout_child(tmp_path, monkeypatch):
    engine = _engine_with_stub(tmp_path)
    pidfile = tmp_path / "child.pid"
    script = _stdout_holding_child(pidfile)
    real_popen = subprocess.Popen
    processes = []

    def popen(_args, **kwargs):
        process = real_popen(
            [sys.executable, "-c", script],
            stdout=kwargs.get("stdout"),
            stderr=kwargs.get("stderr"),
            stdin=kwargs.get("stdin"),
            creationflags=kwargs.get("creationflags", 0),
        )
        processes.append(process)
        return process

    monkeypatch.setattr(runtime.subprocess, "Popen", popen)
    monkeypatch.setattr(runtime, "ENGINE_HELP_TIMEOUT", 10)
    cancel = Event()
    errors = []

    def call():
        try:
            runtime.inspect(engine / runtime.RUN, probe=True, cancel=cancel)
        except BaseException as exc:
            errors.append(exc)

    worker = Thread(target=call)
    worker.start()
    try:
        deadline = time.monotonic() + 5
        while not pidfile.exists() and time.monotonic() < deadline:
            time.sleep(0.02)
        assert pidfile.exists()
        started = time.monotonic()
        cancel.set()
        worker.join(5)
        assert not worker.is_alive()
        assert time.monotonic() - started < 2
        assert _wait_dead(int(pidfile.read_text()))
    finally:
        cancel.set()
        worker.join(2)
        _cleanup_test_processes(processes, pidfile)
    assert len(errors) == 1
    assert isinstance(errors[0], AudioError)
    assert errors[0].kind == "closed"


def test_queue_close_cancels_cold_engine_probe(tmp_path, monkeypatch):
    root = tmp_path / "audio"
    monkeypatch.setattr(runtime, "root", lambda: root)
    engine = tmp_path / "engine"
    engine.mkdir()
    executable = engine / runtime.RUN
    executable.write_text("stub", encoding="utf8")
    (engine / "engine_manifest.json").write_text(
        json.dumps({"uuid": runtime.ENGINE_ID, "version": "1.3.1"}), encoding="utf8"
    )
    started = Event()
    real_popen = subprocess.Popen
    processes = []

    def popen(_args, **kwargs):
        process = real_popen(
            [sys.executable, "-c", "import time; time.sleep(30)"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            stdin=subprocess.DEVNULL,
            creationflags=kwargs.get("creationflags", 0),
        )
        processes.append(process)
        started.set()
        return process

    monkeypatch.setattr(runtime.subprocess, "Popen", popen)
    monkeypatch.setattr(service, "check_port", lambda _port: None)
    monkeypatch.setattr(service, "_port_reserved", lambda _port: False)
    config = Config.from_mapping(
        {
            "audio": {
                "executable": str(executable),
                "port": 10199,
                "timeout": 30,
                "profiles": {"a": {"style_id": 13}},
                "word_profile": "a",
            }
        }
    )
    queue = GenerationQueue(config, processor=CountingProcessor())
    try:
        operation = queue.submit(Request("雨"))
        assert started.wait(5)
        closer = Thread(target=queue.close, kwargs={"cancel": True})
        started_at = time.monotonic()
        closer.start()
        closer.join(5)
        assert not closer.is_alive()
        assert time.monotonic() - started_at < 3
        with pytest.raises(AudioError) as captured:
            operation.result(2)
        assert captured.value.kind == "closed"
        assert processes[0].poll() is not None
        assert not (root / "process.json").exists()
    finally:
        queue.close()
        for process in processes:
            if process.poll() is None:
                process.kill()
                process.wait(2)


def test_status_cancel_interrupts_probe_wait(tmp_path, monkeypatch):
    monkeypatch.setattr(runtime, "root", lambda: tmp_path)
    entered, release = Event(), Event()

    def slow(handler):
        entered.set()
        assert release.wait(5)
        handler.send_json(200, "1.3.1")

    with HttpServer({"/version": slow}) as server:
        config = Config.from_mapping(
            {"audio": {"endpoint": f"http://127.0.0.1:{server.port}", "timeout": 30}}
        )
        cancel = Event()
        errors = []

        def call():
            try:
                service.status(config.audio, cancel=cancel)
            except BaseException as exc:
                errors.append(exc)

        worker = Thread(target=call)
        worker.start()
        try:
            assert entered.wait(5)
            started_at = time.monotonic()
            cancel.set()
            worker.join(5)
            assert not worker.is_alive()
            assert time.monotonic() - started_at < 2
        finally:
            release.set()
    assert len(errors) == 1
    assert errors[0].kind == "closed"


def test_prepare_cancel_interrupts_model_catalog_wait(tmp_path, monkeypatch):
    monkeypatch.setattr(runtime, "root", lambda: tmp_path)
    entered, release = Event(), Event()

    def slow(handler):
        entered.set()
        assert release.wait(5)
        handler.send_json(200, {})

    routes = {
        "/version": json_route("1.3.1"),
        "/engine_manifest": json_route({"uuid": runtime.ENGINE_ID}),
        "/supported_devices": json_route({"cpu": True, "cuda": False, "dml": False}),
        "/aivm_models": slow,
    }
    with HttpServer(routes) as server:
        config = Config.from_mapping(
            {
                "audio": {
                    "endpoint": f"http://127.0.0.1:{server.port}",
                    "timeout": 30,
                    "profiles": {"a": {"style_id": 13}},
                    "word_profile": "a",
                }
            }
        )
        cancel = Event()
        errors = []

        def call():
            try:
                speech.prepare(
                    config,
                    speech.Pronunciation("雨"),
                    Profile(style_id=13),
                    cancel=cancel,
                )
            except BaseException as exc:
                errors.append(exc)

        worker = Thread(target=call)
        worker.start()
        try:
            assert entered.wait(5)
            started_at = time.monotonic()
            cancel.set()
            worker.join(5)
            assert not worker.is_alive()
            assert time.monotonic() - started_at < 2
        finally:
            release.set()
    assert len(errors) == 1
    assert errors[0].kind == "closed"


def test_queue_close_pin_cleanup_uses_remaining_deadline(generation):
    config, _, processor = generation
    queue = GenerationQueue(config, processor=processor)
    queue.submit(Request("雨")).result(5)
    db = sqlite3.connect(cache.directory() / "index.sqlite")
    try:
        db.execute("BEGIN IMMEDIATE")
        started = time.monotonic()
        queue.close(timeout=0.2)
        assert time.monotonic() - started < 1.5
        assert db.execute("SELECT count(*) FROM pins").fetchone()[0] > 0
    finally:
        db.rollback()
        db.close()
    with cache.transaction() as check:
        assert check.execute("SELECT count(*) FROM pins").fetchone()[0] > 0
    queue.close(timeout=2)
    with cache.transaction() as check:
        assert check.execute("SELECT count(*) FROM pins").fetchone()[0] == 0


def test_queue_close_can_keep_pins_and_claim_for_started_playback(generation):
    config, _, processor = generation
    queue = GenerationQueue(config, processor=processor)
    queue.submit(Request("雨")).result(5)
    try:
        queue.close(keep_pins=True)
        with cache.transaction() as db:
            assert db.execute("SELECT count(*) FROM pins").fetchone()[0] > 0
        assert queue._claim is not None
    finally:
        claim, queue._claim = queue._claim, None
        if claim is not None:
            cache.release(queue.owner, claim)


@pytest.mark.parametrize("reverse", [False, True])
def test_session_close_cancels_all_queues_before_waiting(
    generation, monkeypatch, tmp_path, reverse
):
    config, _requests, processor = generation
    config_b = replace(config, audio=replace(config.audio, word_profile="b"))
    with GenerationQueue(config, processor=processor) as seeded:
        seeded.submit(Request("雨")).result(5)
    waiting = Event()
    acquire = generation_module._try_acquire_synthesis

    def observed():
        acquired = acquire()
        if not acquired:
            waiting.set()
        return acquired

    monkeypatch.setattr(generation_module, "_try_acquire_synthesis", observed)
    entered = Event()
    original = speech.synthesize

    def blocked(plan, *, cancel=None):
        if plan.pronunciation.text == "文":
            entered.set()
            assert cancel is not None
            assert cancel.wait(5)
            raise AudioError("closed", "Операция отменена")
        return original(plan, cancel=cancel)

    monkeypatch.setattr(speech, "synthesize", blocked)
    session = card_audio.Session(tmp_path)
    queues = []
    try:
        first = card_audio.Button(("雨", "word"), False, 0)
        session.submit(first, config)
        deadline = time.monotonic() + 5
        while first.operation is None and time.monotonic() < deadline:
            time.sleep(0.01)
        assert first.operation is not None
        first.operation.result(5)
        assert len(session.queues) == 1
        queue_a = session.queues[0]
        queues.append(queue_a)

        second = card_audio.Button(("文", "word"), False, 0)
        session.submit(second, config_b)
        assert entered.wait(5)
        assert len(session.queues) == 2
        queue_b = session.queues[1]
        queues.append(queue_b)
        waiting.clear()
        third = card_audio.Button(("雪", "word"), False, 0)
        session.submit(third, config)
        assert waiting.wait(5)
        if reverse:
            session.queues.reverse()
        started_at = time.monotonic()
        session.close(timeout=5)
        assert time.monotonic() - started_at < 3
        assert session.queues == []
        assert not queue_a._worker.is_alive()
        assert not queue_b._worker.is_alive()
        for operation in (second.operation, third.operation):
            assert operation is not None
            with pytest.raises((AudioError, CancelledError)):
                operation.result(1)
    finally:
        for queue in queues:
            with suppress(Exception):
                queue.close(cancel=True, timeout=1)
        session.worker.shutdown(wait=False)


def test_session_close_reports_partial_failure_and_keeps_protection(tmp_path, monkeypatch):
    from anki_toolkit.anki.lifetime import Lifetime

    life = Lifetime()
    monkeypatch.setattr(card_audio, "lifetime", life)
    session = card_audio.Session(tmp_path)
    events = []
    stopped = []

    def stop(config, action, *, engines, timeout=None):
        stopped.append((config, action, set(engines), timeout))

    monkeypatch.setattr(service, "execute", stop)
    first = Mock()
    second = Mock()
    first.config = default_config()
    second.config = default_config()
    first.cancel.side_effect = lambda: events.append("cancel1")
    second.cancel.side_effect = lambda: events.append("cancel2")

    def fail(**_kwargs):
        events.append("close1")
        raise AudioError("busy", "Очередь ещё завершает работу")

    first.close.side_effect = fail
    second.close.side_effect = lambda **_kwargs: events.append("close2")
    session.queues = [first, second]
    session.engines = {"owned"}
    session.engine_config = default_config().audio
    assert session.stack.enter_context(life.use())
    with pytest.raises(AudioError) as captured:
        session.close(timeout=0.5)
    assert captured.value.kind == "busy"
    assert events[:2] == ["cancel1", "cancel2"]
    assert "close2" in events
    assert "close1" in events
    assert session.queues == []
    assert session.closing == [first]
    assert session.engines == {"owned"}
    assert stopped == []
    assert not life.stop(timeout=0)
    first.close.side_effect = None
    session.close(timeout=0.5)
    assert session.queues == []
    assert session.engines == set()
    assert len(stopped) == 1
    assert stopped[0][:3] == (default_config().audio, "stop", {"owned"})
    assert 0 < stopped[0][3] <= 0.5
    assert life.stop(timeout=0)
    session.worker.shutdown(wait=False)


def test_session_partial_close_allows_new_queue_and_retries_old(tmp_path, monkeypatch):
    from anki_toolkit.anki.lifetime import Lifetime
    from anki_toolkit.audio import generation

    life = Lifetime()
    monkeypatch.setattr(card_audio, "lifetime", life)
    old = Mock(config=default_config())
    old.close.side_effect = AudioError("busy", "Очередь ещё завершает работу")
    new = Mock(config=default_config())
    new_op = Mock()
    new.submit.return_value = new_op
    construct = Mock(return_value=new)
    monkeypatch.setattr(generation, "GenerationQueue", construct)
    session = card_audio.Session(tmp_path)
    session.queues = [old]
    assert session.stack.enter_context(life.use())
    try:
        with pytest.raises(AudioError) as captured:
            session.close(timeout=0.5)
        assert captured.value.kind == "busy"
        assert session.queues == []
        assert session.closing == [old]
        button = card_audio.Button(("雨", "word"), False, 0)
        session.submit(button, default_config())
        assert construct.call_count == 1
        assert session.queues == [new]
        assert session.closing == [old]
        new.submit.assert_called_once()
        assert button.operation is new_op
        old.close.side_effect = None
        session.close(timeout=1)
        assert session.queues == []
        assert session.closing == []
        old.close.assert_called()
        new.close.assert_called_once()
        assert life.stop(timeout=0)
    finally:
        session.worker.shutdown(wait=False)


def test_fingerprint_cancel_interrupts_enumeration_and_file_read(tmp_path, monkeypatch):
    folder = tmp_path / "model"
    folder.mkdir()
    (folder / "a.bin").write_bytes(b"x" * (transport.CHUNK * 2 + 1))
    (folder / "b.bin").write_bytes(b"y")

    class CancelAfter(Event):
        def __init__(self, limit: int) -> None:
            super().__init__()
            self.limit = limit
            self.checks = 0

        def is_set(self) -> bool:
            self.checks += 1
            return self.checks > self.limit

    enumeration = CancelAfter(1)
    with pytest.raises(AudioError) as captured:
        runtime.fingerprint(folder, enumeration)
    assert captured.value.kind == "closed"
    assert enumeration.checks >= 2

    for name in ("a.bin", "b.bin"):
        (folder / name).unlink()
    (folder / "a.bin").write_bytes(b"x" * (transport.CHUNK * 2 + 1))
    cancel = Event()
    original_open = Path.open
    reads = 0

    class CancellingStream:
        def __init__(self, inner: Any) -> None:
            self.inner = inner

        def __enter__(self) -> "CancellingStream":
            return self

        def __exit__(self, *_args: object) -> bool:
            self.inner.close()
            return False

        def read(self, size: int = -1) -> bytes:
            nonlocal reads
            reads += 1
            chunk = self.inner.read(size)
            cancel.set()
            return chunk

    def cancelling_open(self: Path, mode: str = "r", *args: Any, **kwargs: Any) -> Any:
        stream = original_open(self, mode, *args, **kwargs)
        if self == folder / "a.bin" and mode == "rb":
            return CancellingStream(stream)
        return stream

    monkeypatch.setattr(Path, "open", cancelling_open)
    with pytest.raises(AudioError) as captured:
        runtime.fingerprint(folder, cancel)
    assert captured.value.kind == "closed"
    assert reads == 1


def test_model_file_confirmation_cancels_between_chunks(tmp_path, monkeypatch):
    snapshot = b"x" * (transport.CHUNK * 2 + 1)
    model_file = tmp_path / "model.aivmx"
    model_file.write_bytes(b"old")
    baseline = service._file_signature(model_file.stat())
    model_file.write_bytes(snapshot)
    run = service.Running(
        os.getpid(),
        1.0,
        "token",
        str(Path(sys.executable).resolve()),
        10101,
        "cpu",
        0,
    )
    entry = service.ModelOperation(
        "add",
        UID,
        "http://127.0.0.1:10101",
        run,
        baseline="1.0.0",
        expected="1.0.0",
        size=len(snapshot),
        digest=hashlib.sha256(snapshot).hexdigest(),
        baseline_stat=baseline,
    )
    monkeypatch.setattr(service, "_installed_file_path", lambda _entry, _cancel=None: model_file)
    cancel = Event()
    original_open = Path.open
    reads = 0

    class CancellingStream:
        def __init__(self, inner: Any) -> None:
            self.inner = inner

        def __enter__(self) -> "CancellingStream":
            return self

        def __exit__(self, *_args: object) -> bool:
            self.inner.close()
            return False

        def read(self, size: int = -1) -> bytes:
            nonlocal reads
            reads += 1
            chunk = self.inner.read(size)
            cancel.set()
            return chunk

    def cancelling_open(self: Path, mode: str = "r", *args: Any, **kwargs: Any) -> Any:
        stream = original_open(self, mode, *args, **kwargs)
        if self == model_file and mode == "rb":
            return CancellingStream(stream)
        return stream

    monkeypatch.setattr(Path, "open", cancelling_open)
    with pytest.raises(AudioError) as captured:
        service._same_version_confirmed(entry, cancel)
    assert captured.value.kind == "closed"
    assert reads == 1


def test_invalid_known_accent_is_error_not_engine_fallback(tmp_path):
    dictionary = DictionaryService(tmp_path / "dict")
    dictionary.import_archive(
        archive(tmp_path / "bad.zip", index("r1"), [pitch(90)]), source_id="reference"
    )
    config = Config.from_mapping({"dictionaries": {"data_dir": str(tmp_path / "dict")}})
    with pytest.raises(AudioError) as captured:
        speech.analyze(config, "もんく{文句}")
    assert captured.value.kind == "accent"
    engine = speech.analyze(config, "もんく{文句}", engine_accent=True)
    assert engine.reading == "モンク"
    assert engine.notation is None
    assert engine.limitation
    explicit = speech.analyze(config, "もんく{文句}", accent=2)
    assert explicit.notation == "モン'ク"
    assert engine.notation != explicit.notation


def test_personal_accent_overrides_external_and_survives_visual_disable(tmp_path):
    dictionary = DictionaryService(tmp_path / "dict")
    dictionary.import_archive(
        archive(tmp_path / "external.zip", index("r1"), [pitch(0, term="空く", reading="あく")]),
        source_id="external",
    )
    config = Config.from_mapping(
        {
            "dictionaries": {"data_dir": str(tmp_path / "dict")},
            "pitch_accent": {"enabled": False},
        }
    )
    assert speech.analyze(config, "あく{空く}").notation == "アク'"
    dictionary.save_user_entry("空く", "あく", (1,))
    assert speech.analyze(config, "あく{空く}").notation == "ア'ク"
    explicit = speech.analyze(config, "あく{空く}", accent=2)
    assert explicit.reading == "アク"
    assert explicit.accent == 2


def test_known_reading_without_accent_uses_engine_accent_honestly(tmp_path):
    dictionary = DictionaryService(tmp_path / "dict")
    dictionary.import_archive(jmdict_file(tmp_path / "lex.gz"), source_id="jmdict")
    config = Config.from_mapping({"dictionaries": {"data_dir": str(tmp_path / "dict")}})
    result = speech.analyze(config, "ひょうき{表記}")
    assert result.reading == "ヒョウキ"
    assert result.notation is None
    assert result.limitation
    missing = speech.analyze(config, "{未知語}")
    assert missing.reading is None
    assert missing.limitation


def test_personal_entry_change_invalidates_cached_pronunciation(generation, tmp_path, monkeypatch):
    config, _requests, processor = generation
    monkeypatch.setattr(
        speech,
        "prepare",
        lambda config, pronunciation, profile, *, cancel=None: speech.Prepared(
            config.audio.endpoint or "http://127.0.0.1:10101",
            "1.3.1",
            {"model": "model", "version": "1", "speaker": "speaker", "style": {"id": 13}},
            pronunciation,
            {"notation": pronunciation.notation},
            profile,
            10,
        ),
    )
    monkeypatch.setattr(speech, "synthesize", lambda plan, *, cancel=None: tone())
    dictionary = DictionaryService(tmp_path / "dict")
    entry = dictionary.save_user_entry("空く", "あく", (0,))
    request = Request("あく{空く}")
    with GenerationQueue(config, processor=processor) as queue:
        first = queue.submit(request).result(5)
    assert first.identity["automatic"] == ""
    dictionary.save_user_entry("空く", "あく", (1,), previous=entry)
    with GenerationQueue(config, processor=processor) as queue:
        second = queue.submit(request).result(5)
    assert second.origin == "generated"
    assert second.source != first.source
    assert second.identity["pronunciation"] != first.identity["pronunciation"]


def test_old_cache_schema_without_automatic_revalidates_once(generation, monkeypatch):
    config, requests, processor = generation
    request = Request("あめ{雨}")
    with GenerationQueue(config, processor=processor) as queue:
        original = queue.submit(request).result(5)
        calls = processor.calls
    with sqlite3.connect(cache.directory() / "index.sqlite") as db:
        db.execute("ALTER TABLE bindings DROP COLUMN automatic")
        db.commit()
        columns = {row[1] for row in db.execute("PRAGMA table_info(bindings)")}
        assert "automatic" not in columns
    requests.clear()
    original_analyze = speech.analyze
    analyzed = []

    def counting_analyze(*args, **kwargs):
        analyzed.append(args[1])
        return original_analyze(*args, **kwargs)

    monkeypatch.setattr(speech, "analyze", counting_analyze)
    with GenerationQueue(config, processor=processor) as queue:
        hit = queue.submit(request).result(5)
        assert hit.origin == "hit"
        assert hit.path == original.path
        assert hit.path.exists()
        assert hit.identity["automatic"] == "accent"
        assert analyzed == ["あめ{雨}"]
        assert processor.calls == calls
        with cache.transaction() as db:
            columns = {row[1] for row in db.execute("PRAGMA table_info(bindings)")}
            assert "automatic" in columns
            assert db.execute("SELECT automatic FROM bindings").fetchone()[0] == "accent"
    monkeypatch.setattr(speech, "analyze", lambda *a, **kw: pytest.fail("Лишний разбор"))
    with GenerationQueue(config, processor=processor) as queue:
        assert queue.submit(request).result(5).origin == "hit"
    assert not requests


def test_old_cache_invalid_accent_is_revalidated(generation, tmp_path, monkeypatch):
    config, requests, processor = generation
    dictionary = DictionaryService(tmp_path / "dict")
    dictionary.import_archive(
        archive(tmp_path / "bad.zip", index("r1"), [pitch(90)]), source_id="reference"
    )
    monkeypatch.setattr(
        speech,
        "prepare",
        lambda config, pronunciation, profile, *, cancel=None: speech.Prepared(
            config.audio.endpoint or "http://127.0.0.1:10101",
            "1.3.1",
            {"model": "model", "version": "1", "speaker": "speaker", "style": {"id": 13}},
            pronunciation,
            {"notation": pronunciation.notation},
            profile,
            10,
        ),
    )
    monkeypatch.setattr(speech, "synthesize", lambda plan, *, cancel=None: tone())
    request = Request("もんく{文句}")
    profile = config.audio.profile("word")
    old_rule = Request("もんく{文句}", engine_accent=True)
    with GenerationQueue(config, processor=processor) as queue:
        old = queue.submit(old_rule).result(5)
    key, _ = generation_module._keys(config, request, profile)
    stamp = generation_module.pronunciation_stamp(config, "word")
    identity = dict(old.identity)
    identity.update(request=key, automatic=None, stamp=stamp)
    with cache.transaction() as db:
        db.execute(
            """INSERT OR REPLACE INTO bindings(
            request,endpoint,configured,engine,model,version,speaker,style,stamp,
            pronunciation,source,query,automatic) VALUES
            (:request,:endpoint,:configured,:engine,:model,:version,:speaker,:style,
             :stamp,:pronunciation,:source,:query,:automatic)""",
            identity,
        )
    assert old.path.exists()
    requests.clear()
    with GenerationQueue(config, processor=processor) as queue:
        operation = queue.submit(request)
        with pytest.raises(AudioError) as captured:
            operation.result(5)
    assert captured.value.kind == "accent"
    assert not requests


def test_old_cache_automatic_accent_invalid_accent_is_revalidated(
    generation, tmp_path, monkeypatch
):
    config, requests, processor = generation
    dictionary = DictionaryService(tmp_path / "dict")
    dictionary.import_archive(
        archive(tmp_path / "bad.zip", index("r1"), [pitch(90)]), source_id="reference"
    )
    monkeypatch.setattr(
        speech,
        "prepare",
        lambda config, pronunciation, profile, *, cancel=None: speech.Prepared(
            config.audio.endpoint or "http://127.0.0.1:10101",
            "1.3.1",
            {"model": "model", "version": "1", "speaker": "speaker", "style": {"id": 13}},
            pronunciation,
            {"notation": pronunciation.notation},
            profile,
            10,
        ),
    )
    monkeypatch.setattr(speech, "synthesize", lambda plan, *, cancel=None: tone())
    request = Request("もんく{文句}")
    profile = config.audio.profile("word")
    old_rule = Request("もんく{文句}", engine_accent=True)
    with GenerationQueue(config, processor=processor) as queue:
        old = queue.submit(old_rule).result(5)
    key, _ = generation_module._keys(config, request, profile)
    stamp = generation_module.pronunciation_stamp(config, "word")
    identity = dict(old.identity)
    identity.update(request=key, automatic="accent", stamp=stamp)
    with sqlite3.connect(cache.directory() / "index.sqlite") as db:
        db.execute("ALTER TABLE bindings DROP COLUMN rules_version")
        columns = {row[1] for row in db.execute("PRAGMA table_info(bindings)")}
        assert "rules_version" not in columns
        db.execute(
            """INSERT OR REPLACE INTO bindings(
            request,endpoint,configured,engine,model,version,speaker,style,stamp,
            pronunciation,source,query,automatic) VALUES
            (:request,:endpoint,:configured,:engine,:model,:version,:speaker,:style,
             :stamp,:pronunciation,:source,:query,:automatic)""",
            identity,
        )
        db.commit()
    assert old.path.exists()
    requests.clear()
    with GenerationQueue(config, processor=processor) as queue:
        operation = queue.submit(request)
        with pytest.raises(AudioError) as captured:
            operation.result(5)
    assert captured.value.kind == "accent"
    assert not requests


def test_old_cache_automatic_accent_revalidates_once(generation, monkeypatch):
    config, requests, processor = generation
    request = Request("あめ{雨}")
    with GenerationQueue(config, processor=processor) as queue:
        original = queue.submit(request).result(5)
        calls = processor.calls
    with sqlite3.connect(cache.directory() / "index.sqlite") as db:
        assert db.execute("SELECT automatic FROM bindings").fetchone()[0] == "accent"
        db.execute("ALTER TABLE bindings DROP COLUMN rules_version")
        db.commit()
    requests.clear()
    original_analyze = speech.analyze
    analyzed = []

    def counting_analyze(*args, **kwargs):
        analyzed.append(args[1])
        return original_analyze(*args, **kwargs)

    monkeypatch.setattr(speech, "analyze", counting_analyze)
    with GenerationQueue(config, processor=processor) as queue:
        hit = queue.submit(request).result(5)
        assert hit.origin == "hit"
        assert hit.path == original.path
        assert hit.path.exists()
        assert hit.identity["automatic"] == "accent"
        assert analyzed == ["あめ{雨}"]
        assert processor.calls == calls
        with cache.transaction() as db:
            columns = {row[1] for row in db.execute("PRAGMA table_info(bindings)")}
            assert "rules_version" in columns
            assert (
                db.execute("SELECT rules_version FROM bindings").fetchone()[0]
                == generation_module._PRONUNCIATION_RULES_VERSION
            )
    monkeypatch.setattr(speech, "analyze", lambda *a, **kw: pytest.fail("Лишний разбор"))
    with GenerationQueue(config, processor=processor) as queue:
        assert queue.submit(request).result(5).origin == "hit"
    assert not requests


def test_daemon_executor_rejects_submit_after_shutdown():
    executor = DaemonExecutor()
    executor.shutdown()
    with pytest.raises(
        RuntimeError, match=r"^Нельзя добавлять задачи после остановки исполнителя$"
    ):
        executor.submit(lambda: None)


def test_ffmpeg_timeout_belongs_to_dsp_contract(monkeypatch):
    captured = []

    def run(command, **kwargs):
        captured.append(kwargs.get("timeout"))
        return SimpleNamespace(stdout=b"", stderr=b"", returncode=0)

    monkeypatch.setattr("anki_toolkit.audio.dsp.shutil.which", lambda _: sys.executable)
    monkeypatch.setattr("anki_toolkit.audio.dsp.subprocess.run", run)
    from anki_toolkit.audio import dsp

    Processor._run("ffmpeg", [])
    assert captured == [dsp.FFMPEG_TIMEOUT]
    assert dsp.FFMPEG_TIMEOUT == 90
