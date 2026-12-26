import { vi } from "vitest";

import type { RiskLimitsResponse } from "@/lib/risk-schemas";
import type { MacroEvent, SleepModeStatusResponse } from "@/lib/sleep-schemas";
import type { StrategySchedule } from "@/lib/workflow-schemas";
import { fakeClient, NOW, type Handler } from "@/test/fake-server";

export const LIMITS: RiskLimitsResponse = {
  mode: "paper",
  active: { max_order_notional_krw: "1000000", max_order_notional_usd: "1000", max_symbol_weight: "0.20", max_daily_loss_pct: "0.03", max_drawdown_pct: "0.10", enforce_market_hours: true, allowed_symbols: [], blocked_symbols: [] },
  defaults: { max_order_notional_krw: "1000000", max_order_notional_usd: "1000", max_symbol_weight: "0.20", max_daily_loss_pct: "0.03", max_drawdown_pct: "0.10", enforce_market_hours: true, allowed_symbols: [], blocked_symbols: [] },
  hard_bounds: { mode: "paper", max_order_notional_krw_ceiling: "50000000", max_order_notional_usd_ceiling: "50000", max_symbol_weight_ceiling: "1.00", max_daily_loss_pct_ceiling: "0.20", max_drawdown_pct_ceiling: "0.50", market_hours_locked_true: false },
  has_override: false, updated_at_utc: null, audit_history: [],
};

export function schedule(patch: Partial<StrategySchedule> = {}): StrategySchedule {
  return { schedule_id: "s1", workflow_id: "w1", name: "아침 연습", enabled: true, interval_seconds: 300, market_hours_only: true, execution_policy: "AUTO",
    effective_execution_policy: "AUTO", last_run_at_utc: null, last_status: null, last_error: null, created_at_utc: NOW, updated_at_utc: NOW, ...patch };
}

export const CALENDAR = {
  markets: [
    { market: "kr", is_open: false, holiday_name: "성탄절", session_opens_at_utc: "2026-12-28T00:00:00Z", session_closes_at_utc: "2026-12-28T06:30:00Z" },
    { market: "us", is_open: true, holiday_name: null, session_opens_at_utc: "2026-12-24T14:30:00Z", session_closes_at_utc: "2026-12-24T21:00:00Z" },
  ],
  calendar_status: "ok", valid_until: "2027-12-31",
};

export const MACRO_EVENT: MacroEvent = { event_id: "builtin-fomc", kind: "FOMC", title: "FOMC Rate Decision", scheduled_at_utc: "2027-01-27T19:00:00Z", pre_minutes: 30, post_minutes: 60, enabled: true, source: "builtin" };

export function nightGuard(enabled = false, patch: Partial<SleepModeStatusResponse["status"]> = {}): SleepModeStatusResponse {
  return {
    config: { enabled, schedule_mode: "us_market_auto", start_kst: "23:00", end_kst: "06:30", target_markets: "us_only", action_policy: "cap_size", buy_size_multiplier: "0.50", macro_blackout_enabled: true, digest_hour_kst: 7, digest_minute_kst: 30, updated_at_utc: NOW },
    status: { now_utc: NOW, now_kst_iso: "2026-12-18T10:00:00+09:00", now_ny_iso: "2026-12-17T20:00:00-05:00", is_sleep_window_active: false, window_reason: "", active_blackout_event: null,
      effective_state: enabled ? "armed" : "off", calendar_health: "ok", calendar_version: "v1", calendar_coverage_end_utc: null, next_macro_events: [], ...patch },
    events: [MACRO_EVENT],
  };
}

/** Part of an account history: a session has opened today, so the balance itself has the result. */
export const SESSION_TODAY = { date: new Date().toLocaleDateString("sv-SE"), is_today: true, change: null, change_pct: null };

const DEFAULTS: Record<string, unknown> = {
  "/risk/limits": LIMITS,
  "/watches": { watches: [], active_count: 0, active_limit: 20 },
  "/owner-notices?limit=500": { notices: [], changed_strategies: [], not_protected: [] },
  "/market/calendar": CALENDAR,
  "/risk/sleep-mode": nightGuard(),
  "/agent/search": { connected: false, active_provider: null, providers: [] },
};

/** A healthy server for whole screens. Calls that do not go through the client reach it too. */
export function screenServer(handle: Handler = () => undefined) {
  const server = fakeClient(async (path, init) => {
    const answer = await handle(path, init);
    if (answer !== undefined || (init?.method ?? "GET") !== "GET") return answer;
    if (path.startsWith("/account/history")) return { currency: path.endsWith("USD") ? "USD" : "KRW", started_on: null, points: [], missing_dates: [], last_session: SESSION_TODAY };
    if (path.startsWith("/radar/briefing")) return { generated_at_utc: NOW };
    if (path === "/risk/sleep-mode/digest/latest") return new Response("null", { headers: { "content-type": "application/json" } });
    return DEFAULTS[path];
  });
  vi.stubGlobal("fetch", server.fetchImpl);
  return server;
}
