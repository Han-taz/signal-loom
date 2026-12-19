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

    def test_b1_rejects_copilot_importing_broker_or_execution(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write(
                root,
                "backend/app/copilot/bad.py",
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


if __name__ == "__main__":
    unittest.main(verbosity=2)
