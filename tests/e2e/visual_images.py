"""Обработка PNG, захваченных браузером или оконной системой."""

from io import BytesIO
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw


def open_frame(path: Path, *, data: bytes | None = None) -> Image.Image:
    snapshot = path.read_bytes() if data is None else data
    with Image.open(BytesIO(snapshot), formats=["PNG"]) as source:
        source.verify()
    with Image.open(BytesIO(snapshot), formats=["PNG"]) as source:
        frame = source.convert("RGB")
    if all(channel.getextrema()[0] == channel.getextrema()[1] for channel in frame.split()):
        raise ValueError(f"В кадре нет изображения: {path}")
    return frame


def contact_sheet(
    paths: list[Path], destination: Path, *, snapshots: dict[Path, bytes] | None = None
) -> None:
    if not paths:
        raise ValueError("Для контактного листа нужен хотя бы один кадр.")
    columns, width, height = min(3, len(paths)), 400, 320
    rows = (len(paths) + columns - 1) // columns
    sheet = Image.new("RGB", (columns * width, rows * height), "#222228")
    captions = ImageDraw.Draw(sheet)
    for index, path in enumerate(paths):
        frame = open_frame(path, data=snapshots[path] if snapshots is not None else None)
        frame.thumbnail((width - 16, height - 34))
        x, y = index % columns * width, index // columns * height
        sheet.paste(frame, (x + (width - frame.width) // 2, y + 8))
        captions.text((x + 8, y + height - 20), path.stem, fill="white")
    sheet.save(destination)


def compare(
    before_path: Path,
    after_path: Path,
    output: Path,
    *,
    save_copies: bool = True,
    snapshots: tuple[bytes, bytes] | None = None,
) -> dict[str, object]:
    inputs = (before_path, after_path)
    for name in ("before.png", "after.png", "side-by-side.png", "diff.png", "comparison.json"):
        destination = output / name
        if any(
            destination.resolve() == original.resolve()
            or (destination.exists() and destination.samefile(original))
            for original in inputs
        ):
            raise ValueError(f"Выходной файл пересекается с входным кадром: {destination}")
    before, after = (
        open_frame(path, data=data)
        for path, data in zip(
            inputs, snapshots if snapshots is not None else (None, None), strict=True
        )
    )
    if before.size != after.size:
        raise ValueError("Для попиксельного сравнения нужны кадры одного размера.")
    difference = ImageChops.difference(before, after)
    red, green, blue = difference.split()
    maximum = ImageChops.lighter(ImageChops.lighter(red, green), blue)
    histogram = maximum.histogram()
    total = before.width * before.height
    changed = total - histogram[0]
    output.mkdir(parents=True, exist_ok=True)
    if save_copies:
        before.save(output / "before.png")
        after.save(output / "after.png")
    difference.save(output / "diff.png")
    side = Image.new("RGB", (before.width * 2, before.height))
    side.paste(before, (0, 0))
    side.paste(after, (before.width, 0))
    side.save(output / "side-by-side.png")
    return {
        "size": before.size,
        "changed_pixels": changed,
        "changed_ratio": changed / total,
        "mean_max_channel_difference": sum(i * n for i, n in enumerate(histogram)) / total,
        "bounds": maximum.getbbox(),
    }
