"""Явная проверка уже запущенного тестового движка и выбранной модели."""

import io
import json
import os
import wave
from urllib.parse import urlencode
from urllib.request import ProxyHandler, Request, build_opener

import pytest

from anki_toolkit.audio.service import execute
from anki_toolkit.core.config import Config


@pytest.mark.skipif(
    "ANKI_TOOLKIT_LIVE_MODEL" not in os.environ, reason="Нужен тестовый AivisSpeech"
)
def test_live_japanese_wave():
    endpoint = os.environ["ANKI_TOOLKIT_LIVE_ENDPOINT"]
    config = Config.from_mapping({"audio": {"endpoint": endpoint}}).audio
    model = execute(config, "info", os.environ["ANKI_TOOLKIT_LIVE_MODEL"])
    speaker = model["speakers"][0]["styles"][0]["id"]
    opener = build_opener(ProxyHandler({}))
    query = urlencode({"text": "こんにちは", "speaker": speaker})
    with opener.open(
        Request(endpoint + "/audio_query?" + query, method="POST"), timeout=120
    ) as response:
        data = response.read()
        assert json.loads(data)["accent_phrases"]
    req = Request(
        f"{endpoint}/synthesis?speaker={speaker}", data, {"Content-Type": "application/json"}
    )
    with (
        opener.open(req, timeout=120) as response,
        wave.open(io.BytesIO(response.read()), "rb") as wav,
    ):
        frames = wav.getnframes()
        samples = wav.readframes(frames)
        assert frames > 0
        assert wav.getframerate() > 0
        assert len(samples) == frames * wav.getnchannels() * wav.getsampwidth()
        assert any(samples)
        print(model["name"], model["version"], speaker, wav.getparams(), len(samples))
