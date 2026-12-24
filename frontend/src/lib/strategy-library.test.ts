import { readdirSync, readFileSync } from "node:fs";
import path from "node:path";

import { describe, expect, it } from "vitest";

import { translateStrategy } from "@/lib/plain-strategy";
import { buildTechniqueGraph, detectTechnique, recipeFor, recipeForSymbol, STRATEGY_TECHNIQUES } from "@/lib/recipes";
import { PRESET_CATEGORIES, searchPresets, STRATEGY_LIBRARY } from "@/lib/strategy-library";
import { matchingPreset, replayDays, STRATEGY_PRESETS, usesStarterSamples, workflowGraphToFlow } from "@/lib/workflow-graph";
import type { OHLCVBar, WorkflowGraph } from "@/lib/workflow-schemas";

const BACKEND = path.resolve(__dirname, "../../../backend");
const fixture = (name: string) => path.join(BACKEND, "tests/fixtures", name);

function shippedGraphs(): Record<string, WorkflowGraph> {
  const graphs: Record<string, WorkflowGraph> = {};
  for (const preset of STRATEGY_PRESETS) graphs[`preset:${preset.key}`] = preset.graph;
  for (const symbol of [{ exchange: "KRX", ticker: "005930" }, { exchange: "NYSE", ticker: "KO" }] as const) {
    for (const { key } of STRATEGY_TECHNIQUES) {
      graphs[`technique:${key}:${symbol.ticker}:plain`] = buildTechniqueGraph(key, symbol);
      graphs[`technique:${key}:${symbol.ticker}:ai`] = buildTechniqueGraph(key, symbol, "DRY_RUN", "0.10", "");
    }
    graphs[`recipeForSymbol:${symbol.ticker}`] = recipeForSymbol(symbol);
  }
  for (const ticker of ["005930", "AAPL", "MSFT"]) {
    graphs[`recipeFor:${ticker}:plain`] = recipeFor(ticker);
    graphs[`recipeFor:${ticker}:ai`] = recipeFor(ticker, "DRY_RUN", "0.10", "");
  }
  return graphs;
}

/** The sample bars of every library preset, once per symbol, as [open, high, low, close] rows. */
function librarySamples() {
  const bySymbol: Record<string, { start: string; rows: string[][] }> = {};
  for (const preset of STRATEGY_LIBRARY) {
    const fresh = new Map<string, OHLCVBar[]>();
    for (const bar of preset.sampleBars) {
      const key = `${bar.symbol.exchange}:${bar.symbol.ticker}`;
      if (!bySymbol[key]) fresh.set(key, [...fresh.get(key) ?? [], bar]);
    }
    for (const [key, bars] of fresh) {
      bySymbol[key] = { start: bars[0]!.timestamp_utc, rows: bars.map(({ open, high, low, close }) => [open, high, low, close]) };
    }
  }
  return bySymbol;
}

const oneLinePerKey = (value: Record<string, unknown>) =>
  `{\n${Object.entries(value).map(([key, item]) => `${JSON.stringify(key)}: ${JSON.stringify(item)}`).join(",\n")}\n}\n`;

describe("strategies checked by the backend", () => {
  // backend/tests/test_shipped_strategies.py saves and replays these files. After a deliberate
  // change, regenerate them with `pnpm --dir frontend test -u strategy-library`.
  it("keeps the backend's copies current", async () => {
    await expect(oneLinePerKey(shippedGraphs())).toMatchFileSnapshot(fixture("shipped_studio_graphs.json"));
    await expect(oneLinePerKey(librarySamples())).toMatchFileSnapshot(fixture("library_sample_bars.json"));
  });
});

type Config = Record<string, unknown>;
const configs = (graph: WorkflowGraph, type: string): Config[] =>
  graph.nodes.filter((node) => node.type === type).map(({ config }) => config);

/** Numbers a reader needs to know: periods, thresholds, exits and sizes, as written in a summary. */
function decidingNumbers(graph: WorkflowGraph): string[] {
  const percentOf = (raw: unknown) => String(Number((Math.abs(Number(raw)) * 100).toFixed(4)));
  const ratios = new Set(["momentum_pct", "drawdown_pct", "disparity_pct", "atr_pct"]);
  const indicators = new Map(graph.nodes.filter(({ type }) => type === "indicator").map(({ id, config }) => [id, config]));
  return [
    ...configs(graph, "indicator").map(({ period }) => String(period)),
    ...configs(graph, "condition_filter").flatMap(({ threshold, left_node_id }) => threshold === undefined ? []
      : [ratios.has(String(indicators.get(String(left_node_id))?.indicator)) ? percentOf(threshold) : String(threshold)]),
    ...configs(graph, "position_guard").flatMap(({ stop_loss_pct, take_profit_pct, trailing_stop_pct }) =>
      [stop_loss_pct, take_profit_pct, trailing_stop_pct].filter(Boolean).map(percentOf)),
    ...configs(graph, "position_sizer").flatMap(({ equity_fraction, tranche_fraction, max_equity_fraction, min_drop_from_avg_cost_pct }) =>
      [equity_fraction, tranche_fraction, max_equity_fraction, min_drop_from_avg_cost_pct].filter(Boolean).map(percentOf)),
    ...configs(graph, "rebalance_allocator").flatMap(({ target_weights, drift_threshold }) =>
      [drift_threshold, ...Object.values(target_weights as Config)].map(percentOf)),
  ];
}

describe("strategy library", () => {
  it("offers roughly forty strategies, with something in every category and both markets", () => {
    expect(STRATEGY_PRESETS.length).toBeGreaterThanOrEqual(40);
    for (const { key } of PRESET_CATEGORIES) expect(STRATEGY_PRESETS.filter(({ category }) => category === key).length, key).toBeGreaterThan(1);
    for (const currency of ["KRW", "USD"]) expect(STRATEGY_LIBRARY.filter((preset) => preset.currency === currency).length).toBeGreaterThan(9);
    for (const read of [({ key }) => key, ({ graph }) => graph.id, ({ labelKo }) => labelKo, ({ labelEn }) => labelEn] satisfies ((preset: (typeof STRATEGY_PRESETS)[number]) => string)[]) {
      expect(new Set(STRATEGY_PRESETS.map(read)).size).toBe(STRATEGY_PRESETS.length);
    }
  });

  it("has no two strategies with the same rules on different stocks", () => {
    const rules = STRATEGY_LIBRARY.filter(({ category }) => category !== "allocation").map(({ graph }) =>
      JSON.stringify(graph.nodes.map(({ id, type, config: { symbol: _symbol, order_kind: _kind, ...config } }) => [id, type, config])));
    expect(new Set(rules).size).toBe(rules.length);
  });

  it.each(STRATEGY_LIBRARY)("$key asks first, avoids US market orders and states its numbers", ({ graph, currency, summaryKo, summaryEn }) => {
    expect(graph.execution_policy).not.toBe("AUTO");
    if (currency === "USD") {
      for (const { order_kind } of [...configs(graph, "order_intent"), ...configs(graph, "rebalance_allocator")]) expect(order_kind).toBe("limit");
    }
    const numbers = (text: string) => new Set(text.match(/\d+(\.\d+)?/g));
    for (const value of decidingNumbers(graph)) {
      expect(numbers(summaryKo), `ko: ${value}`).toContain(value);
      expect(numbers(summaryEn), `en: ${value}`).toContain(value);
    }
  });

  it("finds strategies by name, category, market or ticker in either language", () => {
    const keys = (query: string) => searchPresets(STRATEGY_PRESETS, query).map(({ key }) => key);
    expect(keys("듀얼 모멘텀")).toEqual(["us-sp500-efa-dual-momentum"]);
    expect(keys("dual momentum")).toEqual(["us-sp500-efa-dual-momentum"]);
    expect(keys("035420")).toEqual(["krx-naver-rsi-30-70"]);
    expect(keys("한국 자산배분")).toEqual(["krx-core-rebalance", "krx-multi-asset", "krx-dividend-income"]);
    expect(keys("  ")).toHaveLength(STRATEGY_PRESETS.length);
    expect(keys("nothing-like-this")).toEqual([]);
  });

  it("recognises an untouched preset and stops once it is edited", () => {
    const { graph } = STRATEGY_LIBRARY.at(-10)!;
    expect(matchingPreset({ ...graph, id: "renamed" })?.graph).toBe(graph);
    const edited = structuredClone(graph);
    edited.nodes.find(({ type }) => type === "position_sizer")!.config.equity_fraction = "0.15";
    expect(matchingPreset(edited)).toBeUndefined();
  });

  it("replays enough real days for the longest rule, and 120 for short ones", () => {
    const days = (key: string) => replayDays(workflowGraphToFlow(STRATEGY_PRESETS.find((preset) => preset.key === key)!.graph).nodes);
    expect(days("krx-sma-crossover")).toBe(120);
    expect(days("us-nasdaq-200-day-line")).toBeGreaterThanOrEqual(260);
    expect(days("krx-semiconductor-52-week-high")).toBeLessThanOrEqual(365);
    expect(days("krx-semiconductor-52-week-high")).toBeGreaterThanOrEqual(253 + 60);
  });

  it("does not default a stock outside the starters to made-up prices", () => {
    const nodes = (ticker: string) => workflowGraphToFlow(buildTechniqueGraph("rsi_reversion", { exchange: "NASDAQ", ticker })).nodes;
    expect(usesStarterSamples(nodes("NVDA"))).toBe(true);
    expect(usesStarterSamples(nodes("GOOGL"))).toBe(false);
  });
});

describe("easy-mode techniques", () => {
  it.each(STRATEGY_TECHNIQUES)("$key is explained and recognised, with and without AI", ({ key }) => {
    for (const ai of [null, "some-model"]) {
      for (const symbol of [{ exchange: "KRX", ticker: "005930" }, { exchange: "NYSE", ticker: "KO" }] as const) {
        const rules = translateStrategy(buildTechniqueGraph(key, symbol, "DRY_RUN", "0.10", ai), "ko");
        expect(rules.supported).toBe(true);
        expect(rules.buy).toMatch(/사요/);
        expect(rules.sell).toMatch(/보유분을 모두 팔아요/);
        expect(detectTechnique(rules)).toBe(key);
      }
    }
  });

  it("does not present an edited or inverted rule as the technique it came from", () => {
    const edited = (change: (graph: WorkflowGraph) => void) => {
      const graph = buildTechniqueGraph("rsi_reversion", { exchange: "KRX", ticker: "005930" });
      change(graph);
      return detectTechnique(translateStrategy(graph, "ko"));
    };
    const config = (graph: WorkflowGraph, type: string) => graph.nodes.find((node) => node.type === type)!.config;
    expect(edited((graph) => { config(graph, "condition_filter").threshold = "35.0"; })).toBe("rsi_reversion");
    expect(edited((graph) => { config(graph, "condition_filter").threshold = "20"; })).toBeNull();
    expect(edited((graph) => { config(graph, "condition_filter").operator = "gte"; })).toBeNull();
    expect(edited((graph) => { config(graph, "indicator").period = 7; })).toBeNull();
    expect(edited((graph) => { config(graph, "position_sizer").exit_on_bearish = false; })).toBeNull();
  });

  it("covers every technique the radar links to", () => {
    const radar = path.join(BACKEND, "app/radar");
    const source = readdirSync(radar).filter((name) => name.endsWith(".py")).map((name) => readFileSync(path.join(radar, name), "utf8")).join("\n");
    const linked = [...source.matchAll(/recommended_technique\s*=\s*(.+)/g)].flatMap(([, value]) => [...value!.matchAll(/"([a-z0-9_]+)"/g)].map(([, key]) => key));
    expect(linked.length).toBeGreaterThan(5);
    expect(STRATEGY_TECHNIQUES.map(({ key }) => key)).toEqual(expect.arrayContaining(linked));
  });
});
