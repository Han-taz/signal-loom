"""What one chat turn read from the web and what it wants to start (B.1, P.1).

A tool that starts something only stages it. The turn decides at its end: without web text the
staged actions run, and with web text they become proposals that a person has to accept. The
order of calls inside the turn therefore does not matter.
"""

from __future__ import annotations

import html
import re
import unicodedata
import uuid
from collections.abc import Awaitable, Callable, Collection, Iterable
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from typing import Any, Literal, Protocol, TypeVar
from urllib.parse import quote, unquote

from pydantic import BaseModel, ConfigDict

from app.copilot.tool_spec import ToolDefinition
from app.search.models import SearchResult

PROPOSAL_TTL = timedelta(minutes=60)
MAX_SEARCHES_PER_TURN = 3
MAX_ACTIONS_PER_TURN = 5


class _Wire(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class ActionProposal(_Wire):
    """Something the agent wants to start and the user has not accepted."""

    proposal_id: str
    tool: str
    summary_ko: str
    summary_en: str
    reason: Literal["web_text_in_turn"] = "web_text_in_turn"
    expires_at_utc: datetime


class ActionOutcome(_Wire):
    """What happened to an action that ran, at the end of a turn or after the user accepted it."""

    tool: str
    ok: bool
    summary_ko: str
    summary_en: str
    result_id: str | None = None
    error: str | None = None


@dataclass(frozen=True)
class PreparedAction:
    """A validated action. `arguments` are what will run, not what the model wrote."""

    tool: str
    arguments: BaseModel
    summary_ko: str
    summary_en: str


    def filtered(self, allowed: Collection[str]) -> PreparedAction:
        """The same action with web-written addresses removed from everything that is stored."""
        return replace(
            self,
            arguments=filter_model(self.arguments, allowed),
            summary_ko=keep_known_links(self.summary_ko, allowed),
            summary_en=keep_known_links(self.summary_en, allowed),
        )


@dataclass(frozen=True)
class ActionTool:
    """A tool that starts something. `prepare` raises ValueError when the request is not possible.

    `run` returns the ID of what it started. It must never order, enable a strategy, loosen a
    limit, or raise a permission.
    """

    definition: ToolDefinition
    prepare: Callable[[dict[str, Any]], Awaitable[PreparedAction]]
    run: Callable[[PreparedAction], Awaitable[str | None]]


class TurnStep(_Wire):
    """One tool call of a running turn, sent when it starts and again when it ends."""

    step: int
    tool: str
    label_ko: str
    label_en: str
    state: Literal["running", "done", "failed"]
    summary: str = ""


class _ToolTrace(Protocol):
    @property
    def ok(self) -> bool: ...
    @property
    def summary(self) -> str: ...


_Payload = TypeVar("_Payload")
_Trace = TypeVar("_Trace", bound=_ToolTrace)


class StepReporter:
    """Numbers the tool calls of one turn and passes them on while the turn still runs."""

    def __init__(self, send: Callable[[TurnStep], None]) -> None:
        self._send = send
        self._count = 0

    async def track(
        self, tool: str, definition: ToolDefinition | None, call: Awaitable[tuple[_Payload, _Trace]]
    ) -> tuple[_Payload, _Trace]:
        """Await one tool call and report its start and its end."""
        self._count += 1
        step = TurnStep(
            step=self._count,
            tool=tool,
            label_ko=definition.label_ko if definition else tool,
            label_en=definition.label_en if definition else tool,
            state="running",
        )
        self._send(step)
        payload, trace = await call
        ended: Literal["done", "failed"] = "done" if trace.ok else "failed"
        self._send(step.model_copy(update={"state": ended, "summary": trace.summary}))
        return payload, trace


def ignore_step(_step: TurnStep) -> None:
    """For callers that only want the finished answer."""


@dataclass
class TurnState:
    """Mutable record of one turn. `user_texts` are the user's own words in this chat."""

    user_texts: tuple[str, ...]
    reporter: StepReporter = field(default_factory=lambda: StepReporter(ignore_step))
    # Web text read earlier in this chat still shapes the model's answers.
    web_in_history: bool = False
    earlier_urls: frozenset[str] = frozenset()
    searches: int = 0
    # Why searches of this turn brought nothing, in Korean.
    search_failures: list[str] = field(default_factory=list)
    sources: list[SearchResult] = field(default_factory=list)
    staged: list[PreparedAction] = field(default_factory=list)

    @property
    def has_web_text(self) -> bool:
        return self.web_in_history or bool(self.sources)

    @property
    def known_urls(self) -> frozenset[str]:
        return self.earlier_urls | {source.url for source in self.sources}

    def stage(self, action: PreparedAction) -> None:
        if len(self.staged) >= MAX_ACTIONS_PER_TURN:
            raise ValueError(f"At most {MAX_ACTIONS_PER_TURN} actions fit in one turn.")
        if any((a.tool, a.arguments) == (action.tool, action.arguments) for a in self.staged):
            raise ValueError("The same action is already planned in this turn.")
        self.staged.append(action)


class ActionProposalStore:
    """Single-use proposals held in memory. The browser gets an ID, never the arguments to send."""

    _MAX_ENTRIES = 128

    def __init__(self) -> None:
        self._pending: dict[str, tuple[ActionProposal, PreparedAction]] = {}

    def add(self, action: PreparedAction, *, now: datetime | None = None) -> ActionProposal:
        proposal = ActionProposal(
            proposal_id=f"act-{uuid.uuid4().hex[:16]}",
            tool=action.tool,
            summary_ko=action.summary_ko,
            summary_en=action.summary_en,
            expires_at_utc=(now or datetime.now(UTC)) + PROPOSAL_TTL,
        )
        self._pending[proposal.proposal_id] = (proposal, action)
        while len(self._pending) > self._MAX_ENTRIES:
            self._pending.pop(next(iter(self._pending)))
        return proposal

    def is_pending(self, proposal_id: str) -> bool:
        entry = self._pending.get(proposal_id)
        return entry is not None and datetime.now(UTC) <= entry[0].expires_at_utc

    def take(
        self, proposal_id: str, *, now: datetime | None = None
    ) -> tuple[ActionProposal, PreparedAction]:
        """Remove and return a pending action, so a second click finds nothing."""
        entry = self._pending.pop(proposal_id, None)
        if entry is None or (now or datetime.now(UTC)) > entry[0].expires_at_utc:
            raise KeyError(f"No pending proposal {proposal_id!r}. It was used, dropped, or expired.")
        return entry

    def restore(self, proposal: ActionProposal, action: PreparedAction) -> None:
        """Offer an action again after it failed, for example because the watch list was full."""
        self._pending[proposal.proposal_id] = (proposal, action)

    def discard(self, proposal_id: str) -> bool:
        return self._pending.pop(proposal_id, None) is not None


# Characters that hide or reorder text; a renderer may ignore them inside an address.
_HIDDEN = re.compile(r"[\u00ad\u034f\u061c\u115f\u1160\u180e\u200b\u200c\u200e\u200f\u202a-\u202e\u2060-\u206f\u3164\ufeff\uffa0]")
_HTML_TAG = re.compile(r"</?[a-zA-Z!][^>]*>")
_ADDRESS = re.compile(
    r"<?(?:[a-z][a-z0-9+.-]*:(?://|\\\\)|(?:javascript|vbscript|mailto|xmpp|tel):(?=\S)|data:(?=[a-z]+/)|www\.)[^\s<>)\]\"']+>?"
    r"|(?<![\w/\\:])[/\\]{2}[^\s<>)\]\"']+\.[^\s<>)\]\"']+",
    re.IGNORECASE,
)


# What is left of a link whose address was taken out: "[🔗]()", "[기사] ( )", "(출처: )".
_EMPTY_LINK = re.compile(r"\[(?P<label>[^\[\]\n]*)\]\s?\(\s*\)|\((?:출처|링크|source|link)?\s*:?\s*\)", re.IGNORECASE)
_LINK_WORD = re.compile(r"[\W_]*(?:링크|바로\s*가기|원문|link|source)?[\W_]*", re.IGNORECASE)
# A link sign that no link follows. Its neighbours are no letters, so removing it joins nothing.
_LONE_SIGN = re.compile(r"[ \t]*\[[🔗🌐](?:\ufe0f)?\](?!\()|[ \t]*(?<![\w:/.\\])[🔗🌐](?:\ufe0f)?(?=[ \t]*(?:$|[\n|),]|\](?!\()))", re.MULTILINE)


def _label_only(match: re.Match[str]) -> str:
    label = match.group("label") or ""
    return "" if _LINK_WORD.fullmatch(label) else label


def _defuse(text: str) -> str:
    """Leave no address, and none of the bracket pairs that Markdown needs to build a link."""
    while True:  # What is taken out may have separated the halves of another address.
        rest = _ADDRESS.sub("", _HTML_TAG.sub("", html.unescape(text)))
        rest = _EMPTY_LINK.sub(_label_only, rest)
        if rest == text:
            break
        text = rest
    return text.replace("![", "[").replace("](", "] (").replace("][", "] [").replace("]:", "] :")


def _spellings(url: str) -> set[str]:
    """Other ways to write one address, which models do with Korean paths and "&".

    The known spelling replaces them in the reply, so none of them can carry anything away.
    """
    plain = unquote(url)
    found = {
        url, plain, quote(plain, safe="/:?&=#+%~@!$,;.-_"),
        re.sub(r"%[0-9a-fA-F]{2}", lambda m: m.group().lower(), url),
        re.sub(r"%[0-9a-fA-F]{2}", lambda m: m.group().upper(), url),
    }  # fmt: skip
    found |= {unicodedata.normalize(form, s) for s in found for form in ("NFC", "NFD")}
    found |= {s.replace("&", "&amp;") for s in found}
    return {s for s in found if not re.search(r"[\s<>()\[\]\"'\\`]", s)}


def keep_known_links(markdown: str, allowed: Iterable[str]) -> str:
    """Remove images, HTML, and every link that is not one of the search results.

    An instruction hidden in a page could make the model write an address that carries account
    data away as soon as the browser loads the image or the user clicks. The exact known links are
    cut out first. Everything between them loses its addresses and link syntax, so a nested,
    split, or reference link cannot survive. Filtering twice changes nothing.
    """
    text = _HIDDEN.sub("", markdown)
    spelled = {s: url for url in allowed if url for s in _spellings(url)} | {u: u for u in allowed if u}
    if not spelled:
        return _LONE_SIGN.sub("", _defuse(text))
    urls = "|".join(re.escape(s) for s in sorted(spelled, key=len, reverse=True))
    link = re.compile(
        rf"!?\[(?P<label>[^\[\]\n]*)\]\((?P<target>{urls})\)|(?P<bare>{urls})(?![\w/?#&=%+~@:$-]|[.,;!](?=\w))",
        re.ASCII,
    )
    parts: list[str] = []
    end = 0
    for match in link.finditer(text):
        parts.append(_defuse(text[end : match.start()]))
        if (target := match.group("target")) is not None:
            parts.append(f"[{_defuse(match.group('label'))}]({spelled[target]})")
        else:
            follows = text[match.end() : match.end() + 1]
            # A renderer would read letters after a bare address as a part of it.
            parts.append(spelled[match.group("bare")] + ("" if follows in {"", " ", "\n", ")", ">"} else " "))
        end = match.end()
    return _LONE_SIGN.sub("", "".join([*parts, _defuse(text[end:])]))


def keep_known_links_in[T](value: T, allowed: Collection[str]) -> T:
    """Apply `keep_known_links` to every text in a JSON-like value."""
    if isinstance(value, str):
        return keep_known_links(value, allowed)  # type: ignore[return-value]  # str in, str out
    if isinstance(value, dict):
        return {k: keep_known_links_in(v, allowed) for k, v in value.items()}  # type: ignore[return-value]
    if isinstance(value, list):
        return [keep_known_links_in(v, allowed) for v in value]  # type: ignore[return-value]
    return value


def filter_model[M: BaseModel](model: M, allowed: Collection[str]) -> M:
    """Return `model` with every text filtered."""
    return type(model).model_validate(keep_known_links_in(model.model_dump(mode="json"), allowed))
