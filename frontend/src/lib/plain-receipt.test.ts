import { describe, expect, it } from "vitest";
import { formatCounterfactualVerdict, formatOutcomeLabel } from "@/lib/plain-receipt";
import type { CounterfactualReport } from "@/lib/receipt-schemas";

const METRICS = {
  final_equity: "10000000",
  return_pct: "0",
  max_drawdown_pct: "0",
  total_fills: 0,
  total_fees: "0",
};

const REPORT: CounterfactualReport = {
  schedule_id: "sched-1",
  workflow_id: "wf-1",
  scenario: "pure_strategy",
  window_start_utc: "2026-12-23T16:00:00+00:00",
  window_end_utc: "2026-12-23T16:05:00+00:00",
  bar_count: 0,
  currency: "KRW",
  capital_basis: "normalized_default",
  ai_replay_fidelity: "no_ai_nodes",
  insufficient_data: true,
  actual_curve: [],
  counterfactual_curve: [],
  actual_metrics: METRICS,
  counterfactual_metrics: METRICS,
  equity_delta: "0",
  return_delta_pct: "0",
  divergences: [],
  intervention_counts: {},
};

describe("formatCounterfactualVerdict", () => {
  it("explains that days before the strategy existed are not compared", () => {
    const ko = formatCounterfactualVerdict(REPORT, "ko");
    expect(ko.tone).toBe("neutral");
    expect(ko.subtext).toContain("전략을 만들기 전 기간은");
    // 16:00 UTC is already the next day in Korea.
    expect(ko.subtext).toContain("비교 시작일(2026-12-24) 이후 쌓인 시세는 0개");

    const en = formatCounterfactualVerdict(REPORT, "en");
    expect(en.subtext).toContain("0 price bars exist since 2026-12-24 (KST)");
  });

  it("credits intervention only when one was recorded", () => {
    const ahead = {
      ...REPORT,
      insufficient_data: false,
      equity_delta: "-90458",
      return_delta_pct: "-0.90",
    };
    const money = "90,458원";
    const none = formatCounterfactualVerdict(ahead, "ko");
    expect(none.headline).toBe(`실제 결과가 전략 복기보다 ${money} (0.9%p) 높았습니다`);
    expect(none.subtext).not.toContain("지켜냈");

    const declined = formatCounterfactualVerdict(
      { ...ahead, intervention_counts: { approval_declined: 1 } },
      "ko",
    );
    expect(declined.headline).toBe(`직접 개입으로 ${money} (0.9%p) 더 지켜냈습니다`);
  });
});

describe("why the order check refused", () => {
  it("names a closed market instead of a limit", () => {
    expect(formatOutcomeLabel("risk_rejected", "ko", "RISK_MARKET_CLOSED").label).toBe("장이 닫혀 막힘");
    expect(formatOutcomeLabel("risk_rejected", "ko", "RISK_SYMBOL_WEIGHT").label).toBe("위험 한도로 막힘");
    expect(formatOutcomeLabel("order_filled", "ko", "RISK_MARKET_CLOSED").label).toBe("체결 완료");
  });
});
