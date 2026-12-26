#!/usr/bin/env python3
"""Able-to-fail self-tests for SignalLoom's deterministic static gates.

Proves that scripts/verify_invariants.py actually rejects deliberate violations
of B.1, B.2, G.6, and G.8 while accepting compliant code (docs/verification.md).
"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from verify_git_conventions import (
    extract_first_subject,
    validate_branch_name,
    validate_commit_header,
)
from verify_invariants import run_checks
from verify_ui_text import run_checks as run_ui_text_checks


def write(root: Path, rel: str, content: str) -> None:
    target = root / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")


class TestStaticInvariantGate(unittest.TestCase):
    def test_b1_rejects_direct_submit_order_outside_execution_engine(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write(
                root,
                "backend/app/workflow/nodes/bad_node.py",
                "async def run(broker, order):\n    return await broker.submit_order(order)\n",
            )
            violations, _, _ = run_checks(root)
            self.assertTrue(any("[B.1]" in v for v in violations), violations)

    def test_b1_allows_submit_order_inside_execution_engine(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write(
                root,
                "backend/app/engine/execution.py",
                "async def execute(broker, order):\n    return await broker.submit_order(order)\n",
            )
            violations, _, _ = run_checks(root)
            self.assertEqual(violations, [])

    def test_b2_rejects_naive_datetimes_and_accepts_utc(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write(
                root,
                "backend/app/engine/clock_bad.py",
                "from datetime import datetime\na = datetime.now()\nb = datetime.utcnow()\n",
            )
            violations, _, _ = run_checks(root)
            b2 = [v for v in violations if "[B.2]" in v]
            self.assertEqual(len(b2), 2, violations)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write(
                root,
                "backend/app/engine/clock_ok.py",
                "from datetime import datetime, timezone\na = datetime.now(timezone.utc)\n",
            )
            violations, _, _ = run_checks(root)
            self.assertEqual(violations, [])

    def test_g6_rejects_float_financial_fields_and_accepts_decimal(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write(
                root,
                "backend/app/domain/order.py",
                "class Order:\n    limit_price: float\n    quantity: float\n",
            )
            write(
                root,
                "backend/app/backtest/metrics.py",
                "class Metrics:\n    slippage_cost: float\n",
            )
            violations, _, _ = run_checks(root)
            g6 = [v for v in violations if "[G.6]" in v]
            self.assertEqual(len(g6), 3, violations)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write(
                root,
                "backend/app/domain/order.py",
                "from decimal import Decimal\nclass Order:\n    limit_price: Decimal\n    quantity: Decimal\n",
            )
            violations, _, _ = run_checks(root)
            self.assertEqual(violations, [])

    def g6_violations(self, rel: str, content: str) -> list[str]:
        with tempfile.TemporaryDirectory() as tmp:
            write(Path(tmp), rel, content)
            violations, _, _ = run_checks(Path(tmp))
            return [v for v in violations if "[G.6]" in v]

    def test_g6_rejects_plural_financial_names(self) -> None:
        source = "def f(weights: list[float], prices: list[float]) -> None: ...\n"
        found = self.g6_violations("backend/app/backtest/plural.py", source)
        self.assertEqual(len(found), 2, found)
        exact = source.replace("float", "Decimal")
        self.assertEqual(
            self.g6_violations("backend/app/backtest/plural.py", exact), []
        )

    def test_g6_allows_float_in_quant_only_in_computation_files(self) -> None:
        source = "HALF = 0.5\n\ndef mean(values: list[float]) -> None: ...\n"
        for name in ("models.py", "jobs.py", "nested/stats.py"):
            found = self.g6_violations(f"backend/app/quant/{name}", source)
            self.assertEqual(len(found), 2, (name, found))
        for name in ("returns.py", "stats.py", "trust.py", "portfolio.py", "random_picks.py"):
            self.assertEqual(
                self.g6_violations(f"backend/app/quant/{name}", source), []
            )

    def test_g6_rejects_float_money_even_in_quant_computation_files(self) -> None:
        found = self.g6_violations(
            "backend/app/quant/stats.py", "def f(costs: list[float]) -> None: ...\n"
        )
        self.assertEqual(len(found), 1, found)

    def test_g6_rejects_quant_imports_from_order_code(self) -> None:
        statements = (
            "import app.quant.stats\n",
            "from app.quant.stats import performance\n",
            "from app import quant\n",
            "from ..quant import stats\n",
            "from .. import quant\n",
            "def late() -> None:\n    from app.quant import trust\n",
        )
        for directory in ("workflow", "engine", "scheduler", "shadow", "brokers"):
            for statement in statements:
                found = self.g6_violations(
                    f"backend/app/{directory}/bad.py", statement
                )
                self.assertEqual(len(found), 1, (directory, statement, found))
        nested = self.g6_violations(
            "backend/app/brokers/kis/bad.py", "from ...quant import stats\n"
        )
        self.assertEqual(len(nested), 1, nested)
        self.assertEqual(
            self.g6_violations(
                "backend/app/api/good.py", "from app.quant.stats import performance\n"
            ),
            [],
        )
        self.assertEqual(
            self.g6_violations(
                "backend/app/workflow/good.py", "from app.quantity import parse\n"
            ),
            [],
        )

    def test_g8_rejects_bare_suppressions_and_accepts_scoped_codes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write(
                root,
                "backend/app/domain/bad.py",
                "x = 1  # type: ignore\ny = 2  # noqa\n",
            )
            write(
                root,
                "frontend/src/bad.ts",
                "// @ts-ignore\nconst a = 1;\n// eslint-disable-next-line\nconst b = 2;\n",
            )
            violations, _, _ = run_checks(root)
            g8 = [v for v in violations if "[G.8]" in v]
            self.assertEqual(len(g8), 4, violations)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write(
                root,
                "backend/app/domain/ok.py",
                "x = 1  # type: ignore[assignment]  # vendor stub mismatch\ny = 2  # noqa: S101\n",
            )
            write(
                root,
                "frontend/src/ok.ts",
                "// eslint-disable-next-line @typescript-eslint/no-unused-vars\nconst b = 2;\n",
            )
            violations, _, _ = run_checks(root)
            self.assertEqual(violations, [])

    def test_f3_rejects_raw_palette_and_hex_in_feature_tsx_and_accepts_semantic_tokens(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write(
                root,
                "frontend/src/components/BadCard.tsx",
                'export function BadCard() { return <div className="bg-slate-900 text-rose-400" style={{ color: "#ff0000" }} />; }\n',
            )
            violations, _, _ = run_checks(root)
            f3 = [v for v in violations if "[F.3]" in v]
            self.assertEqual(len(f3), 2, violations)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write(
                root,
                "frontend/src/components/GoodCard.tsx",
                'export function GoodCard() { return <div className="bg-surface text-profit border-border" />; }\n',
            )
            violations, _, _ = run_checks(root)
            self.assertEqual(violations, [])

    def test_b1_rejects_order_free_modules_importing_broker_or_execution(self) -> None:
        for package in ("copilot", "search", "watch"):
            with self.subTest(package=package), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                write(
                    root,
                    f"backend/app/{package}/bad.py",
                    "from app.brokers.kis.adapter import KISAdapter\nfrom app.engine.execution import ExecutionEngine\n",
                )
                violations, _, _ = run_checks(root)
                b1 = [v for v in violations if "[B.1]" in v]
                self.assertEqual(len(b1), 2, violations)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write(
                root,
                "backend/app/copilot/good.py",
                "from app.workflow.patch_ops import apply_workflow_patch\n",
            )
            violations, _, _ = run_checks(root)
            self.assertEqual(violations, [])


class TestGitConventionGate(unittest.TestCase):
    def test_branch_names_accept_valid_and_reject_invalid(self) -> None:
        valid = [
            "main",
            "develop",
            "feat/kis-oauth-cache",
            "fix/42-us-exchange-code",
            "docs/git-conventions",
            "refactor/risk-rules",
            "test/kis-fixtures",
            "perf/token-bucket",
            "ci/branch-policy",
            "chore/lefthook-setup",
        ]
        for name in valid:
            self.assertEqual(validate_branch_name(name), [], name)

        invalid = [
            "feature/kis-oauth",  # wrong prefix (must be feat/)
            "Feat/kis-oauth",  # uppercase type
            "feat/KIS_OAuth",  # uppercase and underscore
            "my-random-branch",  # missing type prefix
            "release/v1.0.0",  # release is not a working branch type
            "feat/" + "a" * 60,  # exceeds 60 chars
            "feat/bad--slug",  # consecutive hyphens
        ]
        for name in invalid:
            self.assertTrue(validate_branch_name(name), f"Expected failure for {name}")

    def test_commit_headers_accept_valid_and_reject_invalid(self) -> None:
        valid = [
            "feat(kis): add persistent OAuth token cache",
            "fix(risk)!: reject orders when kill switch is active",
            "docs: document branch naming rules",
            "release: promote develop to main",
            "revert: revert feat(kis): experimental ws client",
            "Merge pull request #2 from Han-taz/develop",
            "Merge branch 'develop' into main",
            "Merge 462d443257b11dc246742830233d32b9a961f4a8 into dbb0727dfdf2f8d9e3a773e906ecae939c053cc4",
            "feat(kis): implement phase 1 backend core, risk engine, and KIS adapter (#5)",
        ]
        for header in valid:
            self.assertEqual(validate_commit_header(header), [], header)

        invalid = [
            "added kis adapter",  # missing type
            "feature(kis): add adapter",  # unknown type
            "feat(KIS): add adapter",  # uppercase scope
            "feat(kis): Add adapter",  # uppercase subject start
            "feat(kis): add adapter.",  # trailing period
            "feat(kis): " + "x" * 70,  # exceeds 72 chars
        ]
        for header in invalid:
            self.assertTrue(
                validate_commit_header(header), f"Expected failure for {header}"
            )

    def test_extract_first_subject_ignores_git_comments(self) -> None:
        raw = "# Please enter the commit message\n\nfix(api): return 423 on kill switch\n\n# comment\n"
        self.assertEqual(
            extract_first_subject(raw), "fix(api): return 423 on kill switch"
        )


class UiTextGateTests(unittest.TestCase):
    """Each kind of raw code that `verify_ui_text.py` claims to catch, on a small broken tree."""

    BACKEND = {
        "domain/errors.py": 'class GoneError(Exception):\n    code = "price_history_gone"\n',
        "api/routes.py": 'REPLY = {"error": {"code": "turn_failed"}}\n',
        "quant/planning.py": 'raise QuantRequestError("too_many_runs", "Too many.")\n',
        "engine/risk.py": 'reasons.append(f"symbol_blocked:{key}")\n',
        "engine/execution.py": 'reject(rejection_reason=f"transport_uncertain: {exc}")\n',
        "workflow/formula.py": 'class FormulaErrorCode(StrEnum):\n    TOO_LONG = "too_long"\n',
        "scheduler/models.py": 'ScheduleRunStatus = Literal["dry_run"]\n',
        "domain/receipts.py": 'class ReasonCode(StrEnum):\n    CONDITION_MET = "CONDITION_MET"\n',
    }
    FRONTEND = {
        "lib/plain-error.ts": "ERROR_TEXT = {\n  price_history_gone: [],\n  turn_failed: [],\n  too_many_runs: [],\n};\n",
        "lib/risk-reason.ts": 'const REASONS = new Map([\n  ["symbol_blocked", a],\n  ["transport_uncertain", b],\n]);\n',
        "lib/formula-errors.ts": "FORMULA_ERRORS = {\n  too_long: [],\n};\n",
        "design-system/i18n.tsx": 'runStates: { dry_run: "신호" },\nrunStates: { dry_run: "Signals" },\n',
        "lib/receipt-schemas.ts": 'ReasonCodeSchema = z.enum([\n  "CONDITION_MET",\n]);\n',
    }

    def problems(self, patch: dict[str, str]) -> list[str]:
        with tempfile.TemporaryDirectory() as tmp:
            for rel, content in self.BACKEND.items():
                write(Path(tmp), f"backend/app/{rel}", content)
            for rel, content in (self.FRONTEND | patch).items():
                write(Path(tmp), f"frontend/src/{rel}", content)
            return run_ui_text_checks(Path(tmp))

    def test_accepts_a_tree_where_every_code_has_a_sentence(self) -> None:
        self.assertEqual(self.problems({}), [])

    def test_rejects_each_code_without_a_sentence(self) -> None:
        for name, code in (
            ("lib/plain-error.ts", "price_history_gone"),
            ("lib/plain-error.ts", "turn_failed"),
            ("lib/plain-error.ts", "too_many_runs"),
            ("lib/risk-reason.ts", "symbol_blocked"),
            ("lib/risk-reason.ts", "transport_uncertain"),
            ("lib/formula-errors.ts", "too_long"),
            ("lib/receipt-schemas.ts", "CONDITION_MET"),
        ):
            found = self.problems({name: self.FRONTEND[name].replace(code, "other")})
            self.assertEqual(len(found), 1, (code, found))
            self.assertIn(f"`{code}`", found[0])

    def test_rejects_a_run_status_that_one_language_lacks(self) -> None:
        name = "design-system/i18n.tsx"
        ko, en = self.FRONTEND[name].splitlines()
        for source, language in ((f"runStates: {{}}\n{en}", "Korean"), (f"{ko}\nrunStates: {{}}", "English")):
            found = self.problems({name: source})
            self.assertEqual(len(found), 1, found)
            self.assertIn(language, found[0])

    def test_rejects_a_stored_reason_that_is_a_constant(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            write(Path(tmp), "backend/app/db/store.py", 'GONE = "not_listed_by_broker"\n')
            write(Path(tmp), "backend/app/scheduler/service.py", "ok = order.rejection_reason != GONE\n")
            found = run_ui_text_checks(Path(tmp))
        self.assertEqual(len(found), 1, found)
        self.assertIn("`not_listed_by_broker`", found[0])

    def test_rejects_a_notice_and_a_waiting_sale_that_no_screen_explains(self) -> None:
        source = 'SALE_WAITS = "sale_waits"\nfound = [f"{SALE_WAITS}:{symbol}"]\n'
        with tempfile.TemporaryDirectory() as tmp:
            write(Path(tmp), "backend/app/scheduler/service.py", source)
            write(Path(tmp), "backend/app/scheduler/ownership.py", 'raise SaleWaitsError(["account_not_explained"])\n')
            found = run_ui_text_checks(Path(tmp))
            self.assertEqual(sorted(line.split("`")[1] for line in found), ["account_not_explained", "sale_waits"])
            write(Path(tmp), "frontend/src/components/today/attention.ts", 'const NOTICE_CODES = {\n  sale_waits: "x",\n};\n')
            write(Path(tmp), "frontend/src/lib/risk-reason.ts", 'const REASONS = new Map([\n  ["account_not_explained", x],\n]);\n')
            self.assertEqual(run_ui_text_checks(Path(tmp)), [])
            write(Path(tmp), "backend/app/scheduler/ownership.py", 'raise RiskRejectedError(["account_not_explained" if x else "lease_lost"])\n')
            [found_line] = run_ui_text_checks(Path(tmp))
            self.assertIn("`lease_lost`", found_line)

    def test_rejects_an_alert_in_english(self) -> None:
        for text, problems in (
            ('title=f"Order filled: {key}", message="체결됐습니다."', 1),
            ('title=f"체결: {key}", message=("It has filled " "today.")', 1),
            ('title=f"체결: {key}", message=reason', 0),
        ):
            with tempfile.TemporaryDirectory() as tmp:
                write(Path(tmp), "backend/app/engine/execution.py", f"send(AlertEvent({text}))\n")
                found = [line for line in run_ui_text_checks(Path(tmp)) if "English" in line]
                self.assertEqual(len(found), problems, text)

    def test_rejects_raw_failures_and_raw_fallbacks(self) -> None:
        for line in (
            "setError(error instanceof Error ? error.message : null);",
            "setError(String(error));",
            "<p>{LABELS[row.status] ?? row.status}</p>",
        ):
            self.assertEqual(len(self.problems({"components/A.tsx": line})), 1, line)
        for line in (
            "setError(describeFailure(error));",
            "const kept = drafts[id] ?? id.length;",
        ):
            self.assertEqual(self.problems({"components/A.tsx": line}), [], line)


if __name__ == "__main__":
    unittest.main(verbosity=2)
