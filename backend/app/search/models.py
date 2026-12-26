"""Search results, provider descriptions, and errors."""

from __future__ import annotations

import re
import unicodedata
from datetime import datetime
from typing import Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field

SearchProviderId = Literal["ai", "gdelt", "tavily"]
SEARCH_PROVIDER_IDS: tuple[SearchProviderId, ...] = ("ai", "gdelt", "tavily")

# Format, control, private-use, and surrogate characters, which can hide text.
_INVISIBLE = frozenset({"Cf", "Cc", "Co", "Cs"})
_TAG = re.compile(r"<[^>]{0,300}>")
_SPACED_DECIMAL = re.compile(r"(?<=\d) \. (?=\d)")
_SPACE_BEFORE_MARK = re.compile(r" (?=[,.%?!])")


class SearchError(Exception):
    """A search that returned nothing usable, with a message that is safe to show."""

    def __init__(self, message: str, ko: str) -> None:
        super().__init__(message)
        self.ko = ko


class _Wire(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class SearchResult(_Wire):
    """One page found on the web. Its text was written by strangers."""

    title: str
    url: str
    source: str = Field(description="Host name of the page.")
    snippet: str = ""
    date: datetime | None
    # GDELT reports when it saw an article, which can be hours after it was published. The AI
    # connection reports how many days ago the page last changed.
    date_kind: Literal["published", "seen", "updated"]
    provider: SearchProviderId


class SearchProviderInfo(_Wire):
    id: SearchProviderId
    label: str
    needs_key: bool
    configured: bool
    signup_url: str | None
    terms_url: str
    limits_ko: str
    limits_en: str
    recommended: bool = False
    # Takes over when the active provider fails.
    fallback: bool = False
    # Only for the AI connection: what searches, and what else the gateway offers.
    model: str | None = None
    models: list[str] = []


class SearchStatus(_Wire):
    connected: bool
    active_provider: SearchProviderId | None
    how_to_connect_ko: str
    how_to_connect_en: str
    providers: list[SearchProviderInfo]


def clean_text(raw: object, limit: int) -> str:
    """Drop markup, control characters, and invisible characters, then shorten."""
    text = _TAG.sub(" ", raw if isinstance(raw, str) else "")
    visible = (
        " " if ch.isspace() else "" if unicodedata.category(ch) in _INVISIBLE else ch for ch in text
    )
    text = " ".join("".join(visible).split())
    text = _SPACE_BEFORE_MARK.sub("", _SPACED_DECIMAL.sub(".", text))
    return text if len(text) <= limit else f"{text[: limit - 1]}…"


def clean_url(raw: object) -> tuple[str, str] | None:
    """Return the URL and its host, or None for anything but a plain web address."""
    if not isinstance(raw, str) or len(raw) > 1000 or re.search(r"[\s<>\"'()\\`]", raw):
        return None
    try:
        parts = urlsplit(raw)
        host = parts.hostname
    except ValueError:
        return None
    if parts.scheme not in {"http", "https"} or not host or parts.username or "." not in host:
        return None
    return raw, host.removeprefix("www.")
