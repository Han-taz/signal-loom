#!/usr/bin/env python3
"""Deterministic static AST & source invariant gate for SignalLoom.

Enforces non-negotiable engineering and financial safety rules mechanically
without relying on LLM or agent self-review (see docs/verification.md):

1. B.1: Only backend/app/engine/execution.py may call .submit_order() / .cancel_order().
2. B.2: Reject naive datetime.now() (without tz) and datetime.utcnow() in backend/app/.
3. G.6: Reject `float` annotations on financial fields in domain/engine/brokers/db.
4. G.8: Reject bare `# type: ignore`, bare `# noqa`, and `@ts-ignore` suppressions.
"""

from __future__ import annotations

import argparse
import ast
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

ALLOWED_ORDER_CALLERS = {
    Path("backend/app/engine/execution.py"),
}

FINANCIAL_DIRS = {
    "domain",
    "engine",
    "brokers",
    "db",
    "workflow",
    "backtest",
    "scheduler",
    "shadow",
    "radar",
    "market",
}
FINANCIAL_TOKENS = {
    "price",
    "qty",
    "quantity",
    "amount",
    "notional",
    "fee",
    "tax",
    "pnl",
    "balance",
    "cash",
    "cost",
    "weight",
    "commission",
    "slippage",
}

BARE_TYPE_IGNORE_RE = re.compile(r"#\s*type:\s*ignore(?:\s|$)(?!\[)")
BARE_NOQA_RE = re.compile(r"#\s*noqa(?:\s|$)(?!:)")
TS_IGNORE_RE = re.compile(r"@ts-ignore\b")
BARE_ESLINT_DISABLE_RE = re.compile(r"eslint-disable(?:-next-line|-line)?\s*(?:\*/|$)")
RAW_TAILWIND_COLOR_RE = re.compile(
    r"\b(?:bg|text|border|ring|fill|stroke)-(?:slate|gray|zinc|neutral|stone|red|orange|amber|yellow|lime|green|emerald|teal|cyan|sky|blue|indigo|violet|purple|fuchsia|pink|rose)-\d{2,3}\b"
)
HEX_COLOR_RE = re.compile(r"['\"`][^'\"`]*#[0-9a-fA-F]{3,8}\b")


def is_financial_name(name: str) -> bool:
    tokens = [tok for tok in re.split(r"[_\W]+", name.lower()) if tok]
    return any(tok in FINANCIAL_TOKENS for tok in tokens)


def annotation_uses_float(node: ast.AST | None) -> bool:
    if node is None:
        return False
    for child in ast.walk(node):
        if isinstance(child, ast.Name) and child.id == "float":
            return True
    return False


def check_python_file(root: Path, path: Path, violations: list[str]) -> None:
    rel = path.relative_to(root)
    source = path.read_text(encoding="utf-8")

    for lineno, line in enumerate(source.splitlines(), start=1):
        if BARE_TYPE_IGNORE_RE.search(line):
            violations.append(
                f"[G.8] {rel}:{lineno}: bare '# type: ignore' forbidden; specify error code and justification"
            )
        if BARE_NOQA_RE.search(line):
            violations.append(
                f"[G.8] {rel}:{lineno}: bare '# noqa' forbidden; specify rule code (e.g. '# noqa: S101')"
            )

    try:
        tree = ast.parse(source, filename=str(rel))
    except SyntaxError as exc:
        violations.append(f"[syntax] {rel}:{exc.lineno}: {exc.msg}")
        return

    in_financial_area = len(rel.parts) >= 3 and rel.parts[2] in FINANCIAL_DIRS
    in_shadow_dir = len(rel.parts) >= 3 and rel.parts[2] == "shadow"
    in_copilot_dir = len(rel.parts) >= 3 and rel.parts[2] == "copilot"

    for node in ast.walk(tree):
        # Shadow Arena structural isolation: must NEVER import KISAdapter / app.brokers.kis
        if in_shadow_dir:
            if (
                isinstance(node, ast.ImportFrom)
                and node.module
                and node.module.startswith("app.brokers.kis")
            ):
                violations.append(
                    f"[B.1] {rel}:{node.lineno}: shadow module must not import KIS broker adapter ({node.module})"
                )
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name.startswith("app.brokers.kis"):
                        violations.append(
                            f"[B.1] {rel}:{node.lineno}: shadow module must not import KIS broker adapter ({alias.name})"
                        )
        # Copilot structural isolation: must NEVER import broker adapters, execution engine, or scheduler
        if in_copilot_dir:
            forbidden_prefixes = ("app.brokers", "app.engine.execution", "app.scheduler")
            if (
                isinstance(node, ast.ImportFrom)
                and node.module
                and node.module.startswith(forbidden_prefixes)
            ):
                violations.append(
                    f"[B.1] {rel}:{node.lineno}: copilot module must not import trading/execution module ({node.module})"
                )
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name.startswith(forbidden_prefixes):
                        violations.append(
                            f"[B.1] {rel}:{node.lineno}: copilot module must not import trading/execution module ({alias.name})"
                        )
        # B.1: Direct broker order calls outside ExecutionEngine
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr in {"submit_order", "cancel_order"}
            and rel not in ALLOWED_ORDER_CALLERS
        ):
            violations.append(
                f"[B.1] {rel}:{node.lineno}: direct '.{node.func.attr}()' call outside backend/app/engine/execution.py"
            )

        # B.2: Naive datetime.now() or datetime.utcnow()
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            if node.func.attr == "utcnow":
                violations.append(
                    f"[B.2] {rel}:{node.lineno}: 'utcnow()' is naive; use datetime.now(timezone.utc)"
                )
            elif node.func.attr == "now" and (
                isinstance(node.func.value, ast.Name)
                and node.func.value.id == "datetime"
                or isinstance(node.func.value, ast.Attribute)
                and node.func.value.attr == "datetime"
            ):
                has_tz = bool(node.args) or any(kw.arg == "tz" for kw in node.keywords)
                if not has_tz:
                    violations.append(
                        f"[B.2] {rel}:{node.lineno}: naive 'datetime.now()' without timezone; pass timezone.utc"
                    )

        # G.6: float annotations on financial fields/params
        if in_financial_area:
            if (
                isinstance(node, ast.AnnAssign)
                and isinstance(node.target, ast.Name)
                and is_financial_name(node.target.id)
                and annotation_uses_float(node.annotation)
            ):
                violations.append(
                    f"[G.6] {rel}:{node.lineno}: financial field '{node.target.id}' must use Decimal, not float"
                )
            if (
                isinstance(node, ast.arg)
                and is_financial_name(node.arg)
                and annotation_uses_float(node.annotation)
            ):
                violations.append(
                    f"[G.6] {rel}:{node.lineno}: financial parameter '{node.arg}' must use Decimal, not float"
                )


def check_frontend_file(root: Path, path: Path, violations: list[str]) -> None:
    rel = path.relative_to(root)
    rel_posix = rel.as_posix()
    is_feature_tsx = (
        path.suffix == ".tsx"
        and not rel_posix.startswith("frontend/src/design-system/")
        and not rel_posix.startswith("frontend/src/components/ui/")
        and not path.name.endswith(".test.tsx")
    )
    source = path.read_text(encoding="utf-8")
    for lineno, line in enumerate(source.splitlines(), start=1):
        if TS_IGNORE_RE.search(line):
            violations.append(
                f"[G.8] {rel}:{lineno}: '@ts-ignore' forbidden; fix the type or use justified '@ts-expect-error'"
            )
        if BARE_ESLINT_DISABLE_RE.search(line):
            violations.append(
                f"[G.8] {rel}:{lineno}: bare 'eslint-disable' forbidden; name the exact rule"
            )
        if is_feature_tsx:
            raw_match = RAW_TAILWIND_COLOR_RE.search(line)
            if raw_match:
                violations.append(
                    f"[F.3] {rel}:{lineno}: raw palette class '{raw_match.group(0)}' forbidden; use Design System semantic tokens/primitives"
                )
            if HEX_COLOR_RE.search(line):
                violations.append(
                    f"[F.3] {rel}:{lineno}: hardcoded hex color forbidden in feature UI; define a token in design-system/tokens.css"
                )


def run_checks(root: Path) -> tuple[list[str], int, int]:
    violations: list[str] = []
    py_count = 0
    ts_count = 0

    backend_app = root / "backend" / "app"
    if backend_app.exists():
        for py_file in sorted(backend_app.rglob("*.py")):
            py_count += 1
            check_python_file(root, py_file, violations)

    frontend_src = root / "frontend" / "src"
    if frontend_src.exists():
        for ext in ("*.ts", "*.tsx"):
            for ts_file in sorted(frontend_src.rglob(ext)):
                ts_count += 1
                check_frontend_file(root, ts_file, violations)

    return violations, py_count, ts_count


def main() -> int:
    parser = argparse.ArgumentParser(description="Verify static code invariants.")
    parser.add_argument(
        "--root",
        type=Path,
        default=ROOT,
        help="Repository root to inspect (default: SignalLoom root)",
    )
    args = parser.parse_args()
    violations, py_count, ts_count = run_checks(args.root.resolve())

    if violations:
        print("verify_invariants.py FAILED:")
        for item in violations:
            print(f"  - {item}")
        return 1

    print(
        f"verify_invariants.py PASSED ({py_count} backend .py files, {ts_count} frontend .ts/.tsx files checked)"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
