import { SignalLoomApiClient } from "@/lib/api";
import type { OrderIntentRequest, OrderRecord } from "@/lib/schemas";
import { STRATEGY_PRESETS } from "@/lib/workflow-graph";

export const NOW = "2026-12-18T01:00:00Z";

export function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
}

export const ACCOUNT = {
  balances: {
    KRW: { currency: "KRW", cash_available: "3000000", total_equity: "3700000", daily_pnl: "0", peak_equity: "4000000", as_of_utc: NOW },
    USD: { currency: "USD", cash_available: "1500.00", total_equity: "1920.00", daily_pnl: "0", peak_equity: "1920.00", as_of_utc: NOW },
  },
  positions: [
    { symbol: { exchange: "NASDAQ", ticker: "AAPL" }, quantity: "2", avg_cost: "190.00", last_price: "210.00", currency: "USD" },
    { symbol: { exchange: "KRX", ticker: "005930" }, quantity: "10", avg_cost: "80000", last_price: "72000", currency: "KRW" },
  ],
};

export function status(patch: { mode?: string; halted?: boolean; at?: string; reason?: string } = {}) {
  return {
    trading_mode: patch.mode ?? "paper", broker: "kis",
    kill_switch: { active: patch.halted ?? false, reason: patch.reason ?? "", updated_at_utc: patch.at ?? NOW },
  };
}

export function orderFor(intent: OrderIntentRequest, patch: Partial<OrderRecord> = {}): OrderRecord {
  return {
    idempotency_key: `key-of-${intent.run_id}`.padEnd(16, "0"),
    strategy_id: intent.strategy_id, run_id: intent.run_id, symbol: intent.symbol, side: intent.side, quantity: intent.quantity,
    order_kind: intent.spec.kind, limit_price: intent.spec.kind === "limit" ? intent.spec.limit_price : null,
    status: "submitted", broker_order_id: "KIS-1", filled_qty: "0", avg_fill_price: null, rejection_reason: null,
    rationale: intent.rationale, created_at_utc: NOW, updated_at_utc: NOW, ...patch,
  };
}

const CATALOG = [
  ["KRX", "005930", "삼성전자", "Samsung Electronics", "stock"],
  ["KRX", "069500", "KODEX 200", "KODEX 200", "etf"],
  ["NASDAQ", "AAPL", "애플", "Apple", "stock"],
  ["NASDAQ", "MSFT", "마이크로소프트", "Microsoft", "stock"],
] as const;

export function searchSymbols(url: string) {
  const query = (new URL(url, "http://test").searchParams.get("q") ?? "").toLowerCase();
  const items = CATALOG.filter((row) => row.some((field) => field.toLowerCase().includes(query)))
    .map(([exchange, ticker, name_ko, name_en, asset_type]) => ({
      symbol: { exchange, ticker }, name_ko, name_en, sector_ko: "", sector_en: "", asset_type, source: "catalog", reason: "",
    }));
  return { query, items, total: items.length, offset: 0, has_more: false, ai_used: false };
}

/** Daily bars for a preset's symbols. Test input, never shown in the product. */
export function presetBars(url: string) {
  const match = /\/market\/bars\/([A-Z]+)\/([^?]+)/.exec(url);
  const bars = STRATEGY_PRESETS.map(({ sampleBars }) => sampleBars.filter(({ symbol }) => symbol.exchange === match?.[1] && symbol.ticker === match[2]))
    .find((found) => found.length > 0) ?? [];
  return { symbol: { exchange: match?.[1], ticker: match?.[2] }, bars, source: "cache", as_of_utc: NOW };
}

/** Return undefined to fall through to the healthy default for that path. */
export type Handler = (path: string, init: RequestInit | undefined) => unknown;

/** A client whose server is healthy and empty except for what `handle` answers. */
export function fakeClient(handle: Handler = () => undefined) {
  const calls: { path: string; method: string; body: unknown }[] = [];
  const fetchImpl: typeof fetch = async (input, init) => {
    const path = String(input).replace("http://test/api/v1", "").replace(/^\/api\/v1/, "");
    const method = init?.method ?? "GET";
    calls.push({ path, method, body: init?.body ? JSON.parse(String(init.body)) : undefined });
    const answer = await handle(path, init);
    if (answer instanceof Response) return answer;
    if (answer !== undefined) return json(answer);
    if (path === "/system/status") return json(status());
    if (path === "/account/summary") return json(ACCOUNT);
    if (path.startsWith("/market/symbols/search")) return json(searchSymbols(path));
    if (path.startsWith("/market/bars/")) return json(presetBars(path));
    if (path.startsWith("/quotes/")) {
      const [, , exchange, ticker] = path.split("/");
      return json({ symbol: { exchange, ticker }, currency: exchange === "KRX" ? "KRW" : "USD", last_price: exchange === "KRX" ? "72000" : "212.50", volume: 1, as_of_utc: NOW });
    }
    return method === "GET" ? json([]) : json({ code: "not_found", message: "missing" }, 404);
  };
  return { client: new SignalLoomApiClient("http://test", fetchImpl), calls, fetchImpl, sent: (path: string) => calls.filter((call) => call.path === path && call.method === "POST") };
}
