"""One look for the Anbar water and agriculture tools: the Anbar guide design, as used in CropMonitor Anbar
(Cairo, slate header with the partners' logos, teal figures).

The logos and fonts live in engine/web/brand/. A copy of the tool without the logo files (the public one) still works
and simply shows none.
"""
from __future__ import annotations

import base64
from pathlib import Path

from .lang import english

SLATE, TEAL, INK, MUTED, LINE, PAGE = "#37474F", "#00796B", "#1c2529", "#607078", "#dde3e6", "#f3f5f6"
FOLDER = Path(__file__).resolve().parent / "web" / "brand"
LOGOS = (("logo-gizdz.png", "GIZ"), ("logo-anbar.png", "محافظة الأنبار"), ("logo-dwr.png", "مديرية الموارد المائية في الأنبار"))
ALT_EN = {"محافظة الأنبار": "Anbar Governorate", "مديرية الموارد المائية في الأنبار": "Directorate of Water Resources in Anbar"}


def logo_files() -> list:
    return [(FOLDER / name, alt) for name, alt in LOGOS if (FOLDER / name).is_file()]


def _data(path: Path, mime: str) -> str:
    return f"data:{mime};base64," + base64.b64encode(path.read_bytes()).decode("ascii")


def font_css() -> str:
    """Cairo inside the page, so it looks the same on a computer that does not have the font."""
    out = []
    for weight, name in ((400, "Cairo-Regular.ttf"), (700, "Cairo-Bold.ttf")):
        f = FOLDER / name
        if f.is_file():
            out.append(f"@font-face{{font-family:Cairo;src:url({_data(f, 'font/ttf')});font-weight:{weight}}}")
    return "".join(out)


def logos_html() -> str:
    images = "".join(f'<img src="{_data(path, "image/png")}" alt="{ALT_EN.get(alt, alt) if english() else alt}">'
                     for path, alt in logo_files())
    return f'<div class="logos">{images}</div>' if images else ""
