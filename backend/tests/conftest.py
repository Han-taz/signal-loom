"""Every alert that any test makes the app build must be readable for its owner."""

from __future__ import annotations

import re
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from app.notifications.base import AlertEvent

_APP = Path(__file__).resolve().parent.parent / "app"
_CODE = re.compile(r"\b[a-z][a-z0-9]*(?:_[a-z0-9]+)+\b|\b[A-Z]{2,}(?:_[A-Z]+)+\b|\b(?:KRX|NXT|NASDAQ|NYSE|AMEX):[A-Z0-9]")
_HANGUL = re.compile(r"[가-힣]")


def unreadable(text: str) -> str | None:
    if not _HANGUL.search(text):
        return f"not Korean: {text!r}"
    code = _CODE.search(text)
    return f"raw code {code.group()!r} in {text!r}" if code else None


@pytest.fixture(autouse=True)
def alerts_are_plain_korean(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Fails a test in which the app builds an alert with an English title or a raw code.

    A stored alert is read back in `db/store.py`, which writes no text of its own.
    """
    found: list[str] = []
    build = AlertEvent.__init__

    def checked(self: AlertEvent, **data: Any) -> None:
        build(self, **data)
        caller = Path(sys._getframe(1).f_code.co_filename)
        if caller.is_relative_to(_APP) and caller.name != "store.py":
            found.extend(p for p in map(unreadable, (self.title, self.message)) if p is not None)

    monkeypatch.setattr(AlertEvent, "__init__", checked)
    yield
    assert not found, found
