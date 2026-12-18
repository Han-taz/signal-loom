# Agent Note: Market Radar morning briefing and cross-market opportunity scanner

Status: implemented

## Problem

Retail KR/US investors opening SignalLoom face a cold-start problem: the dashboard shows held positions and orders, and Studio requires picking a stock and strategy manually, but nothing proactively surfaces overnight US bellwether spillovers into Korean equities or screens the curated KR/US catalog for beginner-understandable technical opportunities under strict broker rate limits.

## Decision

Implement **Market Radar** as an isolated, deterministic scanning, briefing, and UI subsystem with zero direct order submission paths (`B.1`, `B.2`, `B.3`, `G.6`, `F.2`, `F.3`):

- **Pure `Decimal` technical scorer (`backend/app/radar/scoring.py`):** Reuses canonical indicator functions from `backend/app/workflow/nodes.py` (`RSI(14) <= 35`, `drawdown_pct(20) <= -7%`, `close > Donchian high(20)`, `Bollinger %B(20) <= 0.20`, `disparity_pct(20) <= -5%`, and `MACD(12/26/9)` zero-line bullish turn). Skips symbols with fewer than 21 bars, applies a `-30` staleness penalty when the latest bar exceeds 3 exchange trading days, ranks ties deterministically by `(-score, popular_rank, symbol.canonical, signal_kind)`, and persists content-addressed `EvidenceSnapshot` records (`source_kind="radar_scan"`) in the shared `evidence_snapshots` table.
- **Deterministic US→KR spillover evaluator (`backend/app/radar/spillover.py`):** Maintains a frozen bellwether map (`NVDA`/`SOXX`/`MU` -> `000660`/`005930`/`042700`, `TSLA` -> `373220`/`006400`, `LMT` -> `012450`/`064350`, `CEG`/`VST` -> `267260`/`034020`, `AAPL` -> `005930`/`066570`) and emits spillover signals only when `abs(r_1d) >= 3%` and the US bar timestamp is strictly newer than the latest KR bar timestamp.
- **Two-tier cache-first service & DST-aware briefing scheduler (`backend/app/radar/service.py`):** Persists `radar_scans`, `radar_signals`, and `radar_briefing_deliveries` in SQLite via `ensure_radar_schema(store)`. Reuses `LiveBrokerMarketDataProvider.get_daily_bars(..., limit=60)` under a single-flight `asyncio.Lock` with cooperative paper-mode pacing and fail-soft rate-limit cooldown that scores cached SQLite bars instead of failing the scan. Delivers deduplicated pre-market briefings at 08:30 KST (`Asia/Seoul`) and 08:30 ET (`America/New_York`, DST-aware via `ZoneInfo`) through `Notifier.send()`, and cancels any active background scan cleanly on `stop()`.
- **Standalone API router (`backend/app/api/radar_routes.py`):** Exposes `GET /api/v1/radar/briefing`, `GET /api/v1/radar/evidence/{evidence_hash}`, `POST /api/v1/radar/scan` (202 Accepted with duplicate-click coalescing), and `POST /api/v1/radar/briefing/send-test` without mutating shared entrypoints.
- **Astryx & semantic-token UI (`frontend/src/components/radar/`):** Provides `RadarBriefingStrip` (Top-3 distinct cards, bellwether ribbon, freshness badge, quiet-market state, 1-click `/studio?exchange=...&ticker=...&technique=...` handoff) and `RadarDrawer` (Astryx `Drawer` + `SegmentedControl`, signal filter chips, expandable `EvidenceSnapshot` tables, and a Kill-Switch fail-closed 1-share practice order panel submitting through standard `OrderIntent` APIs).

## Alternatives considered

- **Call an LLM to summarize raw price series and pick daily stock ideas:** Rejected because LLM-generated signals are non-deterministic, violate exact `Decimal` auditability, and risk hallucinating thresholds or tickers. Deterministic indicator scoring with content-addressed `EvidenceSnapshot` records gives reproducible proof for every card.
- **Fetch all 140+ catalog symbols synchronously on `GET /api/v1/radar/briefing`:** Rejected because KIS paper mode enforces 2 TPS throttling; synchronous fan-out would cause HTTP timeouts and 429 cascades. Reading briefings purely from SQLite while running single-flight background scans with rate-limit cooldown keeps dashboard reads sub-millisecond.
- **Submit 1-share practice orders directly from a custom radar order endpoint:** Rejected because it would bypass or duplicate `RiskManager` -> `ExecutionEngine` (`B.1`). Reusing `/api/v1/orders/intents` with a Kill-Switch fail-closed UI guard guarantees identical risk enforcement and idempotency.

## Consequences

- `GET /api/v1/radar/briefing` never blocks on broker network calls and remains responsive even under KIS rate-limit cooldowns.
- Every Market Radar signal carries a verifiable SHA-256 `evidence_hash` inspectable via `/api/v1/radar/evidence/{evidence_hash}` and compatible with the shared P0 `EvidenceSnapshot` schema.
- Wave 3 integration only needs to mount `radar_routes.router`, attach `MarketRadarService` to app lifespan/scheduler ticks, and render `RadarBriefingStrip` + `RadarDrawer` inside the dashboard.
