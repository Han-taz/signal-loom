import { changeFraction, compareDecimal } from "@/lib/format";

/** Below this many sessions almost any result fits, so nothing is concluded. */
export const MIN_TRACKED_SESSIONS = 20;

export interface ExpectedReturn { low: string; middle: string; high: string; sample: number }

/**
 * What the strategy returned over every stretch of `sessions` days in its test. A yearly rate
 * cannot be scaled down for this: a month varies far more than a twelfth of a year.
 */
export function expectedReturn(curve: readonly string[], sessions: number): ExpectedReturn | null {
  if (sessions < 1) return null;
  const changes: string[] = [];
  for (let end = sessions; end < curve.length; end += 1) {
    const change = changeFraction(curve[end] ?? "0", curve[end - sessions] ?? "0");
    if (change !== null) changes.push(change);
  }
  // Overlapping stretches say little when the test holds only a few separate ones.
  if (changes.length < sessions * 4) return null;
  changes.sort(compareDecimal);
  const at = (share: number) => changes[Math.round((changes.length - 1) * share)] ?? "0";
  return { low: at(0.05), middle: at(0.5), high: at(0.95), sample: changes.length };
}

export type Standing = "too_early" | "below" | "within" | "above";

export function standing(actual: string, expected: ExpectedReturn, sessions: number): Standing {
  if (sessions < MIN_TRACKED_SESSIONS) return "too_early";
  return compareDecimal(actual, expected.low) < 0 ? "below" : compareDecimal(actual, expected.high) > 0 ? "above" : "within";
}
