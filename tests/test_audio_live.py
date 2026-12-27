"""Явная проверка уже запущенного тестового движка и выбранной модели."""

import os

import pytest

from anki_toolkit.audio.dsp import pcm
from anki_toolkit.audio.service import execute
from anki_toolkit.audio.speech import analyze, prepare, synthesize
from anki_toolkit.core.config import Config
from anki_toolkit.core.speech import Profile


@pytest.mark.skipif(
    "ANKI_TOOLKIT_LIVE_MODEL" not in os.environ, reason="Нужен тестовый AivisSpeech"
)
def test_live_japanese_wave():
    endpoint = os.environ["ANKI_TOOLKIT_LIVE_ENDPOINT"]
    config = Config.from_mapping({"audio": {"endpoint": endpoint}})
    model = execute(config.audio, "info", os.environ["ANKI_TOOLKIT_LIVE_MODEL"])
    style = next(
        style
        for speaker in model["speakers"]
        for style in speaker["styles"]
        if style["type"] == "talk"
    )
    profile = Profile(model=model["uuid"], style_id=style["id"])
    for value, accent, position in (
        ("あめ{雨}", 1, 1),
        ("あめ{飴}", 0, 2),
        ("あめ{雨}", 2, 2),
        ("きゃくせき{客席}", 2, 2),
        ("コーヒー{珈琲}", 3, 3),
    ):
        plan = prepare(config, analyze(config, value, accent=accent), profile)
        assert plan.query["accent_phrases"][0]["accent"] == position
        rate, channels, samples = pcm(synthesize(plan))
        assert (rate, channels) == (44100, 1)
        assert samples
        print(
            model["name"], model["version"], style["id"], plan.pronunciation.notation, len(samples)
        )
