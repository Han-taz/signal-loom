# Deterministic Verification Policy

Verification in SignalLoom is **machine-provable, reproducible, and deterministic**. LLM or agent self-attestation ("looks good", "I checked the logic", "verified by reading") is never accepted as proof of correctness.

This policy combines `deepseek-harness` mechanical gates with `pstack` verification discipline (*Prove It Works*, *Encode Lessons in Structure*, *Test Behavior Not Implementation*, *Able to Fail*, and *Explain the Number*).

## Core rule: zero LLM-as-judge for correctness

Agents generate code, hypotheses, and documentation, but **agents do not certify their own work**. Every claim that code is safe, type-sound, spec-compliant, or financially accurate must be backed by a deterministic artifact:

- A passing static analyzer, type checker, or AST invariant script.
- A passing automated test suite that exercises real public interfaces and proves invalid/unsafe inputs fail closed.
- A reproducible command output, diff, or persisted state artifact that a human or CI runner can re-execute identically.

## The five-layer verification ladder

Every change must pass all applicable deterministic layers from bottom to top:

| Layer | Mechanism | What it proves | Tools / Gates |
|---|---|---|---|
| **L1. Type & Schema Proofs** | Compile-time & boundary invariants | Invalid order states, missing fields, and loose types fail before runtime | `mypy --strict`, `tsc --noEmit --strict`, Pydantic v2 (`extra="forbid"`), Zod |
| **L2. Static & AST Gates** | Automated source inspection | Non-negotiable conventions (`B.1`, `B.2`, `G.6`, doc links, `G.1` format) hold across the entire repo | `ruff`, `eslint`, `scripts/verify_docs.py`, `scripts/verify_invariants.py`, `scripts/verify_ui_text.py` |
| **L3. Behavioral & Rejection Tests** | Public-interface unit & contract tests | Observable outputs, broker fixture translations, idempotency, and risk rejections work ([G.9](core-guidelines/general.md#g9)) | `pytest`, `respx` fixtures, Vitest, Playwright |
| **L4. Property & State-Machine Verification** | Exhaustive / generated-input invariant proofs | Conservation of cash/positions, exact `Decimal` math, order state machine transitions, and Kill Switch concurrency invariants hold across edge cases | `Hypothesis` stateful/property tests; TLA+ model checking for order/Kill Switch races |
| **L5. Real Artifact & Number Proofs** | Scripted execution against the real app/data | Features work end-to-end and performance/backtest numbers reflect real execution with explicit fees, taxes, seeds, and limits | Scripted E2E / paper smoke harness, deterministic backtest CLI |

## Non-negotiable proof standards

1. **Able to fail (no tautological checks).** A gate or test that has never been observed failing proves nothing. Every new invariant script or high-risk guard must be tested against a deliberate broken input or mutation to confirm it actually rejects the defect.
2. **Encode lessons in structure, not prose.** Whenever a bug recurs or a review catches the same mistake twice, convert the rule into a linter rule, type constraint, AST check in `scripts/verify_invariants.py`, or regression test rather than adding more prose instructions.
3. **Explain every reported number.** Backtest returns, Sharpe ratios, win rates, latencies, and TPS metrics must record the exact command, dataset/date range, fee/tax/slippage model, and limiting bottleneck. Unreproducible numbers are invalid.
4. **No silent gate weakening (anti-gaming).** Agents and contributors must never:
   - Weaken, delete, or skip assertions to make a failing test pass.
   - Add bare `# type: ignore`, `# noqa`, `@ts-ignore`, or `eslint-disable` comments without a specific rule code and written justification.
   - Mutate evaluation fixtures, fee models, or risk thresholds to fabricate better results.
   - Substitute proxies ("it compiles", "diff looks right", "agent reviewed it") for executing the actual verification command.

## Separation of AI roles vs. verification authority

- **Allowed for LLMs / AI agents:** Market research, drafting code, proposing strategies, writing tests, explaining diffs, and generating candidate `AgentSignal` values inside workflows ([P.1](core-guidelines/prompt.md#p1)).
- **Forbidden for LLMs / AI agents:** Acting as the final verifier of code correctness, approving risk bypasses, or substituting prose confidence for deterministic static/test gates.
