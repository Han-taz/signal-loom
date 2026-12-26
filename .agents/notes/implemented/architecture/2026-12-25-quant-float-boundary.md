# Agent Note: Quant statistics behind a float boundary

Status: implemented

## Problem

Sharpe ratios, bootstraps and normal quantiles need `float`, while G.6 forbids it for anything that can reach an order. Pydantic also converts a `float` into a `Decimal` silently, so a type annotation alone does not hold the line.

## Decision

`backend/app/quant/` holds pure statistics. Four computation files may use `float`, `to_stat()` is the exit, and wire models use strict `Decimal`. `scripts/verify_invariants.py` rejects `float` elsewhere in the package and rejects `app.quant` imports from order code. Formula conditions do produce orders, so `workflow/formula.py` evaluates in `Decimal` and does not use `app.quant`.

Trust tests return separate verdicts, and the shared base model refuses a `pass` when the record fails the sample check.

## Alternatives considered

- **NumPy or SciPy.** Rejected: 2,000 bootstraps of 2,500 returns take about half a second in the standard library, and the dependency buys nothing else. The tests hold values computed once with NumPy, SciPy and pandas.
- **Statistics in `Decimal`.** Rejected: inputs are estimates with a few meaningful digits, and logarithms and normal quantiles would need hand-written code.
- **One combined trust score.** Rejected: it hides which test failed.
- **Python `eval` with a restricted namespace for formulas.** Rejected: it is not a safe sandbox, and it cannot report types, warm-up or look-ahead.

## Consequences

- Code that emits an `OrderIntent` cannot read these statistics. A volatility-based sizer needs its own `Decimal` calculation.
- Verdict cut-offs are policy constants in `cutoffs.py`. Changing one changes what users see as a pass.
