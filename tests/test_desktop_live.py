"""Проверки вспомогательной логики live-приёмки сети в официальном Anki."""

import importlib.util
from pathlib import Path
from types import SimpleNamespace

import pytest


def load_live():
    path = Path(__file__).parent / "e2e/desktop/live.py"
    spec = importlib.util.spec_from_file_location("desktop_live", path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


live = load_live()


@pytest.mark.parametrize(
    ("target", "expected"),
    [
        ("140.82.121.6:443", True),
        ("[2001:db8::1]:443", True),
        ("api.github.com:443", False),
        ("127.0.0.1", False),
        ("127.0.0.1:ноль", False),
    ],
)
def test_live_proxy_target_must_be_numeric(target: str, expected: bool) -> None:
    assert live._is_numeric_target(target) is expected


def test_live_proxy_evidence_hides_credentials() -> None:
    assert live._sanitized_proxy("http://user:secret@127.0.0.1:10809") == ("http://127.0.0.1:10809")
    assert live._sanitized_proxy("") is None


def test_live_direct_and_proxy_environment_are_isolated(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("HTTPS_PROXY", "http://user:secret@127.0.0.1:10809")
    monkeypatch.setenv("NO_PROXY", "example.invalid")
    direct = live._environment("direct", None)
    assert "HTTPS_PROXY" not in direct
    assert "NO_PROXY" in direct
    assert direct["NO_PROXY"] == "*"
    assert direct["no_proxy"] == "*"
    observer = SimpleNamespace(port=12345)
    proxied = live._environment("proxy", observer)
    assert proxied["HTTPS_PROXY"] == proxied["https_proxy"] == "http://127.0.0.1:12345"
    assert proxied["NO_PROXY"] == proxied["no_proxy"] == "127.0.0.1,localhost"
    assert "secret" not in str(proxied)


def test_live_upstream_prefers_http_environment_without_leaking(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("HTTPS_PROXY", "http://user:secret@127.0.0.1:10809")
    assert live._upstream_proxy(None) == "http://127.0.0.1:10809"
    assert live._upstream_proxy("http://explicit:8080") == "http://explicit:8080"
