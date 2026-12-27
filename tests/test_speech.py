"""Контракт озвучивания без скачивания моделей и без Anki."""

import io
import json
import math
import shutil
import struct
import wave
from threading import Thread
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest

from anki_toolkit.audio import speech
from anki_toolkit.audio.dsp import Processor, pcm
from anki_toolkit.audio.transport import AudioError
from anki_toolkit.cli.main import main
from anki_toolkit.core.config import Config, default_config
from anki_toolkit.core.errors import ConfigError
from anki_toolkit.core.speech import Profile
from anki_toolkit.dictionaries import DictionaryService

from .audio_server import UID, Handler, Server, make_entry

tools = pytest.mark.skipif(
    not (shutil.which("ffmpeg") and shutil.which("ffprobe")), reason="Нужны FFmpeg и FFprobe"
)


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
    assert json.loads(capsys.readouterr().out)["error"]["kind"] == "file"
    assert not output.exists()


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
