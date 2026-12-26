"""Combines stored results into the verdict of a strategy revision."""

from __future__ import annotations

from collections.abc import Sequence
from decimal import Decimal

from app.db.store import StateStore
from app.quant.planning import ENGINE_VERSION
from app.quant.results import (
    REQUIRED_CHECKS,
    Check,
    CheckName,
    CheckStatus,
    Overall,
    StrategyVerdict,
    ValidationResult,
    VerdictListItem,
    VerdictView,
    attempts_check,
    decide,
    make_check,
)
from app.quant.storage import PREVIEW, QuantStorage, Trial, VerdictRow
from app.quant.trust import deflated_sharpe, most_spread
from app.shadow.hashing import compute_workflow_version_hash
from app.workflow.models import WorkflowGraph

MAX_LISTED = 500


class VerdictService:
    """Reads verdicts. The attempt count is applied at read time: testing more versions later
    weakens an earlier verdict, which a stored one would hide."""

    def __init__(self, store: StateStore, storage: QuantStorage) -> None:
        self._store = store
        self._storage = storage

    async def link(self, job_id: str, revision: int | None = None) -> None:
        """Keep a finished default validation as the verdict of the revision it tested.

        Anything else is left alone: a what-if answers another question, and storing it would let
        a kinder period or cost replace the verdict.
        """
        job = await self._storage.job(job_id)
        revision = revision if revision is not None else job.revision
        if (
            job.kind != "validation"
            or job.assumptions_id
            or job.result_json is None
            or revision is None
        ):
            return
        result = ValidationResult.model_validate_json(job.result_json)
        await self._storage.record_trial(
            job.workflow_id,
            job.spec_hash,
            job.assumptions_id,
            result.summary.sharpe_shape.sharpe.value,
            job.updated_at_utc,
            seen_through=result.summary.unseen.last_day,
            validated=True,
        )
        await self._storage.save_verdict(
            VerdictRow(
                workflow_id=job.workflow_id,
                revision=revision,
                spec_hash=job.spec_hash,
                setup_hash=job.setup_hash,
                job_id=job_id,
                summary=result.summary,
                tested_at_utc=job.updated_at_utc,
            )
        )

    async def view(self, workflow_id: str, revision: int | None = None) -> VerdictView:
        record = await self._store.get_workflow_record(workflow_id)
        if record is None:
            raise KeyError(f"Workflow not found: {workflow_id!r}")
        spec_hash = compute_workflow_version_hash(WorkflowGraph.model_validate_json(record[0]))

        def holds(row: VerdictRow | None) -> bool:
            """Tested in this version of the strategy, by the rules that judge it today."""
            return (
                row is not None
                and row.spec_hash == spec_hash
                and row.summary.assumptions.engine_version == ENGINE_VERSION
            )

        row = await self._storage.verdict(workflow_id, revision)
        if revision is None and not holds(row):
            # The version may have been tested before it was saved, or before it was edited back.
            job_id = await self._storage.finished_validation(workflow_id, spec_hash)
            if job_id is not None:
                await self.link(job_id, record[1])
                row = await self._storage.verdict(workflow_id)
        if revision is not None and row is None:
            raise KeyError(f"Revision {revision} of {workflow_id!r} has no verdict.")
        active = await self._storage.active_jobs(workflow_id, spec_hash)
        verdict = await self._compose(row) if row is not None else None
        current = holds(row)
        validating = any(job.kind == "validation" and not job.what_if for job in active)
        return VerdictView(
            workflow_id=workflow_id,
            revision=record[1],
            status="never_tested" if row is None else "current" if current else "stale",
            overall=(
                Overall.CHECKING
                if validating
                else verdict.overall
                if verdict is not None and current
                else None
            ),
            verdict=verdict,
            active_jobs=active,
            recent_jobs=await self._storage.recent_jobs(workflow_id, spec_hash),
        )

    async def listing(self) -> list[VerdictListItem]:
        """One entry per saved strategy, in the store's order."""
        items: list[VerdictListItem] = []
        for raw in await self._store.list_workflow_jsons(limit=MAX_LISTED):
            view = await self.view(WorkflowGraph.model_validate_json(raw).id)
            verdict = view.verdict
            items.append(
                VerdictListItem(
                    workflow_id=view.workflow_id,
                    revision=view.revision,
                    status=view.status,
                    overall=view.overall,
                    headline=verdict.summary.headline if verdict is not None else None,
                    tested_revision=verdict.revision if verdict is not None else None,
                    tested_at_utc=verdict.tested_at_utc if verdict is not None else None,
                )
            )
        return items

    async def _compose(self, row: VerdictRow) -> StrategyVerdict:
        trials = await self._storage.trials(row.workflow_id)
        own = next((t for t in trials if (t.spec_hash, t.assumptions_id) == (row.spec_hash, "")), None)
        since = (own.validated_at_utc if own is not None else None) or row.tested_at_utc
        others = [trial for trial in trials if trial is not own]
        # Seeing where this same rule trades is not a reason to have changed it.
        looks = [
            trial
            for trial in others
            if trial.created_at_utc < since
            and trial.seen_through > row.summary.seen.last_day
            and (trial.assumptions_id, trial.spec_hash) != (PREVIEW, row.spec_hash)
        ]
        # A preview shows signals and trades but no return, so it is a look and not an attempt.
        shown = {t.spec_hash for t in looks if t.assumptions_id != PREVIEW} - {row.spec_hash}
        previewed = {t.spec_hash for t in looks} - shown - {row.spec_hash}
        found = {check.name: check for check in row.summary.checks}
        for name in REQUIRED_CHECKS:
            # An older engine version did not have every check.
            found.setdefault(name, make_check(name, CheckStatus.NOT_RUN))
        found[CheckName.SENSITIVITY] = await self._sensitivity(row)
        shape = row.summary.sharpe_shape
        if shape.sharpe.value is None:
            found[CheckName.ATTEMPTS] = make_check(CheckName.ATTEMPTS, CheckStatus.NOT_APPLICABLE)
        else:
            # Going back to a version selects it among all tested ones, so those always count.
            # Map cells count only when they were known before this version was first tested:
            # checking a finished rule's neighbours is not a search for a better rule.
            attempts = [
                trial
                for trial in others
                if trial.sharpe is not None
                and (trial.validated_at_utc is not None or trial.created_at_utc < since)
            ]
            found[CheckName.ATTEMPTS] = attempts_check(
                deflated_sharpe(
                    shape,
                    _spread_out(shape.sharpe.value, row.spec_hash, attempts),
                    row.summary.evidence,
                    tried=1 + len(attempts),
                ),
                len(previewed),
            )
        checks: tuple[Check, ...] = tuple(found[name] for name in CheckName)
        return StrategyVerdict(
            revision=row.revision,
            job_id=row.job_id,
            tested_at_utc=row.tested_at_utc,
            overall=decide(checks),
            checks=checks,
            summary=row.summary,
            unseen_period="used" if looks else "fresh",
            earlier_versions=len(shown),
            previewed_versions=len(previewed),
        )

    async def _sensitivity(self, row: VerdictRow) -> Check:
        if not row.summary.tunable:
            return make_check(CheckName.SENSITIVITY, CheckStatus.NOT_APPLICABLE)
        done = await self._storage.sensitivity(row.setup_hash)
        if done is not None:
            return done
        active = await self._storage.active_jobs(row.workflow_id, row.spec_hash)
        running = any(job.kind == "parameter_plane" for job in active)
        return make_check(
            CheckName.SENSITIVITY, CheckStatus.RUNNING if running else CheckStatus.NOT_RUN
        )


def _spread_out(own: Decimal, spec_hash: str, attempts: Sequence[Trial]) -> list[Decimal]:
    """The attempts whose results differ most: every one, or one for each distinct rule.

    Repeating a rule with another seed or a little more capital adds almost equal values. They
    would shrink the spread of the attempts, and with it the bar that a lucky result must clear.
    """
    known = [(t.spec_hash, t.assumptions_id, t.sharpe) for t in attempts if t.sharpe is not None]
    # Sorted so that the default assumptions, an empty ID, overwrite the others.
    by_rule = {rule: value for rule, _, value in sorted(known, key=lambda t: t[1], reverse=True)}
    every = sorted({own, *(value for _, _, value in known)})
    rules = sorted({**by_rule, spec_hash: own}.values())
    return most_spread(every, rules)
