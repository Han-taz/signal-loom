import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { RobustnessCard } from "@/components/studio/RobustnessCard";
import {
  STRATEGY_DNA_STARTER_CHIPS,
  StrategyDnaBar,
} from "@/components/studio/StrategyDnaBar";
import { compileStrategyDna } from "@/lib/strategy-dna-api";
import type {
  RobustnessReport,
  StrategyDnaCompileResponse,
  StrategySpec,
} from "@/lib/strategy-dna-schemas";

afterEach(cleanup);

const SAMPLE_SPEC: StrategySpec = {
  schema_version: 1,
  id: "dna-nvda-drawdown",
  name: "엔비디아 Strategy DNA",
  description: "NVDA dip strategy",
  symbol: { exchange: "NASDAQ", ticker: "NVDA" },
  execution_policy: "APPROVAL_REQUIRED",
  order_kind: "limit",
  entry: {
    logic: "all",
    conditions: [
      {
        kind: "indicator_threshold",
        indicator: "drawdown_pct",
        period: 20,
        operator: "lte",
        threshold: "-0.0500",
      },
    ],
  },
  regime_filter: {
    benchmark_symbol: { exchange: "AMEX", ticker: "SPY" },
    indicator: "sma",
    period: 200,
    operator: "gt",
    on_fail: "pause_buys",
  },
  exit: null,
  position_guard: {
    stop_loss_pct: "0.0700",
    take_profit_pct: "0.1500",
    trailing_stop_pct: null,
    reentry_cooldown_bars: 3,
  },
  sizing: {
    mode: "tranche_of_equity",
    tranche_fraction: "0.1000",
    max_equity_fraction: "0.3000",
    min_drop_between_tranches_pct: "0.0500",
  },
  ai_guard: null,
};

const SAMPLE_COMPILE_RESPONSE: StrategyDnaCompileResponse = {
  status: "compiled",
  source: "rule_fallback",
  spec: SAMPLE_SPEC,
  graph: {
    schema_version: 1,
    id: SAMPLE_SPEC.id,
    name: SAMPLE_SPEC.name,
    description: SAMPLE_SPEC.description,
    execution_policy: "APPROVAL_REQUIRED",
    nodes: [
      {
        id: "dna_data_primary",
        type: "ohlcv_data",
        config: { symbol: { exchange: "NASDAQ", ticker: "NVDA" }, lookback: 30 },
        ui_position: { x: 40, y: 80 },
      },
    ],
    edges: [],
  },
  summary_ko: "엔비디아(NASDAQ:NVDA) · 진입: 20일 고점 대비 -5% 이하 · 보호: 손절 -7%, 익절 +15%",
  warnings: ["AI 미연결 상태라 규칙 파서로 변환했어요."],
  diff: [],
  required_warmup_bars: 200,
  suggestions: [],
};

function makeReport(grade: RobustnessReport["grade"]): RobustnessReport {
  return {
    spec_id: SAMPLE_SPEC.id,
    symbol: SAMPLE_SPEC.symbol,
    currency: "USD",
    data_source: "broker",
    evaluated_bars: 120,
    warmup_bars: 200,
    grade,
    full_return_pct: grade === "robust" ? "12.4000" : "-4.2000",
    full_max_drawdown_pct: grade === "robust" ? "6.1000" : "22.5000",
    full_total_fills: 8,
    full_closed_trades: 4,
    full_win_rate_pct: "75.0000",
    in_sample_return_pct: "14.5000",
    in_sample_max_drawdown_pct: "5.0000",
    in_sample_fills: 5,
    out_of_sample_return_pct: grade === "robust" ? "8.2000" : "-7.8000",
    out_of_sample_max_drawdown_pct: "7.2000",
    out_of_sample_fills: 3,
    benchmark_return_pct: "9.1000",
    benchmark_max_drawdown_pct: "11.4000",
    excess_return_vs_benchmark_pct: grade === "robust" ? "3.3000" : "-13.3000",
    perturbation_outcomes: [
      {
        label: "entry_period_-20%",
        total_return_pct: "11.1000",
        max_drawdown_pct: "6.4000",
        total_fills: 8,
        passed: true,
      },
      {
        label: "entry_period_+20%",
        total_return_pct: "10.2000",
        max_drawdown_pct: "6.9000",
        total_fills: 6,
        passed: grade === "robust",
      },
    ],
    perturbation_pass_ratio: grade === "robust" ? "1.0000" : "0.5000",
    diagnostics_ko: [
      "전반기(60%) +14.50% vs 후반기(40%) -7.80% · 총 체결 8건",
    ],
    suggested_refinements: [
      {
        label_ko: "이런 하락장엔 매수 멈추기",
        instruction: "이런 하락장엔 매수 멈추기",
        reason_ko: "S&P500(SPY) 200일선 아래에서 신규 매수를 중단합니다.",
      },
      {
        label_ko: "손절선 -5%로 줄이기",
        instruction: "손절선 -5%로 줄이기",
        reason_ko: "급락 손실 폭을 -5%로 제한합니다.",
      },
    ],
    evaluated_at_utc: "2026-12-18T12:00:00Z",
  };
}

describe("StrategyDnaBar & RobustnessCard", () => {
  it("compiles via starter chip, shows offline rule_fallback banner, and applies follow-up refinements with diff pills", async () => {
    const onCompiled = vi.fn();
    const onCompileRequest = vi.fn().mockResolvedValue(SAMPLE_COMPILE_RESPONSE);
    const refinedResponse: StrategyDnaCompileResponse = {
      ...SAMPLE_COMPILE_RESPONSE,
      diff: [
        {
          field: "position_guard.stop_loss_pct",
          label_ko: "손절선",
          before: "-7%",
          after: "-5%",
        },
      ],
      summary_ko: "엔비디아(NASDAQ:NVDA) · 보호: 손절 -5%, 익절 +15%",
    };
    const onRefineRequest = vi.fn().mockResolvedValue(refinedResponse);

    render(
      <StrategyDnaBar
        onCompiled={onCompiled}
        onCompileRequest={onCompileRequest}
        onRefineRequest={onRefineRequest}
      />,
    );

    expect(screen.getByTestId("dna-policy-badge")).toHaveTextContent(
      "APPROVAL_REQUIRED",
    );

    // Click first starter chip
    fireEvent.click(screen.getByTestId("dna-starter-chip-0"));

    await waitFor(() => {
      expect(onCompileRequest).toHaveBeenCalledWith(
        STRATEGY_DNA_STARTER_CHIPS[0]?.prompt,
      );
    });

    // Offline fail-soft banner & compiled summary appear
    expect(screen.getByTestId("dna-fallback-banner")).toHaveTextContent(
      "AI 미연결 상태라 규칙 파서로 변환했어요",
    );
    expect(screen.getByTestId("dna-active-summary")).toHaveTextContent(
      "NASDAQ:NVDA",
    );
    expect(onCompiled).toHaveBeenCalledWith(SAMPLE_COMPILE_RESPONSE);

    // Submit follow-up refinement
    const refineInput = screen.getByLabelText("후속 수정 지시");
    fireEvent.change(refineInput, { target: { value: "손절선 -5%로 줄이기" } });
    fireEvent.click(screen.getByTestId("dna-refine-btn"));

    await waitFor(() => {
      expect(onRefineRequest).toHaveBeenCalledWith(
        SAMPLE_SPEC,
        "손절선 -5%로 줄이기",
      );
    });

    const pill = screen.getByTestId("dna-diff-pill");
    expect(pill).toHaveTextContent("손절선");
    expect(pill).toHaveTextContent("-7%");
    expect(pill).toHaveTextContent("-5%");
  });

  it.each([
    ["robust", "안정적"],
    ["caution", "주의 필요"],
    ["overfit_risk", "과최적화 의심"],
  ] as const)(
    "renders traffic-light robustness badge (%s -> %s), 3 deterministic proof rows, and 1-click refinement chip",
    (grade, expectedLabel) => {
      const onApplyRefinement = vi.fn();
      render(
        <RobustnessCard
          report={makeReport(grade)}
          onApplyRefinement={onApplyRefinement}
        />,
      );

      expect(screen.getByTestId("robustness-grade-badge")).toHaveTextContent(
        expectedLabel,
      );
      expect(screen.getByTestId("robustness-proof-split")).toHaveTextContent(
        "전반기(60%) vs 후반기(40%)",
      );
      expect(
        screen.getByTestId("robustness-proof-perturbation"),
      ).toHaveTextContent("±20% 파라미터 민감도");
      expect(
        screen.getByTestId("robustness-proof-benchmark"),
      ).toHaveTextContent("단순 보유(Buy & Hold) 비교");

      fireEvent.click(screen.getByTestId("robustness-refine-chip-0"));
      expect(onApplyRefinement).toHaveBeenCalledWith("이런 하락장엔 매수 멈추기");
    },
  );

  it("validates API responses strictly with Zod at the wire boundary", async () => {
    const badFetch = vi.fn().mockResolvedValue(
      new Response(JSON.stringify({ status: "compiled", source: "bad_source" }), {
        status: 200,
        headers: { "content-type": "application/json" },
      }),
    );

    await expect(
      compileStrategyDna(
        { prompt: "엔비디아 고점 대비 5% 하락 시 매수" },
        { fetchImpl: badFetch },
      ),
    ).rejects.toThrow("Wire payload validation failed");
  });
});
