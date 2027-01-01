"""Границы доступа к статистике и единый источник трёх бейджей."""

import json
from urllib.parse import quote

import yaml

from tests.sonar.properties import ROOT


def condition(value: str) -> str:
    value = value.strip()
    if value.startswith("${{") and value.endswith("}}"):
        value = value[3:-2].strip()
    return value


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
    assert condition(publisher["if"]) == (
        "always() && github.repository == 'FlandreXXX/anki-toolkit' && "
        "github.ref == 'refs/heads/main' && needs.read.result != 'failure' && "
        "needs.read.result != 'cancelled'"
    )
    assert publisher["permissions"] == {"contents": "write"}
    assert "secrets" not in str(publisher)
    guard = publisher["steps"][0]
    assert guard["env"]["READ_ATTEMPT"] == "${{ needs.read.outputs.attempt }}"
    assert "GITHUB_RUN_ATTEMPT" in guard["run"]
    assert "Повторите весь запуск" in guard["run"]
    assert publisher["steps"][-1]["env"]["DOWNLOADS"] == "${{ needs.read.outputs.downloads }}"


def test_download_links() -> None:
    source = (
        "https://raw.githubusercontent.com/FlandreXXX/anki-toolkit/badges/ankiweb-downloads.json"
    )
    addon_id = json.loads((ROOT / "docs/ankiweb.json").read_text("utf-8"))["addon-id"]
    for path, label in (
        ("README.md", "AnkiWeb downloads"),
        ("docs/i18n/README.ru.md", "Скачивания AnkiWeb"),
        ("docs/i18n/README.zh-CN.md", "AnkiWeb 下载量"),
    ):
        text = (ROOT / path).read_text("utf-8")
        image = f"https://img.shields.io/endpoint?url={quote(source, safe='')}&label={quote(label)}"
        assert [line for line in text.splitlines() if "ankiweb-downloads.json" in line] == [
            f"[![{label}]({image})](https://ankiweb.net/shared/info/{addon_id})"
        ]
