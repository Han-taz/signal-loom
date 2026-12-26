import { vi } from "vitest";

import type { StrategyTabProps } from "@/components/strategy/strategy-tabs";
import hyundai from "@/lib/fixtures/quant-hyundai.json";
import type { CounterfactualReport } from "@/lib/receipt-schemas";
import { STRATEGY_PRESETS } from "@/lib/workflow-graph";
import type { StrategySchedule, WorkflowGraph } from "@/lib/workflow-schemas";
import { NOW } from "@/test/fake-server";

/** Answers of a real server for one library strategy on ten years of real prices, with thinned curves. */
export const QUANT = hyundai;
export const WORKFLOW = "krx-hyundai-aligned-averages";

export function presetGraph(id: string): WorkflowGraph {
  const found = STRATEGY_PRESETS.find(({ graph }) => graph.id === id);
  if (!found) throw new Error(`No preset ${id}`);
  return found.graph;
}

export function tabProps(patch: Partial<StrategyTabProps> = {}): StrategyTabProps {
  return {
    workflowId: WORKFLOW, graph: presetGraph(WORKFLOW), revision: 1, dirty: false, errorCount: 0,
    save: vi.fn(async () => true), edit: vi.fn(), showRule: vi.fn(), refresh: vi.fn(async () => undefined), ...patch,
  };
}

export function schedule(patch: Partial<StrategySchedule> = {}): StrategySchedule {
  return {
    schedule_id: `paper-${WORKFLOW}`, workflow_id: WORKFLOW, name: "현대차", enabled: true, interval_seconds: 300, market_hours_only: true,
    execution_policy: "AUTO", last_run_at_utc: null, last_status: null, last_error: null, created_at_utc: NOW, updated_at_utc: NOW, ...patch,
  };
}

export const COUNTERFACTUAL: CounterfactualReport = {
  schedule_id: "sched-rsi",
  workflow_id: "wf-rsi",
  scenario: "pure_strategy",
  window_start_utc: "2026-12-01T00:00:00+00:00",
  window_end_utc: "2026-12-14T00:00:00+00:00",
  bar_count: 3,
  currency: "KRW",
  capital_basis: "recorded_account_equity",
  ai_replay_fidelity: "no_ai_nodes",
  insufficient_data: false,
  actual_curve: [
    { timestamp_utc: "2026-12-01T06:30:00+00:00", equity: "10000000", cash: "10000000", drawdown_pct: "0" },
    { timestamp_utc: "2026-12-07T06:30:00+00:00", equity: "10000000", cash: "10000000", drawdown_pct: "0" },
    { timestamp_utc: "2026-12-14T06:30:00+00:00", equity: "10000000", cash: "10000000", drawdown_pct: "0" },
  ],
  counterfactual_curve: [
    { timestamp_utc: "2026-12-01T06:30:00+00:00", equity: "10000000", cash: "9000000", drawdown_pct: "0" },
    { timestamp_utc: "2026-12-07T06:30:00+00:00", equity: "10250000", cash: "9000000", drawdown_pct: "0" },
    { timestamp_utc: "2026-12-14T06:30:00+00:00", equity: "10500000", cash: "9000000", drawdown_pct: "0" },
  ],
  actual_metrics: {
    final_equity: "10000000",
    return_pct: "0",
    max_drawdown_pct: "0",
    total_fills: 0,
    total_fees: "0",
  },
  counterfactual_metrics: {
    final_equity: "10500000",
    return_pct: "5.00",
    max_drawdown_pct: "0",
    total_fills: 1,
    total_fees: "150",
  },
  equity_delta: "500000",
  return_delta_pct: "5.00",
  divergences: [
    {
      timestamp_utc: "2026-12-01T06:30:00+00:00",
      symbol: { exchange: "KRX", ticker: "005930" },
      divergence_kind: "approval_declined",
      linked_receipt_id: "rcpt-risk-00000002",
      description_ko: "2026-12-01 005930 매수 10주 승인을 거절했습니다.",
      description_en: "Declined BUY 10 sh approval for 005930 on 2026-12-01.",
      estimated_pnl_impact: "500000",
    },
  ],
  intervention_counts: { approval_declined: 1 },
};
