import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";

import { TradingProvider } from "@/components/frame/trading";
import { BlockSettings } from "@/components/strategy/BlockSettings";
import { I18nProvider } from "@/design-system/i18n";
import { BUILTIN_BLOCKS, defaultConfig } from "@/lib/workflow-blocks";
import { docFromGraph, portStates } from "@/lib/workflow-editor";
import { STRATEGY_PRESETS, type StrategyFlowNode } from "@/lib/workflow-graph";
import { fakeClient } from "@/test/fake-server";

afterEach(cleanup);

/** Opens the settings of one more block beside the first preset. */
function open(type: string, config: Record<string, unknown> = defaultConfig(type)) {
  const base = docFromGraph(STRATEGY_PRESETS[0]!.graph);
  const node: StrategyFlowNode = { id: "new", type: "strategyNode", position: { x: 0, y: 0 }, data: { nodeType: type, label: "new", category: "signal", config } };
  const doc = { ...base, nodes: [...base.nodes, node] };
  const spies = { onUpdate: vi.fn(), onSetSources: vi.fn(), onNeedHistory: vi.fn() };
  const { client } = fakeClient((path) => path === "/quant/formula/check" ? { ok: true, canonical: "x", warm_up: 90, uses_all_history: false, error: null } : undefined);
  render(
    <I18nProvider><TradingProvider apiClient={client} pollIntervalMs={0}>
      <BlockSettings node={node} catalog={BUILTIN_BLOCKS} ports={portStates(doc, BUILTIN_BLOCKS, "new")} issues={[]} names={new Map()} blockNames={new Map([["signal", "사는 조건: RSI(14) 30 이하"]])}
        llmModels={{ configured: true, default_model: "solar", models: ["solar", "anthropic/claude-sonnet-4-6"] }} onRefreshModels={vi.fn()}
        onReplaceConfig={vi.fn()} onDuplicate={vi.fn()} onDelete={vi.fn()} onClose={vi.fn()} {...spies} />
    </TradingProvider></I18nProvider>,
  );
  const type_ = (label: string | RegExp, value: string) => {
    const field = screen.getByLabelText(label);
    fireEvent.focus(field);
    fireEvent.change(field, { target: { value } });
  };
  return { ...spies, type: type_ };
}

it.each([
  ["ohlcv_data", "불러올 일봉 수", "42", { lookback: 42 }],
  ["indicator", "기간 (거래일)", "9", { period: 9 }],
  ["condition_filter", "비교", "lte", { operator: "lte" }],
  ["formula_condition", "아니면", "neutral", { else_direction: "neutral" }],
  ["ai_signal", "최소 확신도", "75", { min_confidence: "0.75" }],
  ["position_sizer", "계좌 비중", "12.5", { equity_fraction: "0.125" }],
  ["order_intent", "살 때 주문 방식 (팔 때는 항상 시장가)", "limit", { order_kind: "limit" }],
  ["rebalance_allocator", "이만큼 벗어나면 맞추기 (%p)", "1.3", { drift_threshold: "0.013" }],
  ["universe_rank", "보유할 종목 수", "2", { top_n: 2 }],
  ["universe_rank", "다시 고르는 때", "weekly", { cadence: "weekly" }],
  ["position_guard", "손절 (비우면 끔)", "8", { stop_loss_pct: "0.08" }],
  ["position_guard", "손절 (비우면 끔)", "", { stop_loss_pct: undefined }],
  ["position_guard", "익절 (비우면 끔)", "20", { take_profit_pct: "0.2" }],
  ["position_guard", "고점 대비 추적 손절 (비우면 끔)", "10", { trailing_stop_pct: "0.1" }],
  ["position_guard", "판 뒤 다시 사기까지 (거래일)", "5", { reentry_cooldown_bars: 5 }],
  ["logic_gate", "통과 조건", "or", { operator: "or" }],
  ["logic_gate", "파는 때", "all", { bearish_policy: "all" }],
  ["disclosure_replay", "공시 시각 (한국 시간)", "2026-11-02T09:30", { filed_at_utc: "2026-11-02T00:30:00.000Z" }],
])("%s: %s = %s", (block, label, value, expected) => {
  const { type, onUpdate } = open(block);
  type(label, value);
  expect(onUpdate).toHaveBeenLastCalledWith(expected);
});

it("keeps the last good number while a wrong one is typed", () => {
  const { type, onUpdate } = open("indicator");
  type("기간 (거래일)", "9a");
  expect(onUpdate).not.toHaveBeenCalled();
  expect(screen.getByLabelText("기간 (거래일)")).toHaveAttribute("aria-invalid", "true");
});

it.each([
  ["tranche_of_equity", { tranche_fraction: "0.10", max_equity_fraction: "0.30", min_drop_from_avg_cost_pct: "0.05", equity_fraction: undefined }],
  ["volatility_target", { target_volatility: "0.10", max_equity_fraction: "0.20", volatility_lookback: 60, equity_fraction: undefined }],
])("switches sizing to %s with every setting that mode needs, and drops the others", (mode, expected) => {
  const { type, onUpdate } = open("position_sizer");
  type("크기 방식", mode);
  expect(onUpdate).toHaveBeenCalledWith(expect.objectContaining({ sizing_mode: mode, ...expected }));
});

it("lets an AI check use any connected model or one typed by hand", () => {
  const { type, onUpdate } = open("ai_signal");
  type("AI 모델", "anthropic/claude-sonnet-4-6");
  expect(onUpdate).toHaveBeenLastCalledWith({ model: "anthropic/claude-sonnet-4-6" });
  type("AI 모델", "__custom__");
  type("모델 이름", "deepseek-ai/deepseek-v4.1");
  expect(onUpdate).toHaveBeenLastCalledWith({ model: "deepseek-ai/deepseek-v4.1" });
});

it("offers only blocks that fit an input", () => {
  const { type, onSetSources } = open("position_sizer");
  const input = screen.getByLabelText("따르는 신호");
  expect([...input.querySelectorAll("option")].map(({ value }) => value)).toEqual(["", "signal"]);
  type("따르는 신호", "signal");
  expect(onSetSources).toHaveBeenCalledWith("signal_node_id", ["signal"], {});
});

it("picks the signals of a group", () => {
  const { onSetSources } = open("logic_gate");
  fireEvent.click(screen.getByLabelText("사는 조건: RSI(14) 30 이하"));
  expect(onSetSources).toHaveBeenCalledWith("source_node_ids", ["signal"]);
});

it("does not show a note that the sentence reader wrote", () => {
  open("condition_filter", { ...defaultConfig("condition_filter"), rationale: "entry[0]: sma(200) gt" });
  expect(screen.getByLabelText("메모 (주문 기록에 남음)")).toHaveValue("");
});

it("asks for the history a formula needs", async () => {
  const { onNeedHistory } = open("formula_condition");
  await vi.waitFor(() => expect(onNeedHistory).toHaveBeenCalledWith(90));
});
