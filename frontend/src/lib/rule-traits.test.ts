import { readFileSync } from "node:fs";
import path from "node:path";

import { describe, expect, it } from "vitest";

import type { Copy } from "@/lib/quant-text";
import { followsTrend, settingName } from "@/lib/rule-traits";
import { STRATEGY_PRESETS } from "@/lib/workflow-graph";
import { WorkflowGraphSchema, type WorkflowGraph } from "@/lib/workflow-schemas";

const ko: Copy = (text) => text;
const en: Copy = (_, text) => text;
const NO_NAMES = new Map<string, string>();

/** Every preset and technique, from the file that strategy-library.test.ts keeps current. */
const SHIPPED = Object.entries(JSON.parse(readFileSync(path.resolve(__dirname, "../../../backend/tests/fixtures/shipped_studio_graphs.json"), "utf8")) as Record<string, unknown>)
  .map(([name, graph]) => [name, WorkflowGraphSchema.parse(graph)] as const);

/** Mirrors TUNABLE_FIELDS in backend/app/quant/tuning.py. */
const TUNABLE: Record<string, readonly string[]> = {
  indicator: ["period"], condition_filter: ["threshold"], position_guard: ["stop_loss_pct", "take_profit_pct", "trailing_stop_pct"],
  rebalance_allocator: ["drift_threshold"], universe_rank: ["top_n"],
};
const labels = (graph: WorkflowGraph, t: Copy) => graph.nodes.flatMap(({ id, type, config }) =>
  (TUNABLE[type] ?? []).filter((field) => (config[field] ?? null) !== null || type === "rebalance_allocator").map((field) => settingName({ node_id: id, field }, graph, NO_NAMES, t)));

/** The same rule with other block IDs. */
function renamed(graph: WorkflowGraph): WorkflowGraph {
  const json = graph.nodes.reduce((text, { id }, index) => text.replaceAll(JSON.stringify(id), JSON.stringify(`zz_block_${index}`)), JSON.stringify({ nodes: graph.nodes, edges: graph.edges }));
  return { ...graph, ...JSON.parse(json) as Pick<WorkflowGraph, "nodes" | "edges"> };
}
const preset = (id: string) => STRATEGY_PRESETS.find(({ graph }) => graph.id === id)!.graph;

describe("the name of a setting that a test varies", () => {
  it("covers every kind of setting the server can vary", () => {
    const source = readFileSync(path.resolve(__dirname, "../../../backend/app/quant/tuning.py"), "utf8");
    const block = source.slice(source.indexOf("TUNABLE_FIELDS"), source.indexOf("SUGGESTED_FACTORS"));
    const fields = [...block.matchAll(/"([a-z_]+)": \(([^)]*)\)/g)].map(([, type, list]) => [type, [...list!.matchAll(/"([a-z_]+)"/g)].map(([, field]) => field)]);
    expect(Object.fromEntries(fields)).toEqual(TUNABLE);
  });

  it.each(SHIPPED)("%s: no block ID and no code word, and no two settings with one name", (_, graph) => {
    for (const t of [ko, en]) {
      const shown = labels(graph, t);
      for (const label of shown) expect(label).not.toMatch(/[a-z0-9]_[a-z0-9]|undefined|연결 안 됨|not connected|다른 블록/i);
      expect(new Set(shown).size, shown.join(" / ")).toBe(shown.length);
      expect(labels(renamed(graph), t)).toEqual(shown);
    }
  });

  it("says which condition a threshold belongs to, and which of two averages a period", () => {
    expect(labels(preset("krx-naver-rsi-30-70"), ko)).toEqual(["14일 RSI 기간(일)", "사는 조건 14일 RSI 기준값", "파는 조건 14일 RSI 기준값"]);
    expect(labels(preset("krx-hyundai-aligned-averages"), ko)).toContain("20일 평균 기간(일)");
    expect(labels(preset("krx-lg-cross-stop-5-take-15"), ko)).toEqual(expect.arrayContaining(["손절", "익절"]));
    expect(settingName({ node_id: "condition_filter_3", field: "threshold" }, null, NO_NAMES, ko)).toBe("기준값");
  });
});

describe("whether a rule follows a trend", () => {
  it("is read from the blocks of every shipped strategy", () => {
    expect(STRATEGY_PRESETS.filter(({ graph }) => followsTrend(graph)).map(({ graph }) => graph.id).sort()).toEqual([
      "krx-doosan-cross-kospi-filter", "krx-gold-relative-strength", "krx-hyundai-aligned-averages", "krx-kia-squeeze-breakout",
      "krx-kosdaq-macd-trailing-stop", "krx-nasdaq-turtle-55-20", "krx-samsung-ai-hybrid", "krx-samsung-sma-cross",
      "krx-semiconductor-52-week-high", "krx-sp500-12-month-momentum", "us-amzn-macd-200-day", "us-avgo-volatility-expansion",
      "us-googl-ema-12-26", "us-nasdaq-200-day-line", "us-nvda-breakout-spy-filter", "us-nvda-macd-trend",
      "us-sp500-efa-dual-momentum", "us-sp500-golden-cross-50-200",
    ]);
  });

  it("does not depend on names", () => {
    const trend = preset("us-nasdaq-200-day-line");
    const dip = preset("krx-naver-rsi-30-70");
    expect(followsTrend({ ...renamed(trend), name: "RSI 과매도 저점 매수", description: "" })).toBe(true);
    expect(followsTrend({ ...renamed(dip), name: "추세 추종", description: "추세를 따라갑니다" })).toBe(false);
  });

  it("stops being one when a fixed target cuts its gains", () => {
    const graph = preset("krx-kosdaq-macd-trailing-stop");
    const capped = { ...graph, nodes: graph.nodes.map((node) => node.type === "position_guard" ? { ...node, config: { ...node.config, take_profit_pct: "0.10" } } : node) };
    expect([followsTrend(graph), followsTrend(capped)]).toEqual([true, false]);
  });
});
