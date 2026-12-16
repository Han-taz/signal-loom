import { describe, expect, it } from "vitest";

import { differenceMoney, percent, productMoney, ratio } from "@/lib/format";
import { signalEvidence, translateStrategy } from "@/lib/plain-strategy";
import { STRATEGY_PRESETS } from "@/lib/workflow-graph";

describe("plain strategy rules", () => {
  it("describes all presets in both languages, including the actual 45/45 targets", () => {
    const [samsung, apple, pair] = STRATEGY_PRESETS.map(({ graph }) => graph);
    expect(translateStrategy(samsung!, "ko").summary).toMatch(/삼성전자.*2일.*5일.*60%/);
    expect(translateStrategy(samsung!, "en").sell).toMatch(/2-day.*at or below.*5-day/);
    expect(translateStrategy(apple!, "ko").buy).toMatch(/3일.*1.5%/);
    expect(translateStrategy(apple!, "en").summary).toMatch(/Apple.*3-day.*1.5%.*50%/);
    expect(translateStrategy(pair!, "ko").size).toMatch(/애플 45%.*마이크로소프트 45%/);
    expect(translateStrategy(pair!, "en").buy).toMatch(/3 percentage points/);
  });

  it("uses edges and edited parameters rather than preset names, ids or rationale", () => {
    const graph = structuredClone(STRATEGY_PRESETS[1]!.graph);
    const indicator = graph.nodes[1]!;
    indicator.id = "renamed";
    for (const edge of graph.edges) {
      if (edge.source === "mom") edge.source = indicator.id;
      if (edge.target === "mom") edge.target = indicator.id;
    }
    indicator.config.period = 9;
    Object.assign(graph.nodes[2]!.config, { left_node_id: indicator.id, operator: "lte", threshold: "-0.003456" });
    Object.assign(graph.nodes[3]!.config, { equity_fraction: "0.20105", exit_on_bearish: false });
    expect(translateStrategy(graph, "en").buy).toContain("9-day return is at or below -0.3456%");
    expect(translateStrategy(graph, "ko").buy).toMatch(/9일.*-0.3456% 이하/);
    expect(translateStrategy(graph, "ko").size).toContain("20.105%");
    expect(translateStrategy(graph, "en").sell).toContain("No automatic sale");
    graph.edges.pop();
    expect(translateStrategy(graph, "ko").supported).toBe(false);
    expect(translateStrategy(graph, "en").summary).not.toContain("Apple");
  });

  it("does not invent rules for incomplete, malformed or custom execution paths", () => {
    const graph = structuredClone(STRATEGY_PRESETS[0]!.graph);
    graph.nodes[4]!.config.equity_fraction = "not a decimal";
    expect(translateStrategy(graph, "en").supported).toBe(false);
    graph.nodes[4]!.config.equity_fraction = "1.01";
    expect(translateStrategy(graph, "ko").supported).toBe(false);
    graph.nodes[4]!.config.equity_fraction = "0.6";
    graph.nodes[0]!.config.lookback = 3;
    expect(translateStrategy(graph, "ko").supported).toBe(false);
    graph.nodes[0]!.config.lookback = 20;
    graph.nodes[5]!.config.order_kind = "unexpected";
    expect(translateStrategy(graph, "en").supported).toBe(false);
    graph.nodes[5]!.config.order_kind = "market";
    graph.nodes[3]!.config.else_direction = "neutral";
    expect(translateStrategy(graph, "ko").sell).toContain("자동으로 팔지 않아요");
    graph.nodes[1]!.type = "custom_signal";
    expect(translateStrategy(graph, "en").supported).toBe(false);
  });

  it("translates fixed share targets, flipped directions and actual momentum on the signal date", () => {
    const { graph, sampleBars } = structuredClone(STRATEGY_PRESETS[1]!);
    Object.assign(graph.nodes[3]!.config, { sizing_mode: "fixed_qty", fixed_quantity: "15" });
    Object.assign(graph.nodes[2]!.config, { emit_direction: "bearish", else_direction: "bullish" });
    const rules = translateStrategy(graph, "en");
    expect(rules.size).toBe("up to 15 shares");
    expect(rules.buy).toContain("at or below 1.5%");
    expect(rules.sell).toContain("above 1.5%");
    const fill = { symbol: sampleBars[4]!.symbol, filled_at_utc: sampleBars[4]!.timestamp_utc };
    expect(signalEvidence(rules, sampleBars, fill, "next_open", "USD", "en")).toBe("2026-11-04 · 3-day return -0.40404%");
    expect(signalEvidence(rules, sampleBars, fill, "same_close", "USD", "ko")).toBe("2026-11-05 · 3일 수익률 2.035623%");
    expect(signalEvidence(rules, [], fill, "same_close", "USD", "en")).toBeNull();
    expect(ratio(-1n, 200_000_000n)).toBe("-0.00000001");
    expect(() => ratio(1n, 0n)).toThrow(RangeError);
  });

  it("rounds only for display, beyond binary safe precision", () => {
    expect(percent("0.001234567890123456789")).toBe("0.1234567890123456789%");
    expect(productMoney("9007199254740993.025", "0.20", "USD")).toBe("$1,801,439,850,948,198.61");
    expect(differenceMoney("9007199254740993.004", "9007199254740992.995", "USD")).toBe("+$0.01");
    expect(differenceMoney("9999999.4999", "10000000", "KRW")).toBe("-1 KRW");
  });
});
