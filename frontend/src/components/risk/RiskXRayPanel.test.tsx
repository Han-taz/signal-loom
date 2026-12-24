import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeAll, describe, expect, it } from "vitest";

import { OrderRiskPreviewPill } from "@/components/risk/OrderRiskPreviewPill";
import { RiskShieldPill } from "@/components/risk/RiskShieldPill";
import { RiskApiClient } from "@/lib/risk-api";
import type {
  LossBudgetRecommendation,
  RiskLimitsResponse,
  RiskXRayPreviewResponse,
  RiskXRayReport,
} from "@/lib/risk-schemas";

beforeAll(() => {
  // Polyfill native <dialog> methods for jsdom so Astryx Drawer renders cleanly.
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

function makeReport(): RiskXRayReport {
  return {
    as_of_utc: "2026-12-18T12:00:00+00:00",
    mode: "paper",
    health_status: "danger",
    health_summary_ko: "폭락 시나리오(AI · 반도체 겨울)에서 최대 -28.0% 손실 위험이 있습니다.",
    health_summary_en: "High risk under AI & Semiconductor Winter (-28.0%).",
    fx_rate_usdkrw: "1400",
    fx_rate_source: "cached",
    total_equity_krw: "20000000.00",
    total_cash_krw: "3000000.00",
    cash_ratio_pct: "0.1500",
    unhedged_usd_exposure_krw: "10000000.00",
    unhedged_usd_ratio_pct: "0.5000",
    leveraged_exposure_krw: "0.00",
    leveraged_ratio_pct: "0.0000",
    worst_scenario_id: "semi_ai_winter",
    worst_scenario_pnl_krw: "-5600000.00",
    worst_scenario_pnl_pct: "-0.2800",
    scenarios: [
      {
        scenario_id: "semi_ai_winter",
        title_ko: "AI · 반도체 겨울",
        title_en: "AI & Semiconductor Winter",
        subtitle_ko: "빅테크 AI 설비투자 둔화로 반도체 -35% 급락",
        subtitle_en: "AI capex pullback driving -35% semiconductor drawdown.",
        historical_ref: "Hypothetical Sector Shock",
        fx_shock_pct: "0.0200",
        total_equity_before_krw: "20000000.00",
        total_equity_after_krw: "14400000.00",
        equity_shock_krw: "-5800000.00",
        fx_shock_krw: "200000.00",
        total_pnl_krw: "-5600000.00",
        total_pnl_pct: "-0.2800",
        cash_buffer_krw: "3000000.00",
        cash_buffer_pct: "0.1500",
        position_impacts: [
          {
            symbol: { exchange: "NASDAQ", ticker: "NVDA" },
            name_ko: "엔비디아",
            name_en: "NVIDIA",
            theme_id: "semiconductors_ai",
            leverage_factor: "1",
            underlying_currency: "USD",
            current_value_krw: "7000000.00",
            equity_shock_pct: "-0.3500",
            fx_shock_pct: "0.0200",
            equity_shock_krw: "-2450000.00",
            fx_shock_krw: "91000.00",
            total_pnl_krw: "-2359000.00",
            total_pnl_pct: "-0.3370",
          },
          {
            symbol: { exchange: "KRX", ticker: "360750" },
            name_ko: "TIGER 미국S&P500",
            name_en: "TIGER US S&P500 ETF",
            theme_id: "broad_index_us",
            leverage_factor: "1",
            underlying_currency: "USD",
            current_value_krw: "3000000.00",
            equity_shock_pct: "-0.1400",
            fx_shock_pct: "0.0200",
            equity_shock_krw: "-420000.00",
            fx_shock_krw: "51600.00",
            total_pnl_krw: "-368400.00",
            total_pnl_pct: "-0.1228",
          },
        ],
        top_vulnerable: [
          {
            symbol: { exchange: "NASDAQ", ticker: "NVDA" },
            name_ko: "엔비디아",
            name_en: "NVIDIA",
            theme_id: "semiconductors_ai",
            leverage_factor: "1",
            underlying_currency: "USD",
            current_value_krw: "7000000.00",
            equity_shock_pct: "-0.3500",
            fx_shock_pct: "0.0200",
            equity_shock_krw: "-2450000.00",
            fx_shock_krw: "91000.00",
            total_pnl_krw: "-2359000.00",
            total_pnl_pct: "-0.3370",
          },
          {
            symbol: { exchange: "KRX", ticker: "360750" },
            name_ko: "TIGER 미국S&P500",
            name_en: "TIGER US S&P500 ETF",
            theme_id: "broad_index_us",
            leverage_factor: "1",
            underlying_currency: "USD",
            current_value_krw: "3000000.00",
            equity_shock_pct: "-0.1400",
            fx_shock_pct: "0.0200",
            equity_shock_krw: "-420000.00",
            fx_shock_krw: "51600.00",
            total_pnl_krw: "-368400.00",
            total_pnl_pct: "-0.1228",
          },
        ],
      },
      {
        scenario_id: "krw_surge_fx_shock",
        title_ko: "원화 급등 · 환율 폭락",
        title_en: "KRW Surge FX Shock",
        subtitle_ko: "원/달러 환율 -12% 급락 시 환차손 테스트",
        subtitle_en: "USD/KRW -12% FX loss test",
        historical_ref: "USD/KRW -12% Shock",
        fx_shock_pct: "-0.1200",
        total_equity_before_krw: "20000000.00",
        total_equity_after_krw: "18800000.00",
        equity_shock_krw: "0.00",
        fx_shock_krw: "-1200000.00",
        total_pnl_krw: "-1200000.00",
        total_pnl_pct: "-0.0600",
        cash_buffer_krw: "3000000.00",
        cash_buffer_pct: "0.1500",
        position_impacts: [],
        top_vulnerable: [],
      },
    ],
    theme_exposures: [
      {
        theme_id: "semiconductors_ai",
        label_ko: "반도체 · AI",
        label_en: "Semiconductors & AI",
        value_krw: "14000000.00",
        weight_pct: "0.7000",
        symbols: ["KRX:005930", "NASDAQ:NVDA"],
        is_concentrated: true,
      },
    ],
    correlated_pairs: [
      {
        symbol_a: "KRX:005930",
        name_a_ko: "삼성전자",
        symbol_b: "NASDAQ:NVDA",
        name_b_ko: "엔비디아",
        correlation: "0.8800",
        overlap_days: 45,
        cross_border: true,
        combined_weight_pct: "0.5500",
        warning_ko: "국경초월 동행률 88.0%: 미국장(T-1)과 한국장(T)이 함께 흔들립니다.",
        warning_en: "88.0% cross-border co-movement.",
      },
    ],
    correlation_window_days: 60,
    correlation_min_overlap_days: 20,
    warnings_ko: ["'반도체 · AI' 테마 비중이 70.0%로 높습니다."],
    warnings_en: ["High concentration (70.0%) in Semiconductors & AI."],
  };
}

function makeLimits(maxKrw = "1000000", hasOverride = false): RiskLimitsResponse {
  return {
    mode: "paper",
    active: {
      max_order_notional_krw: maxKrw,
      max_order_notional_usd: "1000",
      max_symbol_weight: "0.20",
      max_daily_loss_pct: "0.03",
      max_drawdown_pct: "0.10",
      enforce_market_hours: true,
      allowed_symbols: [],
      blocked_symbols: [],
    },
    defaults: {
      max_order_notional_krw: "1000000",
      max_order_notional_usd: "1000",
      max_symbol_weight: "0.20",
      max_daily_loss_pct: "0.03",
      max_drawdown_pct: "0.10",
      enforce_market_hours: true,
      allowed_symbols: [],
      blocked_symbols: [],
    },
    hard_bounds: {
      mode: "paper",
      max_order_notional_krw_ceiling: "50000000",
      max_order_notional_usd_ceiling: "50000",
      max_symbol_weight_ceiling: "1.00",
      max_daily_loss_pct_ceiling: "0.20",
      max_drawdown_pct_ceiling: "0.50",
      market_hours_locked_true: false,
    },
    has_override: hasOverride,
    updated_at_utc: hasOverride ? "2026-12-18T12:05:00+00:00" : null,
    audit_history: hasOverride
      ? [
          {
            audit_id: "rla_abcdef1234567890",
            mode: "paper",
            changed_at_utc: "2026-12-18T12:05:00+00:00",
            action: "update",
            loosened: true,
            reason: "모의투자 포트폴리오 리밸런싱 테스트",
            before_config: {
              max_order_notional_krw: "1000000",
              max_order_notional_usd: "1000",
              max_symbol_weight: "0.20",
              max_daily_loss_pct: "0.03",
              max_drawdown_pct: "0.10",
              enforce_market_hours: true,
              allowed_symbols: [],
              blocked_symbols: [],
            },
            after_config: {
              max_order_notional_krw: maxKrw,
              max_order_notional_usd: "1000",
              max_symbol_weight: "0.20",
              max_daily_loss_pct: "0.03",
              max_drawdown_pct: "0.10",
              enforce_market_hours: true,
              allowed_symbols: [],
              blocked_symbols: [],
            },
            changed_fields: ["max_order_notional_krw"],
          },
        ]
      : [],
  };
}

describe("Risk X-Ray UI behavioral & F.2/F.3 safety tests", () => {
  it("renders RiskShieldPill, opens RiskXRayDrawer, and navigates all 3 tabs including loss budget", async () => {
    const user = userEvent.setup();
    const budgetResp: LossBudgetRecommendation = {
      symbol: { exchange: "KRX", ticker: "005930" },
      currency: "KRW",
      entry_price: "80000",
      stop_loss_price: "73600.00",
      stop_loss_pct: "0.08",
      max_loss_amount: "80000",
      per_share_risk: "6400.0000",
      recommended_qty: "12",
      estimated_notional: "960000.00",
      estimated_max_loss: "76800.00",
      budget_qty: "12",
      notional_cap_qty: "12",
      weight_cap_qty: "25",
      cash_cap_qty: "37",
      binding_constraint: "loss_budget",
      explanation_ko: "설정한 손실 예산과 손절 폭 기준 안전 수량은 12주입니다.",
      explanation_en: "Bound by your loss budget (12 shares).",
    };

    const client = new RiskApiClient("http://test", async (input, init) => {
      const url = String(input);
      if (url.endsWith("/api/v1/risk/xray")) return jsonResponse(makeReport());
      if (url.endsWith("/api/v1/risk/limits") && init?.method === "GET") {
        return jsonResponse(makeLimits());
      }
      if (url.endsWith("/api/v1/risk/xray/budget") && init?.method === "POST") {
        return jsonResponse(budgetResp);
      }
      return jsonResponse({}, 404);
    });

    render(<RiskShieldPill client={client} />);

    // Top-bar pill reflects backend health_status ("위험")
    expect(await screen.findByTestId("risk-shield-status")).toHaveTextContent("위험");

    // Open drawer
    await user.click(screen.getByTestId("risk-shield-pill"));
    expect(await screen.findByTestId("stress-test-tab")).toBeInTheDocument();
    expect(screen.getByText("TIGER 미국S&P500")).toBeInTheDocument();
    expect(screen.getByText("환노출")).toBeInTheDocument();

    // Switch scenario to KRW surge FX shock
    await user.click(screen.getByTestId("scenario-btn-krw_surge_fx_shock"));
    expect(screen.getByTestId("stress-fx-shock")).toHaveTextContent("-1,200,000 KRW");

    // Switch to Tab 2: 숨은 편중
    await user.click(screen.getByRole("tab", { name: "숨은 편중" }));
    expect(await screen.findByTestId("concentration-tab")).toBeInTheDocument();
    expect(screen.getByTestId("theme-row-semiconductors_ai")).toHaveTextContent("70%");
    expect(screen.getByTestId("corr-pair-KRX:005930-NASDAQ:NVDA")).toHaveTextContent("동행률 88%");

    // Switch to Tab 3: 손실예산 · 한도 and calculate loss budget
    await user.click(screen.getByRole("tab", { name: "손실예산 · 한도" }));
    expect(await screen.findByTestId("budget-and-limits-tab")).toBeInTheDocument();
    await user.click(screen.getByTestId("loss-budget-submit"));
    expect(await screen.findByTestId("loss-budget-result")).toHaveTextContent("12주");
  });

  it("enforces non-optimistic F.2 confirmation dialog & mandatory >=4 char reason when loosening limits", async () => {
    const user = userEvent.setup();
    let currentLimits = makeLimits("1000000", false);
    const pendingHolder: { resolve: ((res: Response) => void) | null } = { resolve: null };
    const postedPayloads: unknown[] = [];

    const client = new RiskApiClient("http://test", async (input, init) => {
      const url = String(input);
      if (url.endsWith("/api/v1/risk/xray")) return jsonResponse(makeReport());
      if (url.endsWith("/api/v1/risk/limits") && init?.method === "GET") {
        return jsonResponse(currentLimits);
      }
      if (url.endsWith("/api/v1/risk/limits") && init?.method === "POST") {
        postedPayloads.push(JSON.parse(String(init.body)));
        return new Promise<Response>((resolve) => {
          pendingHolder.resolve = resolve;
        });
      }
      return jsonResponse({}, 404);
    });

    render(<RiskShieldPill client={client} />);
    await screen.findByTestId("risk-shield-status");
    await user.click(screen.getByTestId("risk-shield-pill"));
    await user.click(screen.getByRole("tab", { name: "손실예산 · 한도" }));
    await screen.findByTestId("risk-limits-editor");

    // Confirmed active limit starts at 1,000,000 KRW
    expect(screen.getByTestId("active-limit-krw")).toHaveTextContent("1,000,000 KRW");

    // Loosen max_order_notional_krw to 2,500,000
    const krwInput = screen.getByLabelText("1회 최대 매수 (KRW)");
    await user.clear(krwInput);
    await user.type(krwInput, "2500000");

    // Open confirmation dialog
    await user.click(screen.getByTestId("risk-limits-save-trigger"));
    expect(await screen.findByText("안전 한도 완화 확인")).toBeInTheDocument();
    expect(screen.getByText("2,500,000 KRW")).toBeInTheDocument();
    // Outside the modal <dialog> the browser makes the alert inert and paints it behind the drawer
    expect(screen.getByTestId("risk-xray-drawer")).toContainElement(screen.getByRole("alertdialog"));

    // Confirm button MUST be disabled when reason < 4 chars
    const confirmBtn = screen.getByTestId("risk-limits-confirm-submit");
    expect(confirmBtn).toBeDisabled();
    expect(screen.getByTestId("risk-limits-reason-hint")).toBeInTheDocument();

    const reasonInput = screen.getByTestId("risk-limits-reason-input");
    await user.type(reasonInput, "abc");
    expect(confirmBtn).toBeDisabled();

    // Enter valid >= 4 char reason -> confirm enabled
    await user.clear(reasonInput);
    await user.type(reasonInput, "모의투자 포트폴리오 리밸런싱 테스트");
    expect(confirmBtn).toBeEnabled();

    // Click confirm -> while backend request is STILL IN FLIGHT, active limit MUST NOT optimistically change!
    await user.click(confirmBtn);
    expect(postedPayloads).toHaveLength(1);
    expect(screen.getByTestId("active-limit-krw")).toHaveTextContent("1,000,000 KRW");

    // Resolve backend confirmation -> NOW active limit updates from backend truth
    currentLimits = makeLimits("2500000", true);
    pendingHolder.resolve?.(jsonResponse(currentLimits));

    await waitFor(() => {
      expect(screen.getByTestId("active-limit-krw")).toHaveTextContent("2,500,000 KRW");
    });
    expect(screen.getByTestId("risk-limits-audit-details")).toHaveTextContent("1건");
  });

  it("keeps an unsaved loosening draft and its reason requirement when a slow refresh returns unchanged limits", async () => {
    const user = userEvent.setup();
    let holdXray = false;
    let releaseXray = () => {};
    const client = new RiskApiClient("http://test", async (input) => {
      const url = String(input);
      if (url.endsWith("/api/v1/risk/limits")) return jsonResponse(makeLimits());
      if (holdXray) await new Promise<void>((resolve) => (releaseXray = resolve));
      return jsonResponse(makeReport());
    });

    render(<RiskShieldPill client={client} />);
    await user.click(screen.getByTestId("risk-shield-pill"));
    await user.click(screen.getByRole("tab", { name: "손실예산 · 한도" }));
    await screen.findByTestId("risk-limits-editor");

    holdXray = true;
    const refresh = screen.getByTestId("risk-xray-refresh");
    await user.click(refresh);
    const krwInput = screen.getByLabelText("1회 최대 매수 (KRW)");
    await user.clear(krwInput);
    await user.type(krwInput, "2500000");
    await user.click(screen.getByTestId("risk-limits-save-trigger"));
    releaseXray();
    await waitFor(() => expect(refresh).toBeEnabled());

    expect(krwInput).toHaveValue("2500000");
    expect(screen.getByText("안전 한도 완화 확인")).toBeInTheDocument();
    expect(screen.getByTestId("risk-limits-confirm-submit")).toBeDisabled();
  });

  it("debounces and renders OrderRiskPreviewPill with pre-order warnings & rejection reasons", async () => {
    const previewResp: RiskXRayPreviewResponse = {
      approved: false,
      rejection_reasons: ["symbol_weight_exceeds_limit:0.45>0.20"],
      risk_checks: [
        {
          rule_code: "RISK_SYMBOL_WEIGHT",
          passed: false,
          observed: "0.45",
          limit: "0.20",
          unit: "ratio",
          detail: "",
        },
      ],
      severity: "danger",
      theme_id: "semiconductors_ai",
      theme_label_ko: "반도체 · AI",
      theme_label_en: "Semiconductors & AI",
      theme_weight_before: "0.3000",
      theme_weight_after: "0.4500",
      worst_scenario_id: "semi_ai_winter",
      worst_stress_pnl_before_krw: "-1000000.00",
      worst_stress_pnl_after_krw: "-1500000.00",
      worst_stress_delta_krw: "-500000.00",
      unhedged_usd_ratio_before: "0.2000",
      unhedged_usd_ratio_after: "0.2000",
      warnings_ko: ["이 주문 후 '반도체 · AI' 비중이 45.0%로 커집니다."],
      warnings_en: ["After this order, Semiconductors & AI reaches 45.0%."],
    };

    const client = new RiskApiClient("http://test", async (input, init) => {
      if (String(input).endsWith("/api/v1/risk/xray/preview") && init?.method === "POST") {
        return jsonResponse(previewResp);
      }
      return jsonResponse({}, 404);
    });

    render(
      <OrderRiskPreviewPill
        symbol={{ exchange: "KRX", ticker: "005930" }}
        side="buy"
        quantity="20"
        referencePrice="80000"
        debounceMs={20}
        client={client}
      />,
    );

    const pill = await screen.findByTestId("order-risk-preview-pill");
    expect(pill).toHaveAttribute("data-severity", "danger");
    expect(pill).toHaveTextContent("주문 거절 예상");
    expect(pill).toHaveTextContent("30% → 45%");
    expect(pill).toHaveTextContent("-500,000 KRW");
    expect(screen.getByTestId("order-risk-preview-reasons")).toHaveTextContent(
      "이 종목 비중이 45%가 되어 한 종목 한도 20%를 넘어요.",
    );
  });
});
