"""Проверки вспомогательной логики live-приёмки сети в официальном Anki."""

import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from anki_toolkit.dictionaries import DictionaryError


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
        ("192.0.2.1:443", True),
        ("[2001:db8::1]:443", True),
        ("api.github.com:443", False),
        ("127.0.0.1", False),
        ("127.0.0.1:ноль", False),
    ],
)
def test_live_proxy_target_must_be_numeric(target: str, expected: bool) -> None:
    assert live._is_numeric_target(target) is expected


@pytest.mark.parametrize(
    "value", ["http://user:secret@127.0.0.1:8080", "socks5://proxy", "http://secret:bad@host:bad"]
)
def test_live_proxy_rejects_unsupported_upstream(value: str) -> None:
    with pytest.raises((ValueError, DictionaryError)) as failure:
        live._upstream_proxy(value)
    assert "secret" not in str(failure.value)
    assert live._upstream_proxy("http://[2001:db8::1]:8080") == "http://[2001:db8::1]:8080"


def test_live_direct_and_proxy_environment_are_isolated(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("HTTPS_PROXY", "http://user:secret@127.0.0.1:8080")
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
    monkeypatch.setenv("HTTPS_PROXY", "http://user:secret@127.0.0.1:8080")
    with pytest.raises(ValueError, match="без аутентификации"):
        live._upstream_proxy(None)
    assert live._upstream_proxy("http://explicit:8080") == "http://explicit:8080"


def test_live_routes_detect_partial_bypass() -> None:
    actions = [
        "install:kanjium",
        "install:jmdict",
        "check:kanjium",
        "check:jmdict",
        "update:kanjium",
        "update:jmdict",
        "repeat",
    ]
    rows = [
        dict(
            validated=["192.0.2.1"],
            action=action,
            peer="127.0.0.1",
            peer_port=8080,
            local_port=i,
            port=443,
        )
        for i, action in enumerate(actions, 10000)
    ]
    observer = SimpleNamespace(
        port=8080, tunnels={row["local_port"]: "192.0.2.1:443" for row in rows}
    )
    live._verify_routes(rows, observer)
    with pytest.raises(AssertionError, match="Нет соединений"):
        live._verify_routes(rows[:-1], observer)
    rows.append({**rows[1], "peer": "192.0.2.1"})
    with pytest.raises(AssertionError, match="мимо"):
        live._verify_routes(rows, observer)


def test_live_help_and_errors_are_localized(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as result:
        live.main(["--help"])
    assert result.value.code == 0
    help_text = capsys.readouterr().out
    assert "использование:" in help_text
    assert "ключи:" in help_text
    for args in ([], [".", "--mode", "bad"], [".", "--timeout", "bad"]):
        with pytest.raises(SystemExit) as result:
            live.main(args)
        assert result.value.code == 2
        assert "Ошибка аргументов" in capsys.readouterr().err


def test_live_attempt_preserves_existing_work(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    previous = tmp_path / "work-direct"
    previous.mkdir()
    marker = previous / "old.txt"
    marker.write_text("данные", encoding="utf8")
    attempts = []

    def interrupt(base, name):
        attempts.append(base)
        raise RuntimeError("прервано")

    monkeypatch.setattr(live, "_create_profile", interrupt)
    for _ in range(2):
        with pytest.raises(RuntimeError, match="прервано"):
            live._run_mode(
                executable=tmp_path,
                candidate=tmp_path,
                candidate_sha="",
                version="",
                expected_version=0,
                mode="direct",
                output=tmp_path,
                workroot=tmp_path,
                timeout=1,
                keep_workdir=False,
                upstream=None,
            )
    assert marker.read_text(encoding="utf8") == "данные"
    assert len(set(attempts)) == 2
    assert all(path.exists() for path in attempts)
    report = json.loads((tmp_path / "live-direct.json").read_text("utf8"))
    assert report["ok"] is False
    assert report["stage"] == "profile"
    assert "прервано" in report["error"]
    assert report["profile"]["base"] in attempt_paths(tmp_path)


def attempt_paths(root: Path) -> set[str]:
    return {str(path / "base") for path in root.iterdir() if path.is_dir()}


def test_live_hostname_requires_domain_name() -> None:
    assert live._hostname("dictionary.example.")
    assert live._hostname("source.example")
    assert not live._hostname("127.0.0.1")
    assert not live._hostname("::1")
    assert not live._hostname("localhost")


def test_live_upstream_uses_shared_proxy_policy(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from anki_toolkit.dictionaries import proxy as proxy_policy

    for name in live.PROXY_VARIABLES:
        monkeypatch.delenv(name, raising=False)
    settings = proxy_policy._windows_policy("https=manual:8443", "", detect=True)
    monkeypatch.setattr(proxy_policy, "_settings", lambda *_: settings)
    assert live._upstream_proxy(None) == "http://manual:8443"
