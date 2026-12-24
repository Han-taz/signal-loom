import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { NodeInspector } from "@/components/studio/NodeInspector";
import { I18nProvider } from "@/design-system/i18n";
import { BUILTIN_BLOCKS, defaultConfig } from "@/lib/workflow-blocks";
import { portStates } from "@/lib/workflow-editor";
import { STRATEGY_PRESETS, workflowGraphToFlow, type StrategyFlowNode } from "@/lib/workflow-graph";

afterEach(cleanup);

it.each([
  ["ohlcv_data", "조회 기간 (봉)", "lookback", "42", 42],
  ["indicator", "지표 기간 (봉)", "period", "9", 9],
  ["condition_filter", "비교 조건", "operator", "lte", "lte"],
  ["ai_signal", "최소 확신도 (0~1)", "min_confidence", "0.75", "0.75"],
  ["position_sizer", "자산 비중 (0~1)", "equity_fraction", "0.1250", "0.1250"],
  ["order_intent", "주문유형", "order_kind", "limit", "limit"],
  ["rebalance_allocator", "허용 편차 (0~0.5)", "drift_threshold", "0.0130", "0.0130"],
] as const)("commits %s fields without applying JSON", (type, label, key, input, expected) => {
  const nodes = STRATEGY_PRESETS.flatMap(({ graph }) => workflowGraphToFlow(graph).nodes);
  const node = nodes.find((item) => item.data.nodeType === type)!;
  const update = vi.fn();
  const { container } = render(
    <I18nProvider>
      <NodeInspector node={node} onDeleteNode={vi.fn()} onUpdateConfig={update} />
    </I18nProvider>,
  );
  expect(container.querySelector("textarea")).toBeNull();
  fireEvent.change(screen.getByLabelText(label), { target: { value: input } });
  expect(update).toHaveBeenCalledWith(node.id, { ...node.data.config, [key]: expected });
  expect(screen.getByText("고급 JSON 보기").closest("details")).not.toHaveAttribute("open");
});

it("lets users pick any discovered LiteLLM model or enter a custom model for ai_signal", () => {
  const nodes = STRATEGY_PRESETS.flatMap(({ graph }) => workflowGraphToFlow(graph).nodes);
  const aiNode = nodes.find((item) => item.data.nodeType === "ai_signal")!;
  const update = vi.fn();
  render(
    <I18nProvider>
      <NodeInspector
        node={aiNode}
        llmModels={{
          configured: true,
          default_model: "solar-pro4",
          models: ["solar-pro4", "anthropic/claude-sonnet-4-6", "qwen3.8-flash-next-iq3_xxs"],
        }}
        onDeleteNode={vi.fn()}
        onUpdateConfig={update}
      />
    </I18nProvider>,
  );

  const select = screen.getByTestId("ai-model-select");
  fireEvent.change(select, { target: { value: "anthropic/claude-sonnet-4-6" } });
  expect(update).toHaveBeenCalledWith(aiNode.id, {
    ...aiNode.data.config,
    model: "anthropic/claude-sonnet-4-6",
  });

  fireEvent.change(select, { target: { value: "__custom__" } });
  const customInput = screen.getByTestId("ai-model-custom-input");
  fireEvent.change(customInput, { target: { value: "deepseek-ai/deepseek-v4.1-flash-1017" } });
  expect(update).toHaveBeenLastCalledWith(aiNode.id, {
    ...aiNode.data.config,
    model: "deepseek-ai/deepseek-v4.1-flash-1017",
  });
});

function openBlock(type: string, config: Record<string, unknown>) {
  const { nodes, edges } = workflowGraphToFlow(STRATEGY_PRESETS[0]!.graph);
  const node: StrategyFlowNode = {
    id: "new", type: "strategyNode", position: { x: 0, y: 0 },
    data: { nodeType: type, label: "new", category: "signal", config },
  };
  const { id, name, description, execution_policy } = STRATEGY_PRESETS[0]!.graph;
  const doc = { meta: { id, name, description, execution_policy }, nodes: [...nodes, node], edges };
  const update = vi.fn();
  const setSources = vi.fn();
  render(
    <I18nProvider>
      <NodeInspector node={node} ports={portStates(doc, BUILTIN_BLOCKS, "new")} onDeleteNode={vi.fn()}
        onUpdateConfig={update} onSetSources={setSources} />
    </I18nProvider>,
  );
  return { update, setSources };
}

it.each([
  ["손절 기준 (0~0.5, 비우면 끔)", "stop_loss_pct", "0.08"],
  ["익절 기준 (0~5, 비우면 끔)", "take_profit_pct", "0.2"],
  ["고점 대비 추적 손절 (0~0.5, 비우면 끔)", "trailing_stop_pct", "0.1"],
  ["청산 후 재진입 대기 (봉)", "reentry_cooldown_bars", 3],
])("edits the guard's %s", (label, key, value) => {
  const { update } = openBlock("position_guard", defaultConfig("position_guard"));
  fireEvent.change(screen.getByLabelText(label), { target: { value: String(value) } });
  expect(update).toHaveBeenCalledWith("new", { stop_loss_pct: "0.05", [key]: value });
});

it("turns a guard limit off by emptying it", () => {
  const { update } = openBlock("position_guard", { stop_loss_pct: "0.05", take_profit_pct: "0.2" });
  fireEvent.change(screen.getByLabelText("손절 기준 (0~0.5, 비우면 끔)"), { target: { value: "" } });
  expect(update).toHaveBeenCalledWith("new", { take_profit_pct: "0.2" });
});

it("picks the gate's signals and rules", () => {
  const { update, setSources } = openBlock("logic_gate", defaultConfig("logic_gate"));
  fireEvent.click(screen.getByLabelText("매매 조건 · signal"));
  expect(setSources).toHaveBeenCalledWith("new", "source_node_ids", ["signal"]);
  fireEvent.change(screen.getByLabelText("통과 조건"), { target: { value: "or" } });
  expect(update).toHaveBeenLastCalledWith("new", expect.objectContaining({ operator: "or" }));
  fireEvent.change(screen.getByLabelText("매도 신호 처리"), { target: { value: "all" } });
  expect(update).toHaveBeenLastCalledWith("new", expect.objectContaining({ bearish_policy: "all" }));
});

it("switches sizing to buying in steps with every setting that mode needs", () => {
  const { update } = openBlock("position_sizer", defaultConfig("position_sizer"));
  fireEvent.change(screen.getByLabelText("수량 계산 방식"), { target: { value: "tranche_of_equity" } });
  expect(update).toHaveBeenCalledWith("new", {
    sizing_mode: "tranche_of_equity", tranche_fraction: "0.10", max_equity_fraction: "0.30",
    min_drop_from_avg_cost_pct: "0.05", exit_on_bearish: true,
  });
});

it("stores a filing time as UTC", () => {
  const { update } = openBlock("disclosure_replay", defaultConfig("disclosure_replay"));
  fireEvent.change(screen.getByLabelText("공시 시각 (UTC)"), { target: { value: "2026-11-02T09:30" } });
  expect(update).toHaveBeenCalledWith("new", expect.objectContaining({ filed_at_utc: "2026-11-02T09:30:00Z" }));
});

it("offers only blocks that fit an input", () => {
  const { setSources } = openBlock("position_sizer", defaultConfig("position_sizer"));
  const input = screen.getByLabelText("입력 노드");
  expect([...input.querySelectorAll("option")].map(({ value }) => value)).toEqual(["", "signal"]);
  fireEvent.change(input, { target: { value: "signal" } });
  expect(setSources).toHaveBeenCalledWith("new", "signal_node_id", ["signal"], {});
});
