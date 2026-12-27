"""The language of the tool's screens: Arabic (default) or English, chosen with one button on the panel and remembered.

The reports, the dashboard and the printed maps stay Arabic.
"""
from qgis.core import QgsSettings
from qgis.PyQt.QtCore import Qt

KEY = "euphratesflood/language"


def language() -> str:
    return "en" if QgsSettings().value(KEY, "ar") == "en" else "ar"


def set_language(code: str) -> None:
    QgsSettings().setValue(KEY, "en" if code == "en" else "ar")


def T(ar: str, en: str) -> str:
    return en if language() == "en" else ar


def direction():
    return Qt.LeftToRight if language() == "en" else Qt.RightToLeft


def pick(message: str) -> str:
    """Messages of the analysis tool are written "English | العربية": keep the chosen half."""
    parts = [p.strip() for p in str(message).split(" | ")]
    if len(parts) != 2:
        return message
    arabic = [any("\u0600" <= c <= "\u06ff" for c in p) for p in parts]
    if arabic[0] == arabic[1]:
        return message
    ar, en = (parts[0], parts[1]) if arabic[0] else (parts[1], parts[0])
    return T(ar, en)
