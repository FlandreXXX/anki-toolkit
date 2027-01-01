"""Границы доступа к статистике и единый источник трёх бейджей."""

import re
from urllib.parse import quote

import yaml

from tests.sonar.properties import ROOT


def test_badge_permissions() -> None:
    text = (ROOT / ".github/workflows/ankiweb-downloads-badge.yml").read_text("utf-8")
    workflow = yaml.safe_load(text)
    assert workflow.get("on", workflow.get(True)) == {
        "schedule": [{"cron": "17 */6 * * *"}],
        "workflow_dispatch": None,
    }
    assert workflow["concurrency"]["group"] == "ankiweb-downloads-badge"
    jobs = workflow["jobs"]
    assert set(jobs) == {"read", "publish"}
    reader, publisher = jobs["read"], jobs["publish"]
    assert "github.ref == 'refs/heads/main'" in reader["if"]
    assert reader["permissions"] == {"contents": "read"}
    assert reader["outputs"] == {
        "downloads": "${{ steps.counter.outputs.downloads }}",
        "attempt": "${{ github.run_attempt }}",
    }
    assert publisher["needs"] == "read"
    assert publisher["if"] == "needs.read.outputs.attempt == github.run_attempt"
    assert publisher["permissions"] == {"contents": "write"}
    assert "secrets" not in str(publisher)
    assert publisher["steps"][-1]["env"]["DOWNLOADS"] == "${{ needs.read.outputs.downloads }}"


def test_download_links() -> None:
    source = (
        "https://raw.githubusercontent.com/FlandreXXX/anki-toolkit/badges/ankiweb-downloads.json"
    )
    for path, label in (
        ("README.md", "AnkiWeb downloads"),
        ("docs/i18n/README.ru.md", "Скачивания AnkiWeb"),
        ("docs/i18n/README.zh-CN.md", "AnkiWeb 下载量"),
    ):
        text = (ROOT / path).read_text("utf-8")
        image = f"https://img.shields.io/endpoint?url={quote(source, safe='')}&label={quote(label)}"
        assert re.findall(r"^.*img\.shields\.io/endpoint.*$", text, re.MULTILINE) == [
            f"[![{label}]({image})](https://ankiweb.net/shared/info/2104278619)"
        ]
