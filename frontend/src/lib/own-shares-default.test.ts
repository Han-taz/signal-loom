import { describe, expect, it } from "vitest";

import { cooldownParts } from "@/lib/rule-text";
import { docFromGraph } from "@/lib/workflow-editor";
import { STRATEGY_PRESETS } from "@/lib/workflow-graph";
import { translateStrategy } from "@/lib/plain-strategy";

/** The server fills in these two settings when a saved rule does not have them. */
describe("settings a saved rule leaves out", () => {
  const graph = structuredClone(STRATEGY_PRESETS[0]!.graph);
  for (const { config } of graph.nodes) delete config.own_shares_only;

  it("sells only the strategy's own shares", () => {
    expect(translateStrategy(graph, "ko").sell).toContain("이 전략이 산 주식을 모두 팔아요");
    const sizer = graph.nodes.find(({ type }) => type === "position_sizer")!;
    sizer.config.own_shares_only = false;
    expect(translateStrategy(graph, "ko").sell).toContain("직접 산 주식까지 모두 팔아요");
  });

  it.each([[{}, "3"], [{ reentry_cooldown_bars: 0 }, "0"]])("waits after a sale and never buys back on the day of a stop: %o", (config, days) => {
    const doc = docFromGraph(graph);
    const guard = { ...doc.nodes[0]!, data: { ...doc.nodes[0]!.data, nodeType: "position_guard", config } };
    const words = cooldownParts({ doc, ko: true, names: new Map(), traded: null }, guard).map(({ text }) => text).join(" ");
    expect(words).toContain("판 날은 다시 사지 않고");
    expect(words).toContain(days);
  });
});
