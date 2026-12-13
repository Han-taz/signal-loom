# P: Prompt

Rules for LLM system prompts, structured agent outputs, and tool descriptions used by SignalLoom AI workflow nodes.

<a id="p1"></a>
## P.1: Require AI agents to emit structured analytical schemas, never executable order payloads

### Reason

LLMs hallucinate tickers, invert buy/sell quantities, and suffer prompt injection from untrusted market news. Separating AI reasoning (`Signal`) from deterministic position sizing and risk gating prevents model errors from directly moving money.

### Example, bad

```python
# Prompting an LLM to output raw KIS API order parameters directly
prompt = "Return JSON with tr_id, pdno, ord_qty, ord_unpr to execute now."
```

### Example

```python
class AgentSignal(BaseModel):
    symbol: Symbol
    stance: Literal["bullish", "bearish", "neutral"]
    confidence: Decimal = Field(ge=Decimal("0"), le=Decimal("1"))
    target_weight: Decimal | None = Field(default=None, ge=Decimal("0"), le=Decimal("1"))
    rationale: str
    risk_flags: list[str]
```

### Note

Downstream deterministic nodes (`position_sizer` + `risk_gate`) translate `AgentSignal` into an `OrderIntent` only if confidence, exposure, and risk rules pass. Persist both the prompt inputs and raw `AgentSignal` in the audit trail.

### Enforcement

Review: reject any AI node or LLM tool that directly invokes `BrokerAdapter` or outputs raw broker order parameters.

<a id="p2"></a>
## P.2: Describe each agent tool in its tool schema description, not in a duplicated system prompt section

### Reason

Keeping a tool's usage rules inside its tool schema keeps the description synchronized when tools are added, removed, or filtered per workflow node, and avoids stale instructions lingering in a system prompt.

### Example, bad

```python
SYSTEM_PROMPT = "Use get_ohlcv with exchange='KRX' and limit<=200..."
tool = Tool(name="get_ohlcv", description="Fetch candles.")
```

### Example

```python
tool = Tool(
    name="get_ohlcv",
    description="Fetch OHLCV candles for a canonical Symbol (e.g., KRX:005930, NASDAQ:AAPL). Max 200 bars per call.",
)
```

### Exception

Cross-tool workflow rules (such as "compare technical indicators and recent news before forming a stance") belong in the agent node's system prompt because no single tool owns that coordination rule.

### Enforcement

Review: flag single-tool parameter or constraint instructions duplicated inside system prompts when the tool schema already carries them.
