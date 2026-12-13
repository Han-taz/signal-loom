#!/usr/bin/env python3
"""Able-to-fail self-tests for SignalLoom's deterministic static gates.

Proves that scripts/verify_invariants.py actually rejects deliberate violations
of B.1, B.2, G.6, and G.8 while accepting compliant code (docs/verification.md).
"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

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
            violations, _, _ = run_checks(root)
            g6 = [v for v in violations if "[G.6]" in v]
            self.assertEqual(len(g6), 2, violations)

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


if __name__ == "__main__":
    unittest.main(verbosity=2)
