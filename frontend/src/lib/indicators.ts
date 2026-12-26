/**
 * Chart indicators. Same definitions and warm-up as `backend/app/workflow/nodes.py`, so a line on
 * the chart is the line a strategy condition compares. `indicators.test.ts` checks the values
 * against the backend's own output.
 *
 * These are plain numbers because the chart library draws pixels from numbers. Nothing here may
 * reach an order: orders use the exact decimal strings from the server.
 */

/** One value per bar. null while the indicator has too few bars behind it. */
export type Series = readonly (number | null)[];

function aligned(length: number, values: readonly number[]): Series {
  const gap = length - values.length;
  return Array.from({ length }, (_, index) => values[index - gap] ?? null);
}

function smaValues(closes: readonly number[], period: number): number[] {
  if (closes.length < period) return [];
  let running = closes.slice(0, period).reduce((sum, value) => sum + value, 0);
  const out = [running / period];
  for (let index = period; index < closes.length; index++) {
    running += closes[index]! - closes[index - period]!;
    out.push(running / period);
  }
  return out;
}

/** Seeded with the first SMA. */
function emaValues(values: readonly number[], period: number): number[] {
  if (values.length < period) return [];
  const alpha = 2 / (period + 1);
  let ema = values.slice(0, period).reduce((sum, value) => sum + value, 0) / period;
  const out = [ema];
  for (const value of values.slice(period)) {
    ema = alpha * value + (1 - alpha) * ema;
    out.push(ema);
  }
  return out;
}

export function sma(closes: readonly number[], period: number): Series {
  return aligned(closes.length, smaValues(closes, period));
}

export function ema(closes: readonly number[], period: number): Series {
  return aligned(closes.length, emaValues(closes, period));
}

/** Wilder smoothing. 50 when nothing moved, 100 when nothing fell. */
export function rsi(closes: readonly number[], period: number): Series {
  if (closes.length <= period) return aligned(closes.length, []);
  const moves = closes.slice(1).map((close, index) => close - closes[index]!);
  const mean = (pick: (move: number) => number) =>
    moves.slice(0, period).reduce((sum, move) => sum + pick(move), 0) / period;
  let gain = mean((move) => Math.max(move, 0));
  let loss = mean((move) => Math.max(-move, 0));
  const value = () => (loss === 0 ? (gain > 0 ? 100 : 50) : 100 - 100 / (1 + gain / loss));
  const out = [value()];
  for (const move of moves.slice(period)) {
    gain = (gain * (period - 1) + Math.max(move, 0)) / period;
    loss = (loss * (period - 1) + Math.max(-move, 0)) / period;
    out.push(value());
  }
  return aligned(closes.length, out);
}

/** Population standard deviation, as in the backend. */
export function bollinger(closes: readonly number[], period: number, deviations = 2): { middle: Series; upper: Series; lower: Series } {
  if (period < 2) return { middle: aligned(closes.length, []), upper: aligned(closes.length, []), lower: aligned(closes.length, []) };
  const upper: number[] = [];
  const lower: number[] = [];
  for (let end = period; end <= closes.length; end++) {
    const window = closes.slice(end - period, end);
    const mean = window.reduce((sum, value) => sum + value, 0) / period;
    const width = deviations * Math.sqrt(window.reduce((sum, value) => sum + (value - mean) ** 2, 0) / period);
    upper.push(mean + width);
    lower.push(mean - width);
  }
  return { middle: sma(closes, period), upper: aligned(closes.length, upper), lower: aligned(closes.length, lower) };
}

/** Slow and signal periods scale from the fast one: 12 gives 12/26/9. */
export function macdPeriods(fast: number): { slow: number; signal: number } {
  return { slow: Math.max(fast + 1, Math.floor((fast * 26 + 6) / 12)), signal: Math.max(2, Math.floor((fast * 9 + 6) / 12)) };
}

export function macd(closes: readonly number[], fast = 12): { line: Series; signal: Series; histogram: Series } {
  const periods = macdPeriods(fast);
  const fastEma = emaValues(closes, fast);
  const line = emaValues(closes, periods.slow).map((slow, index) => fastEma[index + periods.slow - fast]! - slow);
  const signal = emaValues(line, periods.signal);
  const histogram = signal.map((value, index) => line[index + periods.signal - 1]! - value);
  return { line: aligned(closes.length, line), signal: aligned(closes.length, signal), histogram: aligned(closes.length, histogram) };
}

const emaSettling = (period: number) => period + 5 * (period + 1);

/**
 * Bars to load before the first visible one. RSI and MACD carry every earlier bar with them, and
 * after these many the first one weighs less than 1 in 10,000. Same numbers as
 * `backend/app/workflow/warmup.py`, so the chart, the chat and a strategy show one value.
 */
export function settlingBars(indicator: "rsi" | "macd", period: number): number {
  if (indicator === "rsi") return period + 1 + 10 * period;
  const { slow, signal } = macdPeriods(period);
  return emaSettling(slow) + emaSettling(signal);
}
