import { compareDecimal, parseScaled } from "@/lib/format";
import type { RiskConfig, RiskLimitsResponse, RiskLimitsUpdateRequest } from "@/lib/risk-schemas";

/** Limits written as a number. The market-hours rule is a switch and is handled beside them. */
export const LIMIT_FIELDS = [
  { key: "max_order_notional_krw", unit: "KRW", ceiling: "max_order_notional_krw_ceiling" },
  { key: "max_order_notional_usd", unit: "USD", ceiling: "max_order_notional_usd_ceiling" },
  { key: "max_symbol_weight", unit: "%", ceiling: "max_symbol_weight_ceiling" },
  { key: "max_daily_loss_pct", unit: "%", ceiling: "max_daily_loss_pct_ceiling" },
  { key: "max_drawdown_pct", unit: "%", ceiling: "max_drawdown_pct_ceiling" },
] as const;
export type LimitField = (typeof LIMIT_FIELDS)[number];
export type LimitKey = LimitField["key"];

/** What the user typed, only for the fields they touched. A reload can never overwrite it. */
export interface LimitEdits { numbers: Partial<Record<LimitKey, string>>; marketHours?: boolean }
export const NO_EDITS: LimitEdits = { numbers: {} };

/** The server needs a reason of this length to loosen a limit. */
export const MIN_REASON = 4;

/** Moves the decimal point of plain decimal text. `shiftPoint("0.045", 2)` is `4.5`. */
export function shiftPoint(raw: string, places: number): string {
  const { value, scale } = parseScaled(raw);
  const nextScale = scale - places;
  if (nextScale <= 0) return (value * 10n ** BigInt(-nextScale)).toString();
  const digits = value.toString().padStart(nextScale + 1, "0");
  return `${digits.slice(0, -nextScale)}.${digits.slice(-nextScale)}`.replace(/\.?0+$/, "");
}

export const toInput = ({ unit }: LimitField, stored: string): string => unit === "%" ? shiftPoint(stored, 2) : stored;

/** Stored form of a typed value, or null when it is not a positive number. */
export function fromInput({ unit }: LimitField, typed: string): string | null {
  const text = typed.trim().replaceAll(",", "");
  if (!/^\d+(\.\d+)?$/.test(text) || !/[1-9]/.test(text)) return null;
  return unit === "%" ? shiftPoint(text, -2) : text;
}

export type LimitProblem = "not_a_number" | "over_ceiling";

export interface LimitChange { key: LimitKey | "enforce_market_hours"; before: string | boolean; after: string | boolean; loosened: boolean }

export interface LimitReview {
  problems: Partial<Record<LimitKey, LimitProblem>>;
  changes: LimitChange[];
  loosened: boolean;
}

/** Every number is a cap, so a higher one is looser. Turning the market-hours rule off is looser. */
export function changesBetween(before: RiskConfig, after: RiskConfig): LimitChange[] {
  const numbers = LIMIT_FIELDS.flatMap(({ key }): LimitChange[] => {
    const order = compareDecimal(after[key], before[key]);
    return order === 0 ? [] : [{ key, before: before[key], after: after[key], loosened: order > 0 }];
  });
  return before.enforce_market_hours === after.enforce_market_hours ? numbers
    : [...numbers, { key: "enforce_market_hours", before: before.enforce_market_hours, after: after.enforce_market_hours, loosened: !after.enforce_market_hours }];
}

export function reviewEdits({ active, hard_bounds }: RiskLimitsResponse, edits: LimitEdits): LimitReview {
  const problems: LimitReview["problems"] = {};
  const next: RiskConfig = { ...active, enforce_market_hours: edits.marketHours ?? active.enforce_market_hours };
  for (const field of LIMIT_FIELDS) {
    const typed = edits.numbers[field.key];
    if (typed === undefined) continue;
    const stored = fromInput(field, typed);
    if (stored === null) problems[field.key] = "not_a_number";
    else if (compareDecimal(stored, hard_bounds[field.ceiling]) > 0) problems[field.key] = "over_ceiling";
    else next[field.key] = stored;
  }
  const changes = changesBetween(active, next);
  return { problems, changes, loosened: changes.some(({ loosened }) => loosened) };
}

/** Sends only what changed, so a limit changed elsewhere in the meantime stays. */
export function updateRequest(changes: readonly LimitChange[], reason: string): RiskLimitsUpdateRequest {
  return { ...Object.fromEntries(changes.map(({ key, after }) => [key, after])), reason: reason.trim() };
}
