# G: General

Rules that apply across all Python, TypeScript, and documentation code in SignalLoom, plus the format rule for these guidelines.

<a id="g1"></a>
## G.1: Write every rule in the standard format

### Reason

A fixed layout places the rule statement, justification, examples, and enforcement mechanism in the same place every time. Stable IDs let code reviews and scripts cite a rule without quoting it.

### Example, bad

```md
## Use Decimal

Floats can cause rounding errors in stock prices so try to use Decimal when possible.
```

No ID, no imperative title, no concrete example, and no enforcement check.

### Example

```md
<a id="g8"></a>
## G.8: <One imperative sentence>

### Reason
### Example, bad
### Example
### Enforcement
```

### Note

A section file in `docs/core-guidelines/` other than `README.md` opens with `# <Letter>: <Name>` and one scope paragraph. Each rule begins with `<a id="<lowercased-id-without-dot>"></a>` followed by `## <Letter>.<n>: <Imperative title>`. Numbers increase monotonically and removed numbers are never reused. Required level-3 headings: `Reason`, `Enforcement`, and at least one of `Example, bad` or `Example`. Optional headings in order: `Alternative`, `Exception`, `Note`. Every rule must be indexed in [README.md](README.md).

### Enforcement

Automated gate: `python3 scripts/verify_docs.py` rejects rules missing required headings, anchors, or `README.md` index entries.

<a id="g2"></a>
## G.2: Add a gate with every new rule that a script can check

### Reason

Prose rules decay as agents and contributors change files under time pressure. Turning mechanically checkable invariants into scripts catches regressions before review.

### Example, bad

Adding a rule "All Markdown links must resolve" without adding a link checker to `scripts/verify_docs.py`.

### Example

Adding a rule in `docs/core-guidelines/` together with a corresponding AST, linter, or script check in `scripts/` (or Ruff/Mypy/ESLint config) in the same pull request.

### Exception

Semantic design rules that require human or architectural judgment (such as whether an abstraction leaks domain intent) are enforced in review and state `Review:` under `Enforcement`.

### Enforcement

Review: whenever a PR adds a new guideline rule, ask whether a Ruff, Mypy, ESLint, or `scripts/` check can enforce it automatically.

<a id="g3"></a>
## G.3: Store only state, and compute derived values with a function or method

### Reason

Storing both raw inputs and derived values (such as `avg_price`, `quantity`, and `market_value` or `unrealized_pnl`) creates silent divergence when one field updates without the others.

### Example, bad

```python
@dataclass
class Position:
    quantity: Decimal
    avg_cost: Decimal
    last_price: Decimal
    market_value: Decimal  # duplicated derived value
    unrealized_pnl: Decimal  # can go stale on price update
```

### Example

```python
@dataclass(frozen=True)
class Position:
    quantity: Decimal
    avg_cost: Decimal
    last_price: Decimal

    @property
    def market_value(self) -> Decimal:
        return self.quantity * self.last_price

    @property
    def unrealized_pnl(self) -> Decimal:
        return (self.last_price - self.avg_cost) * self.quantity
```

### Exception

Historical audit snapshots or persisted broker fill records may store broker-reported totals alongside inputs when reconciling against external statements; name such fields explicitly (for example, `broker_reported_total`).

### Enforcement

Review: flag mutable models or frontend store fields that cache values derivable from sibling fields without a documented audit or performance requirement.

<a id="g4"></a>
## G.4: Translate external broker and market data into domain types at the adapter boundary

### Reason

Brokers change response keys, status flags, and exchange codes (for example, KIS uses `NASD` for US orders and `NAS` for US quotes). Letting vendor codes leak into strategies or UI forces every caller to know vendor quirks and breaks multi-broker portability.

### Example, bad

```python
def is_us_market(ovrs_excg_cd: str) -> bool:
    return ovrs_excg_cd in {"NASD", "NAS", "NYSE", "NYS"}
```

### Example

```python
class Exchange(StrEnum):
    KRX = "KRX"
    NXT = "NXT"
    NASDAQ = "NASDAQ"
    NYSE = "NYSE"
    AMEX = "AMEX"

def is_us_market(exchange: Exchange) -> bool:
    return exchange in {Exchange.NASDAQ, Exchange.NYSE, Exchange.AMEX}
```

### Note

Vendor payload models (such as KIS `rt_cd`, `msg_cd`, `ovrs_excg_cd`) stay private inside `backend/app/brokers/<broker>/`. Outbound translation back to vendor codes happens at the same adapter boundary.

### Enforcement

Review: flag any vendor-specific field name, TR ID, or exchange code referenced outside `backend/app/brokers/<broker>/`.

<a id="g5"></a>
## G.5: Make invalid states unrepresentable

### Reason

Optional fields that are only valid in certain phases force every consumer to defensively check combinations and guess what missing values mean. Encoding invariants in discriminated unions turns runtime bugs into type errors.

### Example, bad

```python
@dataclass
class OrderIntent:
    order_type: Literal["market", "limit"]
    limit_price: Decimal | None = None  # limit order can omit price; market order can carry one
```

### Example

```python
@dataclass(frozen=True)
class MarketOrderSpec:
    kind: Literal["market"] = "market"

@dataclass(frozen=True)
class LimitOrderSpec:
    limit_price: Decimal
    kind: Literal["limit"] = "limit"

OrderSpec = MarketOrderSpec | LimitOrderSpec
```

### Enforcement

Review: flag types whose optional fields permit nonsensical order, risk, or lifecycle combinations, and parsers returning looser types than the constraints they validated.

<a id="g6"></a>
## G.6: Use Decimal for money, prices, quantities, and weights

### Reason

IEEE-754 binary `float` cannot represent decimal fractions like `0.1`, `0.00364`, or US stock cents accurately. Rounding drift corrupts tick-size checks, balance math, fee accounting, and order quantities.

### Example, bad

```python
order_notional = 19.99 * 3  # 59.970000000000006
fee = order_notional * 0.000036396
```

### Example

```python
from decimal import Decimal, ROUND_HALF_UP

order_notional = Decimal("19.99") * Decimal("3")
fee = (order_notional * Decimal("0.000036396")).quantize(
    Decimal("0.0001"), rounding=ROUND_HALF_UP
)
```

### Exception

Technical indicator libraries (NumPy/Pandas) or chart coordinates may use `float` strictly inside read-only analytical calculations; convert outputs back to `Decimal` before constructing any `OrderIntent`, position size, or accounting figure.

### Enforcement

`python3 scripts/verify_invariants.py` rejects `float` annotations on financial names, singular or plural, in every directory it lists as financial. In `backend/app/quant/` it allows `float` only in the computation files, and it rejects imports of `app.quant` from `workflow/`, `engine/`, `scheduler/`, `shadow/`, and `brokers/`. See [quant analysis](../subsystems/quant-analysis.md).

<a id="g7"></a>
## G.7: Do not implement broker-specific or strategy-specific branches inside core infrastructure

### Reason

Hardcoding `if broker == "kis"` or `if strategy == "ai_debate"` inside the scheduler, risk engine, or execution loop couples shared infrastructure to one implementation and makes adding a new broker or node fragile.

### Example, bad

```python
async def submit(broker: BrokerAdapter, order: ApprovedOrder) -> OrderResult:
    if broker.name == "kis" and order.symbol.exchange == Exchange.NASDAQ:
        # KIS-specific retry hack inside ExecutionEngine
        await asyncio.sleep(0.5)
    return await broker.submit_order(order)
```

### Example

```python
async def submit(broker: BrokerAdapter, order: ApprovedOrder) -> OrderResult:
    # KIS rate limiting and exchange mapping live inside KISAdapter.submit_order
    return await broker.submit_order(order)
```

### Enforcement

Review: flag broker names, TR IDs, or specific strategy names branched on inside `backend/app/engine/` or `backend/app/workflow/runner.py`.

<a id="g8"></a>
## G.8: Prove correctness with deterministic static checks and executable tests, never LLM or agent self-attestation

### Reason

LLMs and coding agents exhibit sycophancy, miss edge cases on visual inspection, and can hallucinate pass claims. Financial software must never depend on an agent saying "I reviewed it and it looks safe"; only reproducible static analyzers, type checkers, AST gates, and executable tests establish proof.

### Example, bad

```md
PR Verification:
- Asked an LLM reviewer to inspect the RiskManager diff; confirmed no issues.
- File compiles locally.
```

No deterministic check executed, no rejection case tested, and no reproducible artifact produced.

### Example

```sh
python3 scripts/verify_docs.py
python3 scripts/verify_invariants.py
python3 scripts/test_harness_gates.py
uv run mypy --strict app && uv run ruff check . && uv run pytest
```

Every invariant is verified by deterministic, re-runnable tools and tests whose failure blocks merge.

### Note

See [docs/verification.md](../verification.md) for the five-layer deterministic verification ladder, anti-gaming rules, and "able to fail" standard.

### Enforcement

CI and review: reject PRs that rely on LLM review summaries without passing static/test gates, or that weaken assertions or add bare `# type: ignore` / `# noqa` suppressions (`scripts/verify_invariants.py`).

<a id="g9"></a>
## G.9: Test observable behavior and rejection paths, not internal implementation details

### Reason

Tests pinned to private helper calls or mock call counts break during harmless refactors while still passing when real user-facing behavior breaks. Conversely, tests that only check the happy path leave risk guards and validators unproven.

### Example, bad

```python
def test_submit_calls_helper(mocker):
    spy = mocker.spy(engine, "_format_kis_payload")
    engine.execute(order)
    spy.assert_called_once()  # proves nothing about actual order safety or broker request
```

### Example

```python
async def test_risk_manager_rejects_order_when_kill_switch_active(fake_broker):
    await risk_store.set_kill_switch(active=True)
    result = await execution_service.handle_intent(valid_buy_intent)
    assert result.status == OrderStatus.REJECTED
    assert fake_broker.submitted_orders == []
```

Driving the public interface and asserting observable state and external side effects catches behavioral regressions while surviving internal refactors.

### Note

Pair every positive path with a negative rejection test (invalid state, Kill Switch active, limit exceeded, duplicate `idempotency_key`). Verify every new gate or critical test fails when its guard is broken ("able to fail").

### Enforcement

Review: flag tests that assert private method calls, compute expected values using the code under test, or omit rejection tests for new guards and validators.
