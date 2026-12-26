import { changeFraction, compareDecimal } from "@/lib/format";

/** `value` is exact decimal text: money for equity, a fraction (-0.12) for drawdown. */
export interface EquityPoint { date: string; value: string }

/** Fall from the highest value so far. 0 at a new high, never above it. */
export function drawdowns(points: readonly EquityPoint[]): EquityPoint[] {
  let peak: string | null = null;
  return points.map(({ date, value }) => {
    if (peak === null || compareDecimal(value, peak) > 0) peak = value;
    return { date, value: changeFraction(value, peak) ?? "0" };
  });
}
