"""Переиспользуемое представление тонального контура."""

from html import escape

from anki_toolkit.modules.pitch_accent import Contour, Mora


def contour_html(morae: tuple[Mora, ...], contour: Contour) -> str:
    """Показать моры и следующий тон на двух горизонтальных уровнях."""
    columns = [
        (escape(mora.text), tone) for mora, tone in zip(morae, contour.tones, strict=True)
    ] + [("Следующий", contour.following_tone)]
    rows = []
    for level in ("H", "L"):
        cells = "".join(
            f"<td align='center'>{'●' if tone == level else '·'}</td>" for _, tone in columns
        )
        rows.append(f"<tr><th>{level}</th>{cells}</tr>")
    names = "".join(f"<th>{mora}<br>{tone or 'не задан'}</th>" for mora, tone in columns)
    return f"<table cellspacing='5'><tr><th></th>{names}</tr>{''.join(rows)}</table>"
