import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeAll, describe, expect, it, vi } from "vitest";

import { DecisionReceiptDrawer } from "@/components/receipts/DecisionReceiptDrawer";
import { ParallelUniverseDialog } from "@/components/receipts/ParallelUniverseDialog";
import { ThemeProvider } from "@/design-system/theme-provider";
import type { FetchLike } from "@/lib/api";
import type {
  CounterfactualReport,
  DecisionReceiptView,
} from "@/lib/receipt-schemas";

beforeAll(() => {
  // jsdom does not implement native <dialog> showModal/close methods
  if (typeof HTMLDialogElement !== "undefined") {
    if (!HTMLDialogElement.prototype.showModal) {
      HTMLDialogElement.prototype.showModal = function showModal(this: HTMLDialogElement) {
        this.setAttribute("open", "");
      };
    }
    if (!HTMLDialogElement.prototype.close) {
      HTMLDialogElement.prototype.close = function close(this: HTMLDialogElement) {
        this.removeAttribute("open");
      };
    }
  }
});

afterEach(() => {
  cleanup();
});

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });
}

const HOLD_RECEIPT: DecisionReceiptView = {
  receipt: {
    schema_version: 1,
    receipt_id: "rcpt-hold-00000001",
    run_id: "run-hold-1",
    schedule_id: "sched-rsi",
    workflow_id: "wf-rsi",
    order_idempotency_key: null,
    approval_id: null,
    mode: "paper",
    channel: "scheduler",
    execution_policy: "AUTO",
    symbol: { exchange: "KRX", ticker: "005930" },
    side: null,
    quantity: null,
    reference_price: "71000",
    outcome: "hold_no_signal",
    primary_reason_code: "CONDITION_NOT_MET",
    reason_params: {
      left_label: "RSI(14)",
      left_value: "34.2",
      operator: "lt",
      right_label: "30",
      right_value: "30",
    },
    evidence_hash: "aaaa1111bbbb2222cccc3333dddd4444",
    repeat_count: 5,
    decided_at_utc: "2026-12-14T01:00:00+00:00",
    last_observed_at_utc: "2026-12-14T01:25:00+00:00",
    tags: [],
  },
  evidence: {
    schema_version: 1,
    evidence_hash: "aaaa1111bbbb2222cccc3333dddd4444",
    source_kind: "workflow_run",
    symbol: { exchange: "KRX", ticker: "005930" },
    latest_close: "71000",
    bar_timestamp_utc: "2026-12-14T01:00:00+00:00",
    latest_bar_date: "2026-12-14",
    is_stale: false,
    stale_reason: "",
    indicators: [
      {
        node_id: "rsi14",
        indicator: "rsi",
        period: 14,
        value: "34.2",
        previous_value: "35.1",
      },
    ],
    conditions: [
      {
        node_id: "cond1",
        left_label: "RSI(14)",
        operator: "lt",
        right_label: "30",
        left_value: "34.2",
        right_value: "30",
        passed: false,
        emitted_direction: "neutral",
      },
    ],
    ai_evaluation: null,
    sizing_target_qty: null,
    sizing_delta_qty: null,
    portfolio_state: {
      currency: "KRW",
      cash_available: "5000000",
      total_equity: "10000000",
      daily_pnl: "0",
      peak_equity: "10000000",
      drawdown_pct: "0",
      held_qty: "0",
      held_market_value: "0",
      open_order_reserved_cash: "0",
      open_order_symbol_notional: "0",
    },
    risk_checks: [],
    market_context: {},
  },
};

const RISK_REJECTED_RECEIPT: DecisionReceiptView = {
  receipt: {
    schema_version: 1,
    receipt_id: "rcpt-risk-00000002",
    run_id: "run-risk-2",
    schedule_id: "sched-rsi",
    workflow_id: "wf-rsi",
    order_idempotency_key: null,
    approval_id: null,
    mode: "paper",
    channel: "scheduler",
    execution_policy: "AUTO",
    symbol: { exchange: "KRX", ticker: "005930" },
    side: "buy",
    quantity: "40",
    reference_price: "70000",
    outcome: "risk_rejected",
    primary_reason_code: "RISK_SYMBOL_WEIGHT",
    reason_params: {
      observed: "0.28",
      limit: "0.20",
      unit: "ratio",
    },
    evidence_hash: "eeee5555ffff6666aaaa7777bbbb8888",
    repeat_count: 1,
    decided_at_utc: "2026-12-14T02:00:00+00:00",
    last_observed_at_utc: "2026-12-14T02:00:00+00:00",
    tags: [],
  },
  evidence: {
    schema_version: 1,
    evidence_hash: "eeee5555ffff6666aaaa7777bbbb8888",
    source_kind: "workflow_run",
    symbol: { exchange: "KRX", ticker: "005930" },
    latest_close: "70000",
    bar_timestamp_utc: "2026-12-14T02:00:00+00:00",
    latest_bar_date: "2026-12-14",
    is_stale: false,
    stale_reason: "",
    indicators: [],
    conditions: [],
    ai_evaluation: null,
    sizing_target_qty: "40",
    sizing_delta_qty: "40",
    portfolio_state: {
      currency: "KRW",
      cash_available: "5000000",
      total_equity: "10000000",
      daily_pnl: "0",
      peak_equity: "10000000",
      drawdown_pct: "0",
      held_qty: "0",
      held_market_value: "0",
      open_order_reserved_cash: "0",
      open_order_symbol_notional: "0",
    },
    risk_checks: [
      {
        rule_code: "RISK_SYMBOL_WEIGHT",
        passed: false,
        observed: "0.28",
        limit: "0.20",
        unit: "ratio",
        detail: "",
      },
    ],
    market_context: {},
  },
};

const SAMPLE_REPORT: CounterfactualReport = {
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

describe("DecisionReceiptDrawer & ParallelUniverseDialog (F.3, D.1)", () => {
  it("renders Korean reason headlines, coalesced badge, 4-step pipeline, and filters outcomes", async () => {
    const user = userEvent.setup();
    const requestedUrls: string[] = [];
    const fetchMock: FetchLike = async (input) => {
      const url = String(input);
      requestedUrls.push(url);
      if (url.includes("outcome_group=non_trade")) {
        return jsonResponse([HOLD_RECEIPT]);
      }
      return jsonResponse([HOLD_RECEIPT, RISK_REJECTED_RECEIPT]);
    };

    render(
      <ThemeProvider>
        <DecisionReceiptDrawer
          isOpen
          onOpenChange={() => {}}
          scheduleId="sched-rsi"
          baseUrl="http://test"
          fetchImpl={fetchMock}
        />
      </ThemeProvider>,
    );

    // Beginner Korean headline & coalesced repeat badge
    const holdCard = await screen.findByTestId("receipt-item-rcpt-hold-00000001");
    expect(holdCard).toHaveTextContent("RSI(14) 34.2로 기준(30) 아직 미달");
    expect(screen.getByTestId("repeat-badge-rcpt-hold-00000001")).toHaveTextContent("5회 연속");

    // Risk-rejected headline with exact weight percentage
    expect(
      screen.getByText("한 종목 비중 한도(20%) 초과(28%)로 보류"),
    ).toBeInTheDocument();

    // 4-step Evidence Pipeline headings
    const pipeline = screen.getByTestId("receipt-evidence-pipeline");
    expect(pipeline).toHaveTextContent("1. 지표");
    expect(pipeline).toHaveTextContent("2. AI");
    expect(pipeline).toHaveTextContent("3. 수량·정책");
    expect(pipeline).toHaveTextContent("4. 리스크 체크");

    // Switch to risk-rejected receipt and verify RiskCheckItem is shown
    await user.click(screen.getByTestId("receipt-item-rcpt-risk-00000002"));
    expect(screen.getByTestId("receipt-evidence-pipeline")).toHaveTextContent("28% > 20%");

    // Click outcome filter ("안 산 이유" -> outcome_group=non_trade)
    await user.click(screen.getByRole("radio", { name: "안 산 이유" }));
    await waitFor(() => {
      expect(requestedUrls.some((u) => u.includes("outcome_group=non_trade"))).toBe(true);
    });
  });

  it("names passed checks neutrally, keeps failure sentences for failed ones, and rounds ratios", () => {
    const view: DecisionReceiptView = {
      ...RISK_REJECTED_RECEIPT,
      evidence: {
        ...RISK_REJECTED_RECEIPT.evidence!,
        risk_checks: [
          { rule_code: "RISK_KILL_SWITCH", passed: true, observed: null, limit: null, unit: "bool", detail: "" },
          {
            rule_code: "RISK_SYMBOL_WEIGHT",
            passed: true,
            observed: "0.03846153846153846153846153846",
            limit: "0.20",
            unit: "ratio",
            detail: "",
          },
          { rule_code: "RISK_DAILY_LOSS", passed: false, observed: "0.03", limit: "0.03", unit: "ratio", detail: "" },
          { rule_code: "RISK_OPEN_ORDER_EXPOSURE", passed: false, observed: "0.200001", limit: "0.20", unit: "ratio", detail: "" },
        ],
      },
    };
    render(
      <ThemeProvider>
        <DecisionReceiptDrawer isOpen onOpenChange={() => {}} initialItems={[view]} />
      </ThemeProvider>,
    );

    const pipeline = screen.getByTestId("receipt-evidence-pipeline");
    expect(pipeline).toHaveTextContent("긴급 정지(Kill Switch) 상태통과");
    expect(pipeline).not.toHaveTextContent("켜져 있어 주문 차단");
    expect(pipeline).toHaveTextContent("한 종목 비중 한도3.85% ≤ 20%통과");
    expect(pipeline).toHaveTextContent("일일 손실 한도 도달로 신규 매수 중단3% ≥ 3%차단");
    // Rounding must not turn a real breach into "20% > 20%"
    expect(pipeline).toHaveTextContent("20.0001% > 20%");
  });

  it("renders Parallel Universe verdict, chart, disclosure, and jumps from divergence to receipt", async () => {
    const user = userEvent.setup();
    const onSelectReceipt = vi.fn();
    const requestedUrls: string[] = [];
    const fetchMock: FetchLike = async (input) => {
      requestedUrls.push(String(input));
      return jsonResponse(SAMPLE_REPORT);
    };

    render(
      <ThemeProvider>
        <ParallelUniverseDialog
          isOpen
          onOpenChange={() => {}}
          scheduleId="sched-rsi"
          scheduleName="삼성전자 RSI"
          onSelectReceipt={onSelectReceipt}
          baseUrl="http://test"
          fetchImpl={fetchMock}
        />
      </ThemeProvider>,
    );

    // Calm Korean hero verdict
    expect(await screen.findByTestId("parallel-verdict-hero")).toHaveTextContent(
      "전략대로 두었다면 +500,000 KRW (+5%p) 더 높았습니다",
    );

    // Dual-line chart renders both curves
    expect(screen.getByTestId("parallel-curve-actual")).toBeInTheDocument();
    expect(screen.getByTestId("parallel-curve-counterfactual")).toBeInTheDocument();

    // Honest fee/tax disclosure
    expect(screen.getByTestId("parallel-fee-disclosure")).toHaveTextContent("0.015%");

    // Clicking divergence card jumps straight to linked receipt_id
    await user.click(screen.getByTestId("divergence-card-rcpt-risk-00000002"));
    expect(onSelectReceipt).toHaveBeenCalledWith("rcpt-risk-00000002");

    // Switching window to 90일 and scenario to approve_all_only sends query params
    await user.click(screen.getByRole("radio", { name: "90일" }));
    await user.click(screen.getByRole("radio", { name: "승인만 전부 수락" }));
    await waitFor(() => {
      expect(
        requestedUrls.some(
          (u) => u.includes("window_days=90") && u.includes("scenario=approve_all_only"),
        ),
      ).toBe(true);
    });
  });

  it("shows an honest empty state when counterfactual bars are insufficient", async () => {
    const thinReport: CounterfactualReport = {
      ...SAMPLE_REPORT,
      bar_count: 1,
      insufficient_data: true,
      actual_curve: [],
      counterfactual_curve: [],
      equity_delta: "0",
      return_delta_pct: "0",
      divergences: [],
    };
    const fetchMock: FetchLike = async () => jsonResponse(thinReport);

    render(
      <ThemeProvider>
        <ParallelUniverseDialog
          isOpen
          onOpenChange={() => {}}
          scheduleId="sched-thin"
          baseUrl="http://test"
          fetchImpl={fetchMock}
        />
      </ThemeProvider>,
    );

    expect(await screen.findByTestId("parallel-verdict-hero")).toHaveTextContent(
      "아직 비교할 시세 기록이 충분하지 않습니다",
    );
    expect(screen.queryByTestId("parallel-equity-chart")).toBeNull();
  });
});
