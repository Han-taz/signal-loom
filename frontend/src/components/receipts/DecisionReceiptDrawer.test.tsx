import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeAll, describe, expect, it } from "vitest";

import { DecisionReceiptDrawer } from "@/components/receipts/DecisionReceiptDrawer";
import { ThemeProvider } from "@/design-system/theme-provider";
import type { FetchLike } from "@/lib/api";
import type { DecisionReceiptView } from "@/lib/receipt-schemas";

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

describe("DecisionReceiptDrawer (F.3, D.1)", () => {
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
    expect(holdCard).toHaveTextContent("14일 RSI 34.2, 기준 30 아직 미달");
    expect(screen.getByTestId("repeat-badge-rcpt-hold-00000001")).toHaveTextContent("5회 연속");

    // Risk-rejected headline with exact weight percentage
    expect(
      screen.getByText("한 종목 비중 한도(20%) 초과(28%)로 보류"),
    ).toBeInTheDocument();

    // 4-step Evidence Pipeline headings
    const pipeline = screen.getByTestId("receipt-evidence-pipeline");
    expect(pipeline).toHaveTextContent("1. 지표");
    expect(pipeline).toHaveTextContent("2. AI");
    expect(pipeline).toHaveTextContent("3. 수량과 권한");
    expect(pipeline).toHaveTextContent("4. 위험 한도");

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
    expect(pipeline).toHaveTextContent("전체 정지 여부통과");
    expect(pipeline).not.toHaveTextContent("정지 중이라 주문을 막음");
    expect(pipeline).toHaveTextContent("한 종목 비중 한도3.85% ≤ 20%통과");
    expect(pipeline).toHaveTextContent("일일 손실 한도 도달로 신규 매수 중단3% ≥ 3%차단");
    // Rounding must not turn a real breach into "20% > 20%"
    expect(pipeline).toHaveTextContent("20.0001% > 20%");
  });
});
