"""Контракт окна настроек озвучки."""

from contextlib import contextmanager
from threading import Event
from types import SimpleNamespace

import pytest

from anki_toolkit.anki import audio_ui
from anki_toolkit.audio import generation as generation_module
from anki_toolkit.audio.dsp import Track
from anki_toolkit.core.config import Config


def _config() -> Config:
    return Config.from_mapping(
        {
            "audio": {
                "profiles": {"a": {"style_id": 13}},
                "word_profile": "a",
            }
        }
    )


def _install_fake_preview(monkeypatch, tmp_path):
    submitted = []

    class FakeQueue:
        def __init__(self, config, *, engines=None, cancel=None, **kwargs):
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
            submitted.append(request)
            recording = SimpleNamespace(source="source", path=tmp_path / "output.wav")
            return SimpleNamespace(result=lambda: recording)

    @contextmanager
    def transaction(*args, **kwargs):
        yield None

    monkeypatch.setattr(audio_ui, "load_psutil", lambda packages: None)
    monkeypatch.setattr(generation_module, "GenerationQueue", FakeQueue)
    monkeypatch.setattr(audio_ui.cache, "transaction", transaction)
    monkeypatch.setattr(audio_ui.cache, "lookup", lambda *args: (tmp_path / "source.wav", {}))
    return submitted


def _args(**changes):
    return {
        "operation": "preview",
        "text": "雨",
        "mode": "word",
        "profile": {"style_id": 13},
    } | changes


def test_preview_passes_force_to_request(monkeypatch, tmp_path):
    submitted = _install_fake_preview(monkeypatch, tmp_path)
    config = _config()
    result = audio_ui.run(config, tmp_path, _args(force=True), Event())
    assert submitted[-1].force is True
    assert result["source"]["media"]
    audio_ui.run(config, tmp_path, _args(force=False), Event())
    assert submitted[-1].force is False
    audio_ui.run(config, tmp_path, _args(), Event())
    assert submitted[-1].force is False


@pytest.mark.parametrize("force", [1, 0, "true", None])
def test_preview_rejects_non_boolean_force(monkeypatch, tmp_path, force):
    submitted = _install_fake_preview(monkeypatch, tmp_path)
    config = _config()
    args = _args(force=force)
    cancel = Event()
    with pytest.raises(ValueError):
        audio_ui.run(config, tmp_path, args, cancel)
    assert not submitted
