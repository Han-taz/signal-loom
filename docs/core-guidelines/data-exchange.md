# D: Data exchange

Rules for HTTP APIs, WebSocket frames, persisted workflow JSON, and broker payloads.

<a id="d1"></a>
## D.1: Validate every external wire payload at the boundary with Pydantic v2 or Zod

### Reason

Broker responses, LLM JSON outputs, and frontend workflow payloads can omit fields, return strings where numbers are expected, or change shape across updates. Validating immediately at the boundary turns ambiguous runtime crashes into explicit, logged boundary errors.

### Example, bad

```python
price = Decimal(raw_json["output"]["stck_prpr"])  # raw dict indexing scattered in business logic
```

### Example

```python
class KisDomesticQuotePayload(BaseModel):
    stck_prpr: Decimal
    acml_vol: int

payload = KisDomesticQuotePayload.model_validate(raw_json["output"])
```

### Note

Serialize `Decimal` fields as JSON strings across the FastAPI <-> Next.js boundary to avoid IEEE-754 precision loss in JavaScript `JSON.parse`.

### Enforcement

Review: flag unvalidated `dict[str, Any]` indexing of external HTTP, WebSocket, or LLM responses outside dedicated parser/schema modules.

<a id="d2"></a>
## D.2: Version persisted workflow graphs and order records explicitly

### Reason

Visual node graphs and audit trails outlive code deployments. Without an explicit `schema_version`, adding or renaming node fields silently misinterprets saved strategies or corrupts historical run replays.

### Example, bad

```json
{
  "nodes": [{ "id": "n1", "type": "rsi", "period": 14 }],
  "edges": []
}
```

### Example

```json
{
  "schema_version": 1,
  "nodes": [{ "id": "n1", "type": "indicator.rsi", "config": { "period": 14 } }],
  "edges": []
}
```

### Note

Use strict schema parsing (`extra="forbid"` on workflow node configs) so typos in saved JSON fail fast at load time rather than falling back to unintended defaults.

### Enforcement

Review and unit tests: verify `WorkflowGraph` rejects missing or unknown `schema_version` and unknown node config keys.
