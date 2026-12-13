# B: Backend

Rules for `backend/` Python services: trading engine, risk management, workflow runner, broker adapters, and FastAPI routes.

<a id="b1"></a>
## B.1: Route every order through RiskManager and ExecutionEngine, never directly to a BrokerAdapter

### Reason

Strategies, AI agents, and custom `CodeNode` scripts are untrusted with respect to capital safety. Bypassing `RiskManager` or `ExecutionEngine` skips Kill Switch enforcement, daily loss limits, idempotency protection, and audit logging.

### Example, bad

```python
class RsiBuyNode(WorkflowNode):
    async def run(self, ctx: NodeContext) -> NodeOutput:
        if ctx.inputs["rsi"] < 30:
            await ctx.broker.submit_order(order_req)  # bypasses RiskManager and audit log
```

### Example

```python
class RsiBuyNode(WorkflowNode):
    async def run(self, ctx: NodeContext) -> NodeOutput:
        if ctx.inputs["rsi"] < 30:
            return NodeOutput(intents=[OrderIntent(...)])  # evaluated by RiskManager -> ExecutionEngine
```

### Exception

Only `ExecutionEngine` (and opt-in paper-only broker smoke tests under `backend/tests/integration/`) may invoke `BrokerAdapter.submit_order` or `cancel_order`.

### Enforcement

Review and AST/grep check: flag any call to `.submit_order(` or `.cancel_order(` outside `backend/app/engine/execution.py` and `backend/tests/`.

<a id="b2"></a>
## B.2: Use timezone-aware UTC and IANA exchange timestamps, never naive datetimes

### Reason

SignalLoom operates across KRX (`Asia/Seoul`) and US markets (`America/New_York`, which shifts with Daylight Saving Time). Naive datetimes silently misalign bar timestamps, trigger schedules at the wrong hour across DST transitions, and corrupt backtest alignment.

### Example, bad

```python
now = datetime.now()  # depends on host OS timezone
us_open = datetime(2026, 12, 14, 23, 30)  # breaks during US summer time
```

### Example

```python
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

now_utc = datetime.now(timezone.utc)
ny_now = now_utc.astimezone(ZoneInfo("America/New_York"))
```

### Note

Persist all timestamps in UTC (ISO-8601 with `Z` or explicit offset). Convert to `Asia/Seoul` or `America/New_York` only for market-hours evaluation and user presentation.

### Enforcement

Ruff (`DTZ` rules) and review: reject `datetime.now()` without `tz`, `datetime.utcnow()`, and naive `datetime(...)` constructors in `backend/app/`.

<a id="b3"></a>
## B.3: Drive broker and workflow work with structured async lifecycles, not detached polling loops

### Reason

Detached `asyncio.create_task(while True: ...)` loops leak on shutdown, swallow exceptions silently, and race against Kill Switch activation or token refresh.

### Example, bad

```python
def start_quote_watcher(adapter: KISAdapter) -> None:
    asyncio.create_task(_poll_forever(adapter))  # unowned task; never cancelled cleanly
```

### Example

```python
class MarketFeedService:
    async def start(self) -> None:
        self._stop_event = asyncio.Event()
        self._task = asyncio.create_task(self._run(), name="market-feed")

    async def stop(self) -> None:
        self._stop_event.set()
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
```

### Note

Every background task in FastAPI must be owned by the application `lifespan` context (or an `asyncio.TaskGroup`) with explicit cancellation and error logging.

### Enforcement

Review: flag fire-and-forget `asyncio.create_task(...)` calls whose handle is discarded or lacks shutdown cleanup.

<a id="b4"></a>
## B.4: Register workflow nodes and broker adapters through registries instead of central dispatch branches

### Reason

A central `if/elif` dispatcher grows unboundedly, causes merge conflicts across unrelated nodes/brokers, and prevents clean plugin-style extensions.

### Example, bad

```python
def build_node(node_type: str, config: dict[str, Any]) -> WorkflowNode:
    if node_type == "rsi":
        return RsiNode(config)
    elif node_type == "llm_analyst":
        return LLMAnalystNode(config)
    raise ValueError(node_type)
```

### Example

```python
NODE_REGISTRY: dict[str, type[WorkflowNode]] = {}

def register_node(node_type: str) -> Callable[[type[T]], type[T]]:
    def decorator(cls: type[T]) -> type[T]:
        if node_type in NODE_REGISTRY:
            raise ValueError(f"Duplicate node type: {node_type}")
        NODE_REGISTRY[node_type] = cls
        return cls
    return decorator
```

### Enforcement

Review: flag new `if/elif` chains dispatching on `node.type` or `broker.kind` outside bootstrap registration modules.
