import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { NodeInspector } from "@/components/studio/NodeInspector";
import { I18nProvider } from "@/design-system/i18n";
import { STRATEGY_PRESETS, workflowGraphToFlow } from "@/lib/workflow-graph";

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
