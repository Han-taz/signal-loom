import { tradingDate } from "@/lib/trading/market-session";
import type { OrderRecord, SymbolId } from "@/lib/schemas";
import { decimalSign, parseScaled } from "@/lib/format";
import { isKoreanSymbol, sameSymbol } from "@/lib/symbols";
import type { OHLCVBar } from "@/lib/workflow-schemas";

/** One session. Prices keep the server's exact text, because the readout and the ticket use it. */
export interface ChartBar {
  /** Exchange calendar date, YYYY-MM-DD. */
  date: string;
  open: string;
  high: string;
  low: string;
  close: string;
  volume: number;
}

export function toChartBars(symbol: SymbolId, bars: readonly OHLCVBar[]): ChartBar[] {
  const region = isKoreanSymbol(symbol) ? "kr" : "us";
  // A later bar for the same date replaces an earlier one, since the chart needs unique dates.
  const byDate = new Map<string, ChartBar>();
  for (const bar of bars) {
    const date = tradingDate(region, new Date(bar.timestamp_utc));
    byDate.set(date, { date, open: bar.open, high: bar.high, low: bar.low, close: bar.close, volume: bar.volume });
  }
  return [...byDate.values()].sort((left, right) => left.date.localeCompare(right.date));
}

export const RANGES = ["3m", "6m", "1y", "3y", "5y", "10y"] as const;
export type ChartRange = (typeof RANGES)[number];

const MONTHS: Record<ChartRange, number> = { "3m": 3, "6m": 6, "1y": 12, "3y": 36, "5y": 60, "10y": 120 };

export function rangeStart(range: ChartRange, today: Date): string {
  const start = new Date(Date.UTC(today.getUTCFullYear(), today.getUTCMonth() - MONTHS[range], today.getUTCDate()));
  return start.toISOString().slice(0, 10);
}

/** Loads enough extra days for an indicator of `period` bars to exist at the left edge. */
export function loadStart(range: ChartRange, today: Date, period: number): string {
  const start = new Date(`${rangeStart(range, today)}T00:00:00Z`);
  start.setUTCDate(start.getUTCDate() - Math.ceil(period * 1.6) - 10);
  // The server keeps ten years.
  const oldest = rangeStart("10y", today);
  const wanted = start.toISOString().slice(0, 10);
  return wanted < oldest ? oldest : wanted;
}

export type RangeAvailability = { available: true } | { available: false; reason: "listed_later"; since: string } | { available: false; reason: "server_limit"; since: string };

/** Why a range has nothing more to show than a shorter one, if so. */
export function rangeAvailability(
  range: ChartRange, today: Date, facts: { listedSince: string | null; serverOldest: string | null },
): RangeAvailability {
  const shorter = RANGES[RANGES.indexOf(range) - 1];
  if (!shorter) return { available: true };
  const shorterStart = rangeStart(shorter, today);
  if (facts.listedSince && shorterStart <= facts.listedSince) return { available: false, reason: "listed_later", since: facts.listedSince };
  if (facts.serverOldest && shorterStart <= facts.serverOldest) return { available: false, reason: "server_limit", since: facts.serverOldest };
  return { available: true };
}

export interface ChartMarker {
  id: string;
  date: string;
  side: "buy" | "sell";
  /** Shares, as text. */
  quantity: string;
  /** The newest order behind the marker, to focus in the dock. */
  orderKey: string;
}

/** Own fills of one symbol, one marker per day and side, placed on days the chart has. */
export function fillMarkers(symbol: SymbolId, orders: readonly OrderRecord[], bars: readonly ChartBar[]): ChartMarker[] {
  const region = isKoreanSymbol(symbol) ? "kr" : "us";
  const dates = new Set(bars.map(({ date }) => date));
  const groups = new Map<string, { marker: ChartMarker; total: bigint; updated: string }>();
  for (const order of orders) {
    if (!sameSymbol(order.symbol, symbol) || decimalSign(order.filled_qty) <= 0) continue;
    const date = tradingDate(region, new Date(order.updated_at_utc));
    if (!dates.has(date)) continue;
    const id = `fill:${date}:${order.side}`;
    const { value, scale } = parseScaled(order.filled_qty);
    const shares = value / 10n ** BigInt(scale);
    const group = groups.get(id);
    const total = (group?.total ?? 0n) + shares;
    const newest = !group || order.updated_at_utc > group.updated;
    groups.set(id, {
      total,
      updated: newest ? order.updated_at_utc : group.updated,
      marker: { id, date, side: order.side, quantity: String(total), orderKey: newest ? order.idempotency_key : group.marker.orderKey },
    });
  }
  return [...groups.values()].map(({ marker }) => marker).sort((left, right) => left.date.localeCompare(right.date));
}

/** Nearest price a Korean or US order can have, as decimal text. */
export function roundToTick(price: number, symbol: SymbolId): string {
  if (!isKoreanSymbol(symbol)) return Math.max(0.01, price).toFixed(2);
  const tick = price < 2_000 ? 1 : price < 5_000 ? 5 : price < 20_000 ? 10 : price < 50_000 ? 50
    : price < 200_000 ? 100 : price < 500_000 ? 500 : 1_000;
  return String(Math.max(tick, Math.round(price / tick) * tick));
}
