# Agent Note: Deterministic verification harness without LLM-as-judge

Status: implemented

## Problem

AI coding agents and LLM reviewers are prone to sycophancy, proxy verification ("it compiles"), and hallucinated safety assurances. In a stock auto-trading repository where a single bypass of `RiskManager`, a binary `float` rounding bug, or a naive timezone bug can lose real capital, relying on an LLM or agent to certify code correctness creates unacceptable operational risk.

## Decision

SignalLoom combines the `deepseek-harness` documentation/gate architecture with `cursor/plugins/pstack` verification discipline under a strict **zero LLM-as-judge** rule ([docs/verification.md](../../../../docs/verification.md), [G.8](../../../../docs/core-guidelines/general.md#g8), [G.9](../../../../docs/core-guidelines/general.md#g9)):

1. **Five-layer deterministic verification ladder:** Type/schema proofs (L1), static linters and AST invariant gates (L2), behavioral and rejection-path tests (L3), property-based / state-machine / formal verification (L4), and real-artifact / reproducible-number proofs (L5).
2. **Mechanical AST gate from Day 1 (`scripts/verify_invariants.py`):** Statically rejects direct `.submit_order()` / `.cancel_order()` calls outside `ExecutionEngine` (`B.1`), naive `datetime.now()` / `utcnow()` (`B.2`), `float` financial fields (`G.6`), and bare `# type: ignore` / `# noqa` / `@ts-ignore` / `eslint-disable` suppressions (`G.8`).
3. **Able-to-fail self-tests (`scripts/test_harness_gates.py`):** Proves every static gate actually fails on deliberate violations and passes on compliant code.
4. **CI enforcement:** `.github/workflows/ci.yml` runs `verify_docs.py`, `verify_invariants.py`, and `test_harness_gates.py` on every push and pull request targeting `develop` or `main`.

## Alternatives considered

- **LLM-based code review bots as the primary merge gate:** Rejected because LLM reviewers are non-deterministic, can be persuaded by plausible-sounding diffs, and cannot guarantee zero false negatives on financial invariants like `B.1` or `G.6`. LLMs remain useful for authoring code and market research, never as the verification authority.
- **Prose-only coding guidelines without executable AST checks:** Rejected because long `AGENTS.md` instructions decay over time and agents routinely overlook rules not enforced by a failing exit code.
- **Waiting until backend implementation finishes before adding static gates:** Rejected because retrofitting `Decimal`, UTC timestamps, and `RiskManager` boundaries after code accumulates is far costlier than enforcing them from the first commit.

## Consequences

- **Bought:** Every PR is gated by deterministic, repeatable static and test proofs with zero dependence on agent self-attestation; recurring review findings have a direct structural home in `scripts/verify_invariants.py`.
- **Cost:** Contributors must write scoped error codes with justifications instead of bare ignores, and must add rejection tests and self-tests alongside new invariants.
