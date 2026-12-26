import { describe, expect, it } from "vitest";

import { BUILTIN_BLOCKS } from "@/lib/workflow-blocks";
import { docFromGraph, insertBlock, updateConfig, type EditorDoc } from "@/lib/workflow-editor";
import { STRATEGY_PRESETS } from "@/lib/workflow-graph";
import { validateDoc } from "@/lib/workflow-validate";

const base = docFromGraph(STRATEGY_PRESETS.find(({ key }) => key === "krx-samsung-ai-hybrid")!.graph);
const check = (doc: EditorDoc) => validateDoc(doc, BUILTIN_BLOCKS);

describe("live strategy checks", () => {
  it("finds nothing wrong with any preset", () => {
    for (const { key, graph } of STRATEGY_PRESETS) expect(check(docFromGraph(graph)), key).toEqual([]);
  });

  it.each([
    ["data", { lookback: "" }, /2부터 2000/, /2 to 2000/],
    ["data", { symbol: { exchange: "KRX", ticker: "" } }, /종목을 선택/, /Choose a stock/],
    ["fast_sma", { period: 0 }, /1부터 500/, /1 to 500/],
    ["signal", { right_node_id: undefined }, /비교할지/, /what to compare/],
    ["signal", { right_node_id: undefined, threshold: "abc" }, /숫자/, /number/],
    ["signal", { left_node_id: "gone" }, /없어진 블록/, /no longer exists/],
    ["signal", { left_node_id: "data" }, /끊겨/, /missing/],
    ["signal", { left_field: "confidence" }, /‘confidence’/, /“confidence”/],
    ["ai_gate", { min_confidence: "1.01" }, /1 이하/, /at most 1/],
    ["sizer", { equity_fraction: "10" }, /0%보다 크고 100% 이하/, /above 0% and at most 100%/],
    ["sizer", { equity_fraction: undefined }, /자산 비중/, /equity/i],
    ["sizer", { sizing_mode: "tranche_of_equity", tranche_fraction: "0.4", max_equity_fraction: "0.30" }, /최대 비중보다/, /cannot exceed/],
    ["intent", { limit_offset_bps: "501" }, /500 이하/, /at most 500/],
  ])("flags %s when %j", (nodeId, changes, ko, en) => {
    const found = check(updateConfig(base, nodeId, changes)).filter((issue) => issue.nodeId === nodeId && issue.severity === "error");
    expect(found.some(({ text }) => ko.test(text.ko) && en.test(text.en)), JSON.stringify(found)).toBe(true);
  });

  it("requires a limit on a guard and accepts the exact boundary", () => {
    const { doc, id } = insertBlock(base, BUILTIN_BLOCKS, { type: "position_guard", after: "signal" });
    const guard = (value: unknown) => check(updateConfig(doc, id, { stop_loss_pct: value })).filter(({ severity }) => severity === "error");
    expect(guard("0.50")).toEqual([]);
    expect(guard("0.500000000000000001")).toHaveLength(1);
    expect(guard("0")).toHaveLength(1);
    expect(guard(undefined)).toHaveLength(1);
  });

  it("adds weights exactly", () => {
    const rebalance = docFromGraph(STRATEGY_PRESETS.find(({ key }) => key === "us-rebalance-50-50")!.graph);
    const weights = (a: string, b: string, c: string) => check(updateConfig(rebalance, "rebalance", {
      target_weights: { "NASDAQ:AAPL": a, "NASDAQ:MSFT": b, "NYSE:O": c },
    }));
    expect(weights("0.1", "0.2", "0.7")).toEqual([]);
    expect(weights("0.1", "0.2", "0.70000000000000001")).toMatchObject([{ nodeId: "rebalance", severity: "error" }]);
  });

  it("warns, without blocking, when a strategy would quietly do nothing", () => {
    expect(check(updateConfig(base, "slow_sma", { period: 50 }))).toMatchObject([{ nodeId: "slow_sma", severity: "warning" }]);
    const { doc, id } = insertBlock(base, BUILTIN_BLOCKS, { type: "indicator", after: "data" });
    expect(check(doc)).toMatchObject([{ nodeId: id, severity: "warning" }]);
  });

  it("reports an empty canvas and a loop on the strategy itself", () => {
    expect(check({ ...base, nodes: [], edges: [] })).toMatchObject([{ nodeId: null, severity: "error" }]);
    const looped = { ...base, edges: [...base.edges, { id: "back", source: "sizer", target: "signal" }] };
    expect(check(looped).some(({ nodeId, text }) => nodeId === null && /loop/.test(text.en))).toBe(true);
  });
});
