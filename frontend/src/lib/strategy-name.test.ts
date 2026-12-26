import { describe, expect, it } from "vitest";

import { freeName, staleName } from "@/lib/strategy-name";
import { docFromGraph } from "@/lib/workflow-editor";
import { STRATEGY_PRESETS } from "@/lib/workflow-graph";

const node = (nodeType: string, config: Record<string, unknown>) => ({ data: { nodeType, config } }) as Parameters<typeof staleName>[1][number];
const average = (period: number) => [node("ohlcv_data", { lookback: 200 }), node("indicator", { indicator: "sma", period }), node("condition_filter", { operator: "gt" })];

describe("a name that no longer says the rule", () => {
  it("offers the new number in the owner's own words", () => {
    const name = "코스피200 ETF가 200일선 위일 때만 보유";
    expect(staleName(name, average(200), ["KODEX 200"])).toBeNull();
    expect(staleName(name, average(120), ["KODEX 200"])).toEqual({ missing: ["200"], corrected: "코스피200 ETF가 120일선 위일 때만 보유" });
  });

  it("reads RSI levels and percentages, and does not guess between two new numbers", () => {
    const rsi = (threshold: string) => [node("indicator", { indicator: "rsi", period: 14 }), node("condition_filter", { threshold }), node("position_guard", { stop_loss_pct: "0.07" })];
    expect(staleName("삼성전자 RSI 30 이하 매수, 손절 7%", rsi("30"), [])).toBeNull();
    expect(staleName("삼성전자 RSI 30 이하 매수, 손절 7%", rsi("25"), [])?.corrected).toBe("삼성전자 RSI 25 이하 매수, 손절 7%");
    expect(staleName("삼성전자 손절 5%", rsi("30"), [])).toEqual({ missing: ["5"], corrected: null });
    expect(staleName("5·20일선 골든크로스", [...average(10), ...average(30)], [])).toEqual({ missing: ["5", "20"], corrected: null });
  });

  it("corrects a number that a description says twice", () => {
    expect(staleName("KODEX 200이 200일선 위면 사고 200일선 아래면 팔아", average(120), ["KODEX 200"]))
      .toEqual({ missing: ["200"], corrected: "KODEX 200이 120일선 위면 사고 120일선 아래면 팔아" });
  });

  it("ignores numbers in the stock's own name", () => {
    expect(staleName("KODEX 200 5일선", average(5), ["KODEX 200"])).toBeNull();
  });

  it.each(STRATEGY_PRESETS.map(({ graph }) => [graph.name, graph] as const))("accepts the shipped strategy %s", (name, graph) => {
    expect(staleName(name, docFromGraph(graph).nodes, [])).toBeNull();
  });

  it("numbers a name that is taken", () => {
    expect(freeName("a", new Set(["a", "a 2"]))).toBe("a 3");
  });
});
