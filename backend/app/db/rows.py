"""Reading stored rows that another version of the app may have written (D.1, P.1)."""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterable
from enum import StrEnum

logger = logging.getLogger(__name__)


def readable[Row, Item](rows: Iterable[Row], read: Callable[[Row], Item], what: str) -> list[Item]:
    """Read every row that this version understands and log the others.

    For lists on a screen only. A query that decides about money must fail instead, because a
    missing row there would look like a missing order.
    """
    found: list[Item] = []
    for row in rows:
        try:
            found.append(read(row))
        except (ValueError, KeyError, TypeError):
            logger.exception("Left out a stored %s that this version cannot read", what)
    return found


def known_or[Member: StrEnum](kind: type[Member], raw: str, fallback: Member) -> Member:
    """The stored value, or `fallback` when this version has no such value."""
    try:
        return kind(raw)
    except ValueError:
        logger.warning("Unknown stored %s %r is shown as %s", kind.__name__, raw, fallback.value)
        return fallback
