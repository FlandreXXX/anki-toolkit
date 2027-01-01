"""Переносимость, полнота и привязка визуального отчёта."""

import argparse
import io
import json
import stat
import tracemalloc
from hashlib import sha256
from pathlib import Path
from typing import Any
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

import pytest

pytest.importorskip("PIL")
from PIL import Image

from tests.e2e import visual, visual_report

OLD = "a" * 40
NEW = "b" * 40
HASH = sha256(b"").hexdigest()


@pytest.fixture
def workspace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(visual_report, "LOCAL", tmp_path)
    monkeypatch.setattr(visual_report, "revision", lambda ref: dict(head=ref, version="1.0"))
    return tmp_path


def capture(
    root: Path,
    head: str,
    scenario: str = "appearance",
    *,
    pixel: int = 0,
    width: int = 10,
    language: str = "ru_RU",
    theme: str = "dark",
    viewport: int = 800,
    **changes,
) -> str:
    folder = root / str(len(list(root.iterdir())))
    folder.mkdir()
    path = folder / "кадр.png"
    image = Image.new("RGB", (width, 8))
    image.putpixel((pixel, 2), (255, 135, 0))
    image.save(path)
    locale = {"ru_RU": "ru", "en_US": "en", "zh_CN": "zh-Hans"}[language]
    frame = dict(
        scenario=scenario,
        file=path.name,
        dpr=1,
        dpi=96,
        viewport=[viewport, 600],
        locale=locale,
        font="Inter",
        effective_theme=theme,
        passed=True,
        complete=True,
        sha256=sha256(path.read_bytes()).hexdigest(),
        request_sha256=HASH,
        requested={},
    )
    frame.update(changes)
    bundle = (
        {"visual_report.html": HASH}
        if scenario == "report-viewer"
        else dict.fromkeys(("index.html", "configuration.js", "configuration.css"), HASH)
    )
    inputs = {"report": HASH} if scenario == "report-viewer" else {}
    data = dict(
        mode="chromium",
        os="Linux",
        theme=theme,
        host_theme=theme,
        language=language,
        locale=locale,
        host_language=language,
        chromium="140",
        font_sha256="system",
        viewport=[viewport, 600],
        dpi=96,
        project_version="1.0",
        git_head=head,
        complete=True,
        source=dict(head=head, dirty=False, tracked_diff_sha256=HASH),
        bundle_sha256=bundle,
        input_sha256=inputs,
        input_origins=dict.fromkeys(inputs, "real"),
        scenarios=[frame],
        secret="не передавать",
    )
    record = folder / "capture.json"
    record.write_text(json.dumps(data), "utf-8")
    return str(record)


def report(root: Path, *args: str) -> Path:
    output = root / "Отчёт 例"
    visual.main(
        [
            "report",
            "--before-revision",
            OLD,
            "--after-revision",
            NEW,
            "--analysis",
            "Проверка </script><script>throw 1</script>",
            "--output",
            str(output),
            *args,
        ]
    )
    return output


def test_states(workspace: Path) -> None:
    p = workspace
    folder = report(
        p,
        "--before",
        capture(p, OLD),
        "--before",
        capture(p, OLD, "words"),
        "--after",
        capture(p, NEW, "words"),
        "--after",
        capture(p, NEW, pixel=2),
        "--before",
        capture(p, OLD, "analysis"),
        "--removed",
        "analysis",
        "--after",
        capture(p, NEW, "dictionaries"),
        "--added",
        "dictionaries",
        "--after",
        capture(p, NEW, viewport=640),
        "--after",
        capture(p, NEW, theme="light"),
    )
    result = visual_report.verify(folder)
    assert not result["complete"]
    assert result["profile"] == "compact"
    assert [r["status"] for r in result["rows"]] == [
        "changed",
        "unchanged",
        "removed",
        "added",
        "missing",
    ]
    assert result["rows"][0]["metrics"]["changed_pixels"] == 2
    assert result["runs"][-1]["frames"][0]["included"] is False
    html = (folder / "index.html").read_text("utf8")
    assert "<script>throw" not in html
    assert "не передавать" not in html
    assert str(p) not in html


@pytest.mark.parametrize("damage", ["", "format", "missing"])
def test_jpeg_keeps_original_hashes_and_pixel_metrics(workspace: Path, damage: str) -> None:
    before = capture(workspace, OLD)
    after = capture(workspace, NEW, pixel=2)
    folder = report(workspace, "--image-format", "jpeg", "--before", before, "--after", after)
    manifest = visual_report.verify(folder)
    row = manifest["rows"][0]
    assert manifest["complete"] is True
    assert row["metrics"]["changed_pixels"] == 2
    assert row["metrics"]["bounds"] == [0, 2, 3, 3]
    assert set(manifest["sha256"]) == {
        row["before"]["path"],
        row["after"]["path"],
        row["diff"],
        row["pair"],
    }
    for name, digest in manifest["sha256"].items():
        assert name.endswith(".jpg")
        image_path = folder / name
        assert sha256(image_path.read_bytes()).hexdigest() == digest
        with Image.open(image_path) as image:
            assert image.format == "JPEG"
            assert image.size == ((20, 8) if name == row["pair"] else (10, 8))
            image.load()
    frame = row["before"]
    original = Path(before).with_name("кадр.png").read_bytes()
    assert frame["sha256"] == sha256(original).hexdigest()
    assert frame["export_sha256"] == manifest["sha256"][frame["path"]]
    assert frame["sha256"] != frame["export_sha256"]
    assert "метрики из PNG, показ в JPEG" in (folder / "index.html").read_text("utf-8")
    if damage == "missing":
        (folder / row["diff"]).unlink()
        with pytest.raises(ValueError, match="Нарушена целостность"):
            visual_report.verify(folder)
    elif damage == "format":
        path = folder / row["pair"]
        Image.new("RGB", (20, 8)).save(path, "PNG")
        manifest["sha256"][row["pair"]] = sha256(path.read_bytes()).hexdigest()
        (folder / "manifest.json").write_text(visual_report.encoded(manifest), "utf-8")
        (folder / "index.html").write_bytes(visual_report.page(manifest).encode())
        with pytest.raises(OSError):
            visual_report.verify(folder)


def test_targeted_variants_keep_all_runs(workspace: Path) -> None:
    folder = report(
        workspace,
        "--variant",
        "appearance@800x600/96",
        "--before",
        capture(workspace, OLD),
        "--after",
        capture(workspace, NEW),
        "--after",
        capture(workspace, NEW, viewport=640),
    )
    manifest = visual_report.verify(folder)
    assert manifest["complete"]
    assert len(manifest["rows"]) == 1
    assert len(manifest["runs"]) == 3
    assert manifest["runs"][-1]["frames"][0]["included"] is False


@pytest.mark.parametrize(
    ("profile", "languages"),
    [("full", ["ru_RU", "en_US", "zh_CN"]), ("custom", ["en_US", "zh_CN"])],
)
def test_matrix(workspace: Path, profile: str, languages: list[str]) -> None:
    args = ["--profile", profile]
    if profile == "custom":
        args.extend(["--languages", *languages, "--themes", "light", "dark"])
    for language in languages:
        for theme in ("light", "dark"):
            for side, head in (("--before", OLD), ("--after", NEW)):
                args.extend([side, capture(workspace, head, theme=theme, language=language)])
    manifest = visual_report.verify(report(workspace, *args))
    assert manifest["complete"]
    assert len(manifest["rows"]) == 2 * len(languages)


@pytest.mark.parametrize(
    "options",
    [
        ["--profile", "custom"],
        ["--languages", "en_US"],
        ["--profile", "custom", "--themes", "dark"],
        ["--profile", "custom", "--themes", "unknown", "--languages", "ru_RU"],
    ],
)
def test_invalid_profile(options: list[str]) -> None:
    with pytest.raises(SystemExit):
        visual.main(["report-plan", *options])


@pytest.mark.parametrize(
    ("damage", "status"),
    [
        ("missing", "missing"),
        ("corrupt", "missing"),
        ("substitute", "missing"),
        ("duplicate", "error"),
        ("revision", "missing"),
        ("size", "incompatible"),
        ("conditions", "incompatible"),
        ("traversal", "missing"),
        ("partial", "missing"),
    ],
)
def test_untrusted(workspace: Path, damage: str, status: str) -> None:
    original = capture(workspace, OLD)
    changes = {
        "traversal": {"file": "../кадр.png"},
        "partial": {"passed": False},
        "conditions": {"dpr": 1.25},
    }.get(damage, {})
    candidate = capture(
        workspace,
        OLD if damage == "revision" else NEW,
        width=9 if damage == "size" else 10,
        **changes,
    )
    image = Path(candidate).with_name("кадр.png")
    if damage == "missing":
        image.unlink()
    if damage == "corrupt":
        image.write_bytes(b"bad")
    if damage == "substitute":
        image.write_bytes(Path(capture(workspace, NEW, pixel=2)).with_name("кадр.png").read_bytes())
    if damage == "duplicate":
        with pytest.raises(SystemExit):
            report(workspace, "--after", candidate, "--after", candidate)
        return
    manifest = visual_report.verify(report(workspace, "--before", original, "--after", candidate))
    row = manifest["rows"][0]
    assert not manifest["complete"]
    assert row["status"] == status
    assert row["reason"]
    assert "diff" not in row


@pytest.mark.parametrize("damage", ["index.html", "manifest.json", "zip", "png"])
def test_damage(workspace: Path, damage: str) -> None:
    folder = report(
        workspace, "--before", capture(workspace, OLD), "--after", capture(workspace, NEW)
    )
    if damage == "zip":
        with ZipFile(visual_report.archive(folder), "a") as z:
            z.writestr("extra", "")
    elif damage == "png":
        next(folder.rglob("*.png")).unlink()
    else:
        (folder / damage).write_bytes(b"{}")
    with pytest.raises(SystemExit):
        visual.main(["report-check", str(folder)])


def test_zip_rejects_symlink_entry(workspace: Path) -> None:
    folder = report(
        workspace, "--before", capture(workspace, OLD), "--after", capture(workspace, NEW, pixel=3)
    )
    path = visual_report.archive(folder)
    with ZipFile(path) as archive:
        entries = {name: archive.read(name) for name in archive.namelist()}
    target = next(name for name in entries if name.endswith(".png"))
    with ZipFile(path, "w") as archive:
        for name, data in entries.items():
            info = ZipInfo(name)
            mode = stat.S_IFLNK | 0o777 if name == target else stat.S_IFREG | 0o644
            info.external_attr = mode << 16
            archive.writestr(info, data)
    with pytest.raises(ValueError, match="Архив не совпадает с папкой"):
        visual_report.verify(folder)


def test_zip_rejects_oversized_entry_without_full_decompression(workspace: Path) -> None:
    folder = report(
        workspace, "--before", capture(workspace, OLD), "--after", capture(workspace, NEW, pixel=3)
    )
    path = visual_report.archive(folder)
    with ZipFile(path) as archive:
        entries = {name: archive.read(name) for name in archive.namelist()}
    target = next(name for name in entries if name.endswith(".png"))
    with ZipFile(path, "w", compression=ZIP_DEFLATED) as archive:
        for name, data in entries.items():
            info = ZipInfo(name)
            info.external_attr = (stat.S_IFREG | 0o644) << 16
            if name == target:
                info.compress_type = ZIP_DEFLATED
                with archive.open(info, "w") as stream:
                    block = b"\0" * (1024 * 1024)
                    for _ in range(16):
                        stream.write(block)
            else:
                archive.writestr(info, data)
    tracemalloc.start()
    try:
        with pytest.raises(ValueError, match="Архив не совпадает с папкой"):
            visual_report.verify(folder)
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert peak < 8 * 1024 * 1024


def test_viewer_input_is_example_manifest(workspace: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    playwright = pytest.importorskip("playwright.sync_api")
    folder = report(
        workspace, "--before", capture(workspace, OLD), "--after", capture(workspace, NEW, pixel=3)
    )
    manifest = visual_report.verify(folder)
    image = io.BytesIO()
    Image.new("RGB", (8, 6)).save(image, "PNG")

    class Control:
        def evaluate(self, script: str) -> Any:
            return None

        def get_by_text(self, text: str, **kwargs: bool) -> Any:
            return self

        def click(self) -> None:
            return None

        def get_attribute(self, name: str) -> str:
            return "ru"

        def nth(self, index: int) -> Any:
            return self

    class Page:
        def goto(self, url: str) -> None:
            return None

        def locator(self, selector: str) -> Control:
            return Control()

        def evaluate(self, script: str) -> Any:
            if script == "devicePixelRatio":
                return 1
            if script.startswith("getComputedStyle"):
                return "Inter"
            return None

        def screenshot(self) -> bytes:
            return image.getvalue()

    class Browser:
        version = "test"

        def __enter__(self) -> Any:
            return self

        def __exit__(self, *args: object) -> bool:
            return False

        def new_page(self, **kwargs: object) -> Page:
            return Page()

    class Chromium:
        def launch(self) -> Browser:
            return Browser()

    class Playwright:
        chromium = Chromium()

        def __enter__(self) -> Any:
            return self

        def __exit__(self, *args: object) -> bool:
            return False

    monkeypatch.setattr(playwright, "sync_playwright", Playwright)
    args = argparse.Namespace(
        folder=folder, output=workspace / "viewer", viewport=[780, 760], view="Рядом"
    )
    visual_report.viewer(args)
    record = json.loads((workspace / "viewer" / "capture.json").read_text("utf8"))
    assert record["input_sha256"] == {"report": visual_report.fingerprint(manifest)}
    assert record["bundle_sha256"] == {
        "visual_report.html": visual_report._sha(Path(visual_report.__file__).with_suffix(".html"))
    }
    assert (
        record["input_sha256"]["report"] != sha256((folder / "index.html").read_bytes()).hexdigest()
    )


def test_gap_without_captures(workspace: Path) -> None:
    result = visual_report.verify(report(workspace, "--gap", "Нет стенда"))
    assert not result["complete"]
    assert result["gaps"] == ["Нет стенда"]
    assert not result["rows"]


def test_inherited_theme_and_missing_profile_variants(workspace: Path) -> None:
    args = []
    for head, flag in ((OLD, "--before"), (NEW, "--after")):
        path = Path(capture(workspace, head))
        data = json.loads(path.read_bytes())
        data["theme"] = "inherit"
        path.write_text(json.dumps(data), "utf8")
        args.extend([flag, str(path)])
    result = visual_report.verify(report(workspace, *args, "--profile", "full"))
    assert not result["complete"]
    assert sum(row["status"] == "missing" for row in result["rows"]) == 5
    verified = next(row for row in result["rows"] if row["status"] == "unchanged")
    assert verified["theme"] == "dark"
    assert verified["inherit"]


def test_removed_from_registry(workspace: Path) -> None:
    result = visual_report.verify(
        report(
            workspace, "--before", capture(workspace, OLD, "old-dialog"), "--removed", "old-dialog"
        )
    )
    assert result["complete"]
    assert result["rows"][0]["status"] == "removed"


def test_rejects_reuse_and_overwrite(workspace: Path) -> None:
    path = capture(workspace, OLD)
    original = Path(path).read_bytes()
    with pytest.raises(SystemExit):
        report(workspace, "--before", path, "--after", path)
    with pytest.raises(SystemExit):
        visual.main(
            [
                "report",
                "--before-revision",
                OLD,
                "--before",
                path,
                "--output",
                str(Path(path).parent),
                "--analysis",
                "Проверка",
            ]
        )
    assert Path(path).read_bytes() == original
