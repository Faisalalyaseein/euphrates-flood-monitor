"""The language of the words written into the report and the dashboard: Arabic (default) or English.

    with lang.use("en"):
        ...   # every T(ar, en) inside gives the English words
"""
from __future__ import annotations

from contextlib import contextmanager

_STACK = ["ar"]


def code() -> str:
    return _STACK[-1]


def english() -> bool:
    return _STACK[-1] == "en"


def T(ar: str, en: str) -> str:
    return en if _STACK[-1] == "en" else ar


@contextmanager
def use(language: str):
    _STACK.append("en" if language == "en" else "ar")
    try:
        yield
    finally:
        _STACK.pop()
