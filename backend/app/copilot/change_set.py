"""Separable workflow edits: one entry per requested change, applied or dropped one by one.

A change set keeps the base graph and the operations of every change. Applying a selection
replays it from the base in the original order, so the result does not depend on the order in
which the user pressed the buttons, and the server validates exactly the graph it returns.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from pydantic import BaseModel, ConfigDict, Field

from app.copilot.changes import Change, changes_between, describe_change, rule_sentences
from app.domain.errors import (
    WorkflowIssue,
    WorkflowRevisionConflictError,
    WorkflowValidationError,
)
from app.workflow.models import WorkflowGraph
from app.workflow.patch_ops import (
    WorkflowGraphDiff,
    WorkflowPatchOp,
    apply_workflow_patch,
    compute_workflow_diff,
)
from app.workflow.semantic_validator import full_document_hash, nodes_without_order_path

CHANGE_SET_TTL = timedelta(minutes=60)
_MAX_SETS = 128


@dataclass(frozen=True)
class EditStep:
    """One card: the user's words, and the operations that do what they ask for."""

    request: str
    operations: tuple[WorkflowPatchOp, ...]
    # The same request for another version of the graph, so that it does the same in any selection.
    rebuild: Callable[[WorkflowGraph], tuple[WorkflowPatchOp, ...]] | None = field(default=None, compare=False)

    def on(self, graph: WorkflowGraph) -> tuple[WorkflowPatchOp, ...]:
        return self.rebuild(graph) if self.rebuild is not None else self.operations


class _Wire(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class ProposedChange(_Wire):
    # A stored chat may hold fields that this version no longer has.
    model_config = ConfigDict(frozen=True, extra="ignore")

    change_id: str
    # The user's words.
    request: str
    # What the card does, read from the graphs before and after it.
    # Empty in a chat that was stored before the server said so.
    title_ko: str = ""
    title_en: str = ""
    # What changes along with it.
    also_ko: list[str] = Field(default_factory=list)
    also_en: list[str] = Field(default_factory=list)
    # Changes that must be applied before or together with this one.
    requires: list[str]
    summary_ko: list[str]
    summary_en: list[str]
    node_ids: list[str] = Field(description="Nodes this change adds, removes, or modifies.")
    dropped: bool = False


class NotUnderstood(_Wire):
    """A part of the message that led to no change, and why."""

    text: str
    reason: str


class ChangeSetView(_Wire):
    change_set_id: str
    workflow_id: str
    base_hash: str
    expires_at_utc: datetime
    changes: list[ProposedChange]


class ChangeSelection(_Wire):
    """The result of applying some changes. `applied` lists every change now in the graph."""

    graph: WorkflowGraph
    diff: WorkflowGraphDiff
    applied: list[str]
    change_set: ChangeSetView
    # The whole rule after this choice, in sentences.
    rule_ko: list[str]
    rule_en: list[str]


def apply_steps(base: WorkflowGraph, steps: Iterable[EditStep]) -> WorkflowGraph:
    graph = base
    for step in steps:
        graph = apply_workflow_patch(graph, list(step.on(graph))).candidate
    return graph


@dataclass(frozen=True)
class _Replayer:
    """Applies any selection of steps to one base and refuses selections that lose an effect."""

    base: WorkflowGraph
    # Base nodes that the full proposal disconnects on purpose, or that had no effect before.
    may_be_idle: frozenset[str]

    @classmethod
    def of(cls, base: WorkflowGraph, steps: Iterable[EditStep]) -> _Replayer:
        kept = {node.id for node in base.nodes}
        full = apply_steps(base, steps)
        return cls(
            base, frozenset(nodes_without_order_path(base) | nodes_without_order_path(full) & kept)
        )

    def run(self, steps: Iterable[EditStep]) -> WorkflowGraph:
        graph = apply_steps(self.base, steps)
        idle = nodes_without_order_path(graph) - self.may_be_idle
        if idle:
            raise WorkflowValidationError(
                issues=[
                    WorkflowIssue(
                        code="node_has_no_effect",
                        node_id=node_id,
                        message_ko=f"{node_id} 노드의 결과가 주문까지 이어지지 않아 아무 효과가 없어요.",
                        message_en=f"The output of node {node_id!r} never reaches an order node.",
                    )
                    for node_id in sorted(idle)
                ]
            )
        return graph


def _requirements(replay: _Replayer, steps: Sequence[EditStep]) -> list[set[int]]:
    """For every step, the smallest set of earlier steps without which it is not valid."""
    needs: list[set[int]] = []
    for index in range(len(steps)):
        required = set(range(index))
        for earlier in reversed(range(index)):
            smaller = required - {earlier}
            if any(earlier in needs[other] for other in smaller):
                continue
            try:
                replay.run(steps[i] for i in sorted({*smaller, index}))
            except WorkflowValidationError:
                continue
            required = smaller
        everything = set(range(index))
        if required != everything and _effect(replay, steps, required, index) != _effect(replay, steps, everything, index):
            # Valid alone, but it would do something else than it says.
            required = everything
        needs.append(required)
    return needs


def _effect(replay: _Replayer, steps: Sequence[EditStep], prior: set[int], index: int) -> set[Change]:
    before = replay.run(steps[i] for i in sorted(prior))
    after = replay.run(steps[i] for i in sorted({*prior, index}))
    return {c for c in changes_between(before, after, ko=True) if not c.derived}


@dataclass
class _Record:
    replay: _Replayer
    steps: list[EditStep]
    view: ChangeSetView
    # Hash of every graph this set produced, with the changes that are in it. Undo and redo in
    # the editor lead back to one of these graphs.
    states: dict[str, frozenset[str]] = field(default_factory=dict)


class ChangeSetStore:
    """In-memory change sets, tied to the exact canvas they were made for."""

    def __init__(self) -> None:
        self._records: dict[str, _Record] = {}

    def create(
        self, base: WorkflowGraph, steps: Sequence[EditStep], *, now: datetime | None = None
    ) -> ChangeSetView:
        ordered = list(steps)
        replay = _Replayer.of(base, ordered)
        needs = _requirements(replay, ordered)
        changes: list[ProposedChange] = []
        for index, step in enumerate(ordered):
            prior = sorted(needs[index])
            before = replay.run(ordered[i] for i in prior)
            after = replay.run(ordered[i] for i in [*prior, index])
            diff = compute_workflow_diff(before, after)
            said_ko, said_en = (describe_change(before, after, ko=ko) for ko in (True, False))
            if said_ko is None or said_en is None:
                raise WorkflowValidationError([f"The change for {step.request!r} does nothing."])
            changes.append(
                ProposedChange(
                    change_id=f"c{index + 1}",
                    request=step.request,
                    title_ko=said_ko.title,
                    title_en=said_en.title,
                    also_ko=said_ko.also,
                    also_en=said_en.also,
                    requires=[f"c{i + 1}" for i in sorted(needs[index])],
                    summary_ko=diff.summary_ko,
                    summary_en=diff.summary_en,
                    node_ids=sorted(
                        {*diff.added_nodes, *diff.removed_nodes, *(m.node_id for m in diff.modified_nodes)}
                    ),
                )
            )
        base_hash = full_document_hash(base)
        view = ChangeSetView(
            change_set_id=f"chg-{uuid.uuid4().hex[:16]}",
            workflow_id=base.id,
            base_hash=base_hash,
            expires_at_utc=(now or datetime.now(UTC)) + CHANGE_SET_TTL,
            changes=changes,
        )
        self._records[view.change_set_id] = _Record(replay, ordered, view, {base_hash: frozenset()})
        while len(self._records) > _MAX_SETS:
            self._records.pop(next(iter(self._records)))
        return view

    def is_active(self, change_set_id: str) -> bool:
        record = self._records.get(change_set_id)
        return record is not None and datetime.now(UTC) <= record.view.expires_at_utc

    def applied_in(self, change_set_id: str, graph: WorkflowGraph) -> frozenset[str] | None:
        """The changes of a set that are in `graph`. None when the set did not make this graph."""
        record = self._records.get(change_set_id)
        return record.states.get(full_document_hash(graph)) if record is not None else None

    def get(self, change_set_id: str, *, now: datetime | None = None) -> ChangeSetView:
        return self._active(change_set_id, now).view

    def _active(self, change_set_id: str, now: datetime | None) -> _Record:
        record = self._records.get(change_set_id)
        if record is None:
            raise KeyError(f"Change set not found: {change_set_id!r}")
        if (now or datetime.now(UTC)) > record.view.expires_at_utc:
            raise WorkflowValidationError(["This proposal has expired. Ask for it again."])
        return record

    def select(
        self,
        change_set_id: str,
        change_ids: Sequence[str],
        current: WorkflowGraph,
        *,
        remember: bool,
        now: datetime | None = None,
    ) -> ChangeSelection:
        """Add changes to `current`, which must be the base or a graph this set produced.

        `remember` is False for a preview, so its graph cannot be used as a starting point.
        """
        record = self._active(change_set_id, now)
        already = record.states.get(full_document_hash(current))
        if already is None:
            raise WorkflowRevisionConflictError(
                "The canvas changed after this proposal was made. Ask again for the current canvas."
            )
        known = {change.change_id: change for change in record.view.changes}
        wanted = set(change_ids)
        problems = [f"Unknown change {cid!r}." for cid in sorted(wanted - known.keys())]
        problems += [f"Change {cid!r} is already applied." for cid in sorted(wanted & already)]
        chosen = wanted | already
        for cid in sorted(wanted & known.keys()):
            if known[cid].dropped:
                problems.append(f"Change {cid!r} was dropped.")
            missing = [need for need in known[cid].requires if need not in chosen]
            if missing:
                problems.append(f"Change {cid!r} also needs {', '.join(missing)}.")
        if problems:
            raise WorkflowValidationError(problems)
        applied = [change.change_id for change in record.view.changes if change.change_id in chosen]
        graph = record.replay.run(record.steps[int(cid[1:]) - 1] for cid in applied)
        if remember:
            record.states[full_document_hash(graph)] = frozenset(applied)
        return ChangeSelection(
            graph=graph,
            diff=compute_workflow_diff(current, graph),
            applied=applied,
            change_set=record.view,
            rule_ko=rule_sentences(graph, ko=True),
            rule_en=rule_sentences(graph, ko=False),
        )

    def drop(
        self, change_set_id: str, change_ids: Sequence[str], *, now: datetime | None = None
    ) -> ChangeSetView:
        """Rule changes out, together with every change that needs them. Repeating it is harmless."""
        record = self._active(change_set_id, now)
        unknown = set(change_ids) - {change.change_id for change in record.view.changes}
        if unknown:
            raise WorkflowValidationError([f"Unknown change {cid!r}." for cid in sorted(unknown)])
        gone = set(change_ids)
        changes: list[ProposedChange] = []
        for change in record.view.changes:
            if gone.intersection(change.requires):
                gone.add(change.change_id)
            changes.append(
                change.model_copy(update={"dropped": change.dropped or change.change_id in gone})
            )
        record.view = record.view.model_copy(update={"changes": changes})
        return record.view


# -- the words of a message that say something ------------------------------------------------

_THOUSANDS = re.compile(r"(?<=\d),(?=\d{3})")
_TOKEN = re.compile(r"\d+(?:\.\d+)?|[A-Za-z]{2,}|[가-힣]{2,}")
_ENDING = re.compile(
    r"(?:으로|에서|까지|부터|이랑|해줘요|해주세요|해줘|하고|시켜줘|줘|을|를|은|는|이|가|에|의|도|로|만|와|과)$"
)
_EMPTY_WORDS = frozenset(
    ["추가", "삭제", "제거", "변경", "수정", "설정", "조정", "바꿔", "바꾸고", "넣어", "넣고", "빼", "빼고", "붙여", "붙이고", "달아", "걸어", "만들어", "해", "해줘", "하고", "여기", "여기에", "지금", "이거", "그거", "이", "그", "좀", "그리고", "그럼", "근데", "전략", "조건", "노드", "워크플로우", "부탁", "부탁해", "바꿔주면", "사게", "팔게", "하게", "해주면", "좋겠어", "좋겠어요", "싶어", "싶어요", "주세요", "please", "add", "remove", "delete", "change", "set", "update", "make", "the", "this", "that", "it", "to", "and", "node", "strategy", "workflow"]
)


def keywords(text: str) -> set[str]:
    words = {_ENDING.sub("", w.lower()) for w in _TOKEN.findall(_THOUSANDS.sub("", text))}
    return {w for w in words if w not in _EMPTY_WORDS and (w[:1].isdigit() or len(w) > 1)}
