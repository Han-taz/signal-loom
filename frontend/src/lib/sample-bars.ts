/** Deterministic price series for replaying a strategy without a broker connection. Not real quotes. */
import type { OHLCVBar } from "@/lib/workflow-schemas";

type SampleExchange = "KRX" | "NASDAQ" | "NYSE" | "AMEX";
export type SampleSymbol = `${SampleExchange}:${string}`;

function buildSampleBars(
  exchange: SampleExchange,
  ticker: string,
  closes: readonly string[],
  startIsoDay: string,
  spread: bigint,
): OHLCVBar[] {
  const baseMs = Date.parse(`${startIsoDay}T06:00:00Z`);
  return closes.map((rawClose, idx) => {
    const open = closes[idx - 1] ?? rawClose;
    const closeUnits = BigInt(rawClose.replace(".", ""));
    const openUnits = BigInt(open.replace(".", ""));
    const high = (closeUnits > openUnits ? closeUnits : openUnits) + spread;
    const low = (closeUnits < openUnits ? closeUnits : openUnits) - spread;
    const ts = new Date(baseMs + idx * 86_400_000).toISOString();
    return {
      symbol: { exchange, ticker },
      timestamp_utc: ts,
      open,
      high: formatUnits(exchange, high),
      low: formatUnits(exchange, low),
      close: rawClose,
      volume: 120_000 + idx * 2_500,
    };
  });
}

function formatUnits(exchange: SampleExchange, units: bigint): string {
  return exchange === "KRX" ? String(units) : `${units / 100n}.${String(units % 100n).padStart(2, "0")}`;
}

/** A stretch of days: average daily move and largest random move, both in hundredths of a percent. */
type Stretch = readonly [days: number, drift: bigint, noise: bigint];

/** Long enough for a 252-day rule to become ready and still trade. */
const PROFILES = {
  // Rise, slide, range, rise, crash, rebound, quiet range, breakout, pullback, rise, fall, recovery.
  stock: [
    [45, 30n, 90n], [25, -70n, 90n], [35, 0n, 130n], [60, 45n, 90n], [9, -300n, 60n], [20, 160n, 90n],
    [36, 8n, 25n], [34, 75n, 90n], [8, -130n, 50n], [28, 90n, 90n], [30, -110n, 120n], [90, 40n, 100n],
  ],
  // The same course with smaller moves, then a bear market, a full recovery and a second slide.
  index: [
    [45, 18n, 45n], [25, -45n, 50n], [35, 5n, 70n], [60, 20n, 45n], [12, -210n, 40n], [30, 110n, 50n],
    [30, 6n, 15n], [36, 20n, 45n], [7, -75n, 25n], [26, 50n, 45n], [20, -220n, 40n], [64, 90n, 50n], [30, -130n, 60n],
  ],
  // Weak while stocks rise, strong when they fall.
  defensive: [
    [45, -6n, 25n], [25, 45n, 25n], [35, 5n, 25n], [60, -8n, 25n], [12, 120n, 30n], [30, -20n, 25n],
    [30, 3n, 15n], [36, -6n, 25n], [7, 30n, 25n], [26, -8n, 25n], [20, 110n, 25n], [64, -25n, 25n], [30, 60n, 25n],
  ],
  steady: [[420, 2n, 8n]],
} as const satisfies Record<string, readonly Stretch[]>;

const FIRST_DAY = "2025-10-05";

/** Starting price in won or cents, and the shape its samples follow. */
const SERIES: Record<SampleSymbol, readonly [start: bigint, profile: keyof typeof PROFILES]> = {
  "KRX:000270": [98_000n, "stock"],
  "KRX:000660": [185_000n, "stock"],
  "KRX:005380": [215_000n, "stock"],
  "KRX:005930": [74_000n, "stock"],
  "KRX:034020": [62_000n, "stock"],
  "KRX:035420": [212_000n, "stock"],
  "KRX:066570": [88_000n, "stock"],
  "KRX:068270": [178_000n, "stock"],
  "KRX:069500": [48_000n, "index"],
  "KRX:105560": [86_000n, "stock"],
  "KRX:133690": [118_000n, "index"],
  "KRX:148070": [108_000n, "steady"],
  "KRX:153130": [109_000n, "steady"],
  "KRX:161510": [17_500n, "index"],
  "KRX:229200": [12_800n, "index"],
  "KRX:305080": [12_400n, "defensive"],
  "KRX:329200": [4_600n, "steady"],
  "KRX:360750": [20_500n, "index"],
  "KRX:381180": [23_000n, "stock"],
  "KRX:411060": [21_000n, "defensive"],
  "KRX:458730": [12_300n, "index"],
  "NASDAQ:AAPL": [19_800n, "stock"],
  "NASDAQ:AMZN": [21_000n, "stock"],
  "NASDAQ:AVGO": [24_000n, "stock"],
  "NASDAQ:GOOGL": [17_800n, "stock"],
  "NASDAQ:INTC": [3_600n, "stock"],
  "NASDAQ:MSFT": [41_000n, "stock"],
  "NASDAQ:NFLX": [9_400n, "stock"],
  "NASDAQ:NVDA": [12_000n, "stock"],
  "NASDAQ:PLTR": [9_800n, "stock"],
  "NASDAQ:QQQ": [50_500n, "index"],
  "NASDAQ:QQQM": [20_800n, "index"],
  "NASDAQ:SHY": [8_200n, "steady"],
  "NASDAQ:TLT": [9_400n, "defensive"],
  "NYSE:DIS": [11_200n, "stock"],
  "NYSE:O": [5_800n, "steady"],
  "AMEX:EFA": [8_100n, "steady"],
  "AMEX:GLD": [24_500n, "defensive"],
  "AMEX:IWN": [16_200n, "index"],
  "AMEX:SCHD": [2_700n, "index"],
  "AMEX:SPY": [58_000n, "index"],
  "AMEX:SPYM": [6_800n, "index"],
  "AMEX:VOO": [53_200n, "index"],
  "AMEX:VTI": [29_000n, "index"],
  "AMEX:XLB": [8_900n, "index"],
  "AMEX:XLE": [9_100n, "defensive"],
  "AMEX:XLF": [4_900n, "index"],
  "AMEX:XLI": [13_500n, "index"],
  "AMEX:XLK": [22_500n, "stock"],
  "AMEX:XLP": [8_000n, "steady"],
  "AMEX:XLU": [7_700n, "defensive"],
  "AMEX:XLV": [14_300n, "steady"],
  "AMEX:XLY": [20_100n, "index"],
};

export interface SampleSeries {
  startDay: string;
  spread: bigint;
  closes: readonly string[];
}

export function sampleSeries(key: SampleSymbol): SampleSeries {
  const spec = SERIES[key];
  if (!spec) throw new Error(`No sample prices for ${key}.`);
  const [start, profile] = spec;
  const exchange = key.split(":")[0] as SampleExchange;
  let state = [...key].reduce((seed, char) => (seed * 31n + BigInt(char.charCodeAt(0))) % 2_147_483_647n, 7n);
  let price = start;
  const closes = PROFILES[profile].flatMap(([days, drift, noise]) => Array.from({ length: days }, () => {
    state = (state * 48_271n) % 2_147_483_647n;
    price += (price * (drift + state % (2n * noise + 1n) - noise)) / 10_000n;
    return formatUnits(exchange, exchange === "KRX" ? price / 5n * 5n : price);
  }));
  return { startDay: FIRST_DAY, spread: start / 300n, closes };
}

const built = new Map<SampleSymbol, OHLCVBar[]>();

/** One series per symbol, so a strategy that reads two stocks sees them on the same days. */
export function sampleBars(key: SampleSymbol): OHLCVBar[] {
  let bars = built.get(key);
  if (!bars) {
    const [exchange, ticker] = key.split(":") as [SampleExchange, string];
    const { closes, startDay, spread } = sampleSeries(key);
    bars = buildSampleBars(exchange, ticker, closes, startDay, spread);
    built.set(key, bars);
  }
  return bars;
}
