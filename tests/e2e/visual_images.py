"""Обработка PNG, захваченных браузером или оконной системой."""

from pathlib import Path

from PIL import Image, ImageChops, ImageDraw


def open_frame(path: Path) -> Image.Image:
    with Image.open(path) as source:
        frame = source.convert("RGB")
    if all(channel.getextrema()[0] == channel.getextrema()[1] for channel in frame.split()):
        raise ValueError(f"В кадре нет изображения: {path}")
    return frame


def contact_sheet(paths: list[Path], destination: Path) -> None:
    if not paths:
        raise ValueError("Для контактного листа нужен хотя бы один кадр.")
    columns, width, height = min(3, len(paths)), 400, 320
    rows = (len(paths) + columns - 1) // columns
    sheet = Image.new("RGB", (columns * width, rows * height), "#222228")
    captions = ImageDraw.Draw(sheet)
    for index, path in enumerate(paths):
        frame = open_frame(path)
        frame.thumbnail((width - 16, height - 34))
        x, y = index % columns * width, index // columns * height
        sheet.paste(frame, (x + (width - frame.width) // 2, y + 8))
        captions.text((x + 8, y + height - 20), path.stem, fill="white")
    sheet.save(destination)


def compare(before_path: Path, after_path: Path, output: Path) -> dict[str, object]:
    before, after = open_frame(before_path), open_frame(after_path)
    if before.size != after.size:
        raise ValueError("Для попиксельного сравнения нужны кадры одного размера.")
    difference = ImageChops.difference(before, after)
    red, green, blue = difference.split()
    maximum = ImageChops.lighter(ImageChops.lighter(red, green), blue)
    histogram = maximum.histogram()
    total = before.width * before.height
    changed = total - histogram[0]
    output.mkdir(parents=True, exist_ok=True)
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
