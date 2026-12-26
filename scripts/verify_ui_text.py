#!/usr/bin/env python3
"""Fails when a raw code of the backend could reach the Korean UI.

The backend answers with codes such as `history_not_loaded`. The frontend has one table per kind of
code that holds the sentence. This gate reads the codes from the Python AST and checks that each one
has a sentence, and that no component prints a failure or a map key as it came:

1. API error codes            -> ERROR_TEXT in lib/plain-error.ts
2. Refusal codes of an order  -> REASONS in lib/risk-reason.ts
3. FormulaErrorCode           -> FORMULA_ERRORS in lib/formula-errors.ts
4. ScheduleRunStatus          -> runStates (ko and en) in design-system/i18n.tsx
5. ReasonCode                 -> ReasonCodeSchema in lib/receipt-schemas.ts
6. The title and message of an AlertEvent are Korean, because the phone shows them as they are
7. Codes of `StrategySchedule.notices` -> NOTICE_CODES in components/today/attention.ts, so that no
   stop that is off goes unnoticed
8. `error.message` or `String(error)` in a component, and `LABELS[code] ?? code` anywhere
"""

from __future__ import annotations

import argparse
import ast
import re
import sys
from collections.abc import Iterator
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
APP = Path("backend/app")
SRC = Path("frontend/src")

ERROR_CALLS = {"QuantRequestError", "OrderResolutionError"}
# Codes that go back to the language model or to the graph validator, which sends its own Korean text.
NOT_SHOWN = ("copilot", "workflow", "llm")
REFUSAL_FILES = ("engine/risk.py", "engine/execution.py", "engine/sleep_mode.py", "backtest/broker.py", "scheduler/ownership.py")
REFUSALS = {"RiskRejectedError", "SaleWaitsError"}
CODE = re.compile(r"^([a-z]+(?:_[a-z0-9]+)+)(?::.*)?$", re.S)
RAW_FAILURE = re.compile(
    r"instanceof (?:Error|ApiRequestError) \? \w+\.message|String\((?:error|cause|failure|reason|err)\)"
)
RAW_FALLBACK = re.compile(r"\[([\w.!]+)\] \?\? \1(?![\w.\[(])")


def python_files(root: Path) -> Iterator[tuple[str, ast.Module]]:
    base = root / APP
    for path in sorted(base.rglob("*.py")):
        yield path.relative_to(base).as_posix(), ast.parse(path.read_text(encoding="utf-8"))


def leading_text(node: ast.AST | None) -> str:
    """The constant start of a string: `f"symbol_blocked:{key}"` gives `symbol_blocked:`."""
    if isinstance(node, ast.JoinedStr) and node.values:
        node = node.values[0]
    if isinstance(node, ast.BoolOp):
        return leading_text(node.values[-1])
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else ""


def code_of(node: ast.AST | None) -> str | None:
    match = CODE.match(leading_text(node))
    return match.group(1) if match else None


def each(nodes: Iterator[ast.AST | None]) -> Iterator[ast.AST | None]:
    """Both sides of `"one" if x else "other"`."""
    for node in nodes:
        yield from each(iter((node.body, node.orelse))) if isinstance(node, ast.IfExp) else (node,)


def call_name(node: ast.Call) -> str:
    return node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", "")


def error_codes(tree: ast.Module) -> Iterator[ast.AST | None]:
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef):
            for item in node.body:
                targets = item.targets if isinstance(item, ast.Assign) else [item.target] if isinstance(item, ast.AnnAssign) else []
                if any(isinstance(t, ast.Name) and t.id == "code" for t in targets):
                    yield item.value  # type: ignore[union-attr]
        elif isinstance(node, ast.Dict):
            yield from (v for k, v in zip(node.keys, node.values, strict=True) if leading_text(k) == "code")
        elif isinstance(node, ast.Call):
            if call_name(node) in ERROR_CALLS and node.args:
                yield node.args[0]
            yield from (k.value for k in node.keywords if k.arg == "code")


def refusal_codes(tree: ast.Module) -> Iterator[ast.AST | None]:
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        keywords = {k.arg: k.value for k in node.keywords}
        name = call_name(node)
        if name == "append" and getattr(getattr(node.func, "value", None), "id", "") == "reasons":
            yield from node.args
        elif name in REFUSALS and node.args and isinstance(node.args[0], ast.List):
            yield from node.args[0].elts
        elif name == "SleepGuardDecision" and leading_text(keywords.get("action")) == "block":
            yield keywords.get("reason_detail")
        yield keywords.get("rejection_reason")


def english_alerts(tree: ast.Module) -> Iterator[int]:
    """Lines of alerts whose title or message is written in English."""
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or call_name(node) != "AlertEvent":
            continue
        for keyword in node.keywords:
            if keyword.arg not in ("title", "message"):
                continue
            literal = keyword.value.values if isinstance(keyword.value, ast.JoinedStr) else [keyword.value]
            text = "".join(leading_text(part) for part in literal)
            if re.search(r"[A-Za-z]{3}", text) and not re.search(r"[가-힣]", text):
                yield keyword.value.lineno


def enum_values(tree: ast.Module, name: str) -> list[str]:
    """Members of a StrEnum, or of `Name = Literal[...]`."""
    for node in tree.body:
        if isinstance(node, ast.ClassDef) and node.name == name:
            return [leading_text(i.value) for i in node.body if isinstance(i, ast.Assign)]
        if isinstance(node, ast.Assign) and any(getattr(t, "id", "") == name for t in node.targets):
            return [leading_text(n) for n in ast.walk(node.value) if isinstance(n, ast.Constant)]
    return []


def read(root: Path, name: str) -> str:
    path = root / SRC / name
    return path.read_text(encoding="utf-8") if path.exists() else ""


def body_of(source: str, start: str, end: str) -> str:
    _, found, rest = source.partition(start)
    return rest.partition(end)[0] if found else ""


def named_codes(tree: ast.Module) -> dict[str, str]:
    """Module constants such as `NOT_AT_BROKER = "not_listed_by_broker"`."""
    return {
        node.targets[0].id: code
        for node in tree.body
        if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name) and (code := code_of(node.value))
    }


def notice_constants(tree: ast.Module) -> Iterator[str]:
    """Names in `f"{SALE_WAITS}:{symbol}"`, the form of a notice."""
    for node in ast.walk(tree):
        if isinstance(node, ast.JoinedStr) and len(node.values) > 2:
            first, colon, *_ = node.values
            if isinstance(first, ast.FormattedValue) and isinstance(first.value, ast.Name) and leading_text(colon) == ":":
                yield first.value.id


def compared_reasons(tree: ast.Module) -> Iterator[str]:
    """Names in `order.rejection_reason == NAME`."""
    for node in ast.walk(tree):
        if isinstance(node, ast.Compare) and getattr(node.left, "attr", "") == "rejection_reason":
            yield from (c.id for c in node.comparators if isinstance(c, ast.Name))


def missing(kind: str, codes: dict[str, str], table: str, home: str) -> list[str]:
    known = set(re.findall(r"[\"']?(\w+)[\"']?\s*:|\[\"(\w+)\",|^\s*\"(\w+)\",", table, re.M))
    words = {word for group in known for word in group if word}
    return [
        f"{where}: {kind} `{code}` has no sentence in {home}"
        for code, where in sorted(codes.items())
        if code not in words
    ]


def run_checks(root: Path) -> list[str]:
    errors: dict[str, str] = {}
    refusals: dict[str, str] = {}
    formula: dict[str, str] = {}
    statuses: dict[str, str] = {}
    reasons: dict[str, str] = {}
    notices: dict[str, str] = {}
    alerts: list[str] = []
    trees = list(python_files(root))
    constants = {name: code for _, tree in trees for name, code in named_codes(tree).items()}
    for rel, tree in trees:
        where = f"{APP}/{rel}"
        if not rel.startswith(NOT_SHOWN):
            errors |= {c: where for c in map(code_of, each(error_codes(tree))) if c}
        if rel in REFUSAL_FILES:
            refusals |= {c: where for c in map(code_of, each(refusal_codes(tree))) if c}
        # A stored reason is often a constant, which some module compares with the record.
        refusals |= {constants[n]: where for n in compared_reasons(tree) if n in constants}
        alerts += [f"{where}:{line}: an alert is written in English" for line in english_alerts(tree)]
        notices |= {constants[n]: where for n in notice_constants(tree) if n in constants}
        formula |= dict.fromkeys(enum_values(tree, "FormulaErrorCode"), where)
        statuses |= dict.fromkeys(enum_values(tree, "ScheduleRunStatus"), where)
        # UNKNOWN is never stored or sent.
        reasons |= {c: where for c in enum_values(tree, "ReasonCode") if c != "UNKNOWN"}

    i18n = read(root, "design-system/i18n.tsx")
    ko, _, en = i18n.rpartition("runStates: {")
    found = [
        *alerts,
        *missing("error code", errors, body_of(read(root, "lib/plain-error.ts"), "ERROR_TEXT", "\n};"), "ERROR_TEXT (lib/plain-error.ts)"),
        *missing("refusal", refusals, body_of(read(root, "lib/risk-reason.ts"), "const REASONS", "\n]);"), "REASONS (lib/risk-reason.ts)"),
        *missing("formula error", formula, read(root, "lib/formula-errors.ts"), "FORMULA_ERRORS (lib/formula-errors.ts)"),
        *missing("run status", statuses, body_of(ko, "runStates: {", "}"), "the Korean runStates (design-system/i18n.tsx)"),
        *missing("run status", statuses, en.partition("}")[0], "the English runStates (design-system/i18n.tsx)"),
        *missing("reason code", reasons, body_of(read(root, "lib/receipt-schemas.ts"), "ReasonCodeSchema", "])"), "ReasonCodeSchema (lib/receipt-schemas.ts)"),
        *missing("notice", notices, body_of(read(root, "components/today/attention.ts"), "const NOTICE_CODES", "\n};"), "NOTICE_CODES (components/today/attention.ts)"),
    ]
    for path in sorted((root / SRC).rglob("*.ts*")):
        rel = path.relative_to(root).as_posix()
        if ".test." in path.name or "/src/test/" in rel:
            continue
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if rel.startswith(f"{SRC}/components/") and RAW_FAILURE.search(line):
                found.append(f"{rel}:{number}: a raw error message is shown. Use describeFailure(error)")
            if RAW_FALLBACK.search(line):
                found.append(f"{rel}:{number}: an unknown code falls back to itself. Give it a sentence")
    return found


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    found = run_checks(parser.parse_args().root)
    for line in found:
        print(line, file=sys.stderr)
    print(f"verify_ui_text: {'FAIL' if found else 'OK'} ({len(found)} problems)")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
