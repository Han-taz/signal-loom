import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeAll, describe, expect, it } from "vitest";

import { CopyBuyDrawer } from "@/components/gurus/CopyBuyDrawer";
import { DisclosureTimeMachinePanel } from "@/components/gurus/DisclosureTimeMachinePanel";
import { InsiderFeedTab } from "@/components/gurus/InsiderFeedTab";
import { I18nProvider } from "@/design-system/i18n";
import { ThemeProvider } from "@/design-system/theme-provider";
import { SignalLoomApiClient } from "@/lib/api";
import type { OrderIntentRequest } from "@/lib/schemas";
import type { SmartMoneyEvent } from "@/lib/smart-money-schemas";

beforeAll(() => {
  if (typeof HTMLDialogElement !== "undefined") {
    if (!HTMLDialogElement.prototype.showModal) {
      HTMLDialogElement.prototype.showModal = function showModal(this: HTMLDialogElement) {
        this.setAttribute("open", "");
      };
    }
    if (!HTMLDialogElement.prototype.show) {
      HTMLDialogElement.prototype.show = function show(this: HTMLDialogElement) {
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

afterEach(cleanup);

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });
}

const SAMPLE_FORM4_EVENTS: SmartMoneyEvent[] = [
  {
    event_id: "sec_form4:0001045810-26-000142:NASDAQ:NVDA:0",
    source: "sec_form4",
    data_origin: "live_api",
    symbol: { exchange: "NASDAQ", ticker: "NVDA" },
    name_ko: "엔비디아",
    name_en: "NVIDIA",
    actor_name: "Mark A. Stevens",
    actor_role: "Director",
    action_code: "P",
    currency: "USD",
    shares: "5000.0000",
    price: "132.4000",
    amount: "662000.00",
    ownership_delta_pct: "4.25",
    post_transaction_shares: "122647.0000",
    trade_date: "2026-12-08",
    filed_at_utc: "2026-12-10T21:18:00Z",
    disclosure_lag_days: 2,
    cluster_count: 2,
    accession_no: "0001045810-26-000142",
    filing_url: "https://www.sec.gov/Archives/edgar/data/1045810/index.htm",
    note: "Open-market cash buy",
  },
  {
    event_id: "sec_form4:0000789019-26-000109:NASDAQ:MSFT:0",
    source: "sec_form4",
    data_origin: "live_api",
    symbol: { exchange: "NASDAQ", ticker: "MSFT" },
    name_ko: "마이크로소프트",
    name_en: "Microsoft",
    actor_name: "John W. Stanton",
    actor_role: "Director",
    action_code: "P",
    currency: "USD",
    shares: "200.0000",
    price: "425.0000",
    amount: "85000.00",
    ownership_delta_pct: "1.10",
    post_transaction_shares: "18381.0000",
    trade_date: "2026-11-28",
    filed_at_utc: "2026-12-01T21:20:00Z",
    disclosure_lag_days: 3,
    cluster_count: 1,
    accession_no: "0000789019-26-000109",
    filing_url: "https://www.sec.gov/Archives/edgar/data/789019/index.htm",
    note: "Open-market cash buy",
  },
];

const SAMPLE_OPENDART_EVENTS: SmartMoneyEvent[] = [
  {
    event_id: "opendart_major:20261209000601:KRX:012450:0",
    source: "opendart_major",
    data_origin: "curated_snapshot",
    symbol: { exchange: "KRX", ticker: "012450" },
    name_ko: "한화에어로스페이스",
    name_en: "Hanwha Aerospace",
    actor_name: "국민연금공단",
    actor_role: "5% 대량보유자",
    action_code: "MAJOR_ADD",
    currency: "KRW",
    shares: "185000.0000",
    price: null,
    amount: null,
    ownership_delta_pct: "0.41",
    post_transaction_shares: "4120000.0000",
    trade_date: "2026-12-03",
    filed_at_utc: "2026-12-09T09:00:00Z",
    disclosure_lag_days: 6,
    cluster_count: 1,
    accession_no: "20261209000601",
    filing_url: "https://dart.fss.or.kr/dsaf001/main.do?rcpNo=20261209000601",
    note: "장내매수 지분 확대",
  },
  {
    event_id: "opendart_insider:20261210000412:KRX:005930:0",
    source: "opendart_insider",
    data_origin: "curated_snapshot",
    symbol: { exchange: "KRX", ticker: "005930" },
    name_ko: "삼성전자",
    name_en: "Samsung Electronics",
    actor_name: "전영현",
    actor_role: "부회장 · 대표이사",
    action_code: "INSIDER_BUY",
    currency: "KRW",
    shares: "5000.0000",
    price: "58500.0000",
    amount: "292500000",
    ownership_delta_pct: "0.01",
    post_transaction_shares: "17000.0000",
    trade_date: "2026-12-08",
    filed_at_utc: "2026-12-10T09:00:00Z",
    disclosure_lag_days: 2,
    cluster_count: 2,
    accession_no: "20261210000412",
    filing_url: "https://dart.fss.or.kr/dsaf001/main.do?rcpNo=20261210000412",
    note: "임원 장내매수",
  },
];

describe("Smart Money InsiderFeedTab (SEC Form 4 & OpenDART)", () => {
  it("renders Form 4 buys with cluster badge, 2-day lag badge, and filters by $500K+", async () => {
    const user = userEvent.setup();
    const requestedUrls: string[] = [];

    const mockFetch: typeof fetch = async (input) => {
      const url = String(input);
      requestedUrls.push(url);
      const parsed = new URL(url, "http://test");
      const minAmt = Number(parsed.searchParams.get("min_amount_usd") ?? "0");
      const filtered = SAMPLE_FORM4_EVENTS.filter(
        (ev) => ev.amount !== null && Number(ev.amount) >= minAmt,
      );
      return jsonResponse({
        source: "sec_form4",
        configured: true,
        data_origin: "live_api",
        items: filtered,
        total: filtered.length,
        fetched_at_utc: "2026-12-18T01:00:00Z",
        notice: "",
      });
    };

    render(
      <I18nProvider>
        <ThemeProvider>
          <InsiderFeedTab mode="sec_form4" baseUrl="http://test" fetchImpl={mockFetch} />
        </ThemeProvider>
      </I18nProvider>,
    );

    expect(await screen.findByText("엔비디아")).toBeVisible();
    expect(screen.getByText("마이크로소프트")).toBeVisible();
    expect(screen.getByTestId("form4-lag-badge")).toHaveTextContent("2일 시차");
    expect(screen.getByTestId("cluster-badge-NVDA")).toHaveTextContent("내부자 2명 동시 매수");

    // Switch filter to $500K+ -> only NVDA ($662,000) remains
    await user.click(screen.getByRole("radio", { name: "$500K+" }));
    await waitFor(() => {
      expect(screen.queryByText("마이크로소프트")).not.toBeInTheDocument();
    });
    expect(screen.getByText("엔비디아")).toBeVisible();
    expect(requestedUrls.some((u) => u.includes("min_amount_usd=500000"))).toBe(true);
  });

  it("renders OpenDART unconfigured notice banner and filters 5% major vs insider", async () => {
    const user = userEvent.setup();

    const mockFetch: typeof fetch = async (input) => {
      const url = String(input);
      const parsed = new URL(url, "http://test");
      const kind = parsed.searchParams.get("kind") ?? "all";
      const filtered = SAMPLE_OPENDART_EVENTS.filter((ev) => {
        if (kind === "major") return ev.source === "opendart_major";
        if (kind === "insider") return ev.source === "opendart_insider";
        return true;
      });
      return jsonResponse({
        source: "opendart",
        configured: false,
        data_origin: "curated_snapshot",
        items: filtered,
        total: filtered.length,
        fetched_at_utc: "2026-12-18T01:00:00Z",
        notice: "OPENDART_API_KEY가 미설정 상태입니다. 예시 스냅샷을 표시합니다.",
      });
    };

    render(
      <I18nProvider>
        <ThemeProvider>
          <InsiderFeedTab mode="opendart" baseUrl="http://test" fetchImpl={mockFetch} />
        </ThemeProvider>
      </I18nProvider>,
    );

    expect(await screen.findByTestId("opendart-unconfigured-notice")).toHaveTextContent(
      "OPENDART_API_KEY",
    );
    expect(screen.getByText("한화에어로스페이스")).toBeVisible();
    expect(screen.getByText("삼성전자")).toBeVisible();

    await user.click(screen.getByRole("radio", { name: "5% 대량보유" }));
    await waitFor(() => {
      expect(screen.queryByText("삼성전자")).not.toBeInTheDocument();
    });
    expect(screen.getByText("한화에어로스페이스")).toBeVisible();
  });
});

describe("DisclosureTimeMachinePanel", () => {
  it("renders 3-date timeline, lag_erased_alpha warning alert, KPI strip, and switches horizon", async () => {
    const user = userEvent.setup();
    const requestedHorizons: number[] = [];

    const lagged13fEvent: SmartMoneyEvent = {
      event_id: "sec_13f:buffett-2026q3:NASDAQ:NVDA",
      source: "sec_13f",
      data_origin: "live_api",
      symbol: { exchange: "NASDAQ", ticker: "NVDA" },
      name_ko: "엔비디아",
      name_en: "NVIDIA",
      actor_name: "워런 버핏",
      actor_role: "버크셔 해서웨이",
      action_code: "13F_NEW",
      currency: "USD",
      shares: "100000.0000",
      price: null,
      amount: "10000000.00",
      ownership_delta_pct: null,
      post_transaction_shares: "100000.0000",
      trade_date: "2026-09-30",
      filed_at_utc: "2026-11-16T21:15:00Z",
      disclosure_lag_days: 47,
      cluster_count: 1,
      accession_no: "0001067983-26-000099",
      filing_url: "https://www.sec.gov/Archives/edgar/data/1067983/index.htm",
      note: "",
    };

    const mockFetch: typeof fetch = async (_input, init) => {
      const body = JSON.parse(String(init?.body)) as { horizon_days: number };
      requestedHorizons.push(body.horizon_days);
      return jsonResponse({
        run_id: `tm-nvda-${body.horizon_days}d`,
        currency: "USD",
        benchmark_symbol: { exchange: "AMEX", ticker: "SPY" },
        horizon_days: body.horizon_days,
        total_events: 1,
        executed_events: 1,
        skipped_events: 0,
        pre_filing_drift_pct: "100.00",
        strategy_return_pct: "-26.50",
        benchmark_return_pct: "1.20",
        alpha_pct: "-27.70",
        max_drawdown_pct: "27.10",
        lag_erased_alpha: true,
        equity_curve: [
          {
            timestamp_utc: "2026-11-16T21:00:00Z",
            equity_krw: "10000000.0000",
            equity_usd: "10000.0000",
            cash_krw: "10000000.0000",
            cash_usd: "10000.0000",
            drawdown_krw_pct: "0.0000",
            drawdown_usd_pct: "0.0000",
          },
          {
            timestamp_utc: "2026-11-17T21:00:00Z",
            equity_krw: "10000000.0000",
            equity_usd: "9750.0000",
            cash_krw: "10000000.0000",
            cash_usd: "995.0000",
            drawdown_krw_pct: "0.0000",
            drawdown_usd_pct: "2.5000",
          },
          {
            timestamp_utc: "2026-12-15T21:00:00Z",
            equity_krw: "10000000.0000",
            equity_usd: "7350.0000",
            cash_krw: "10000000.0000",
            cash_usd: "995.0000",
            drawdown_krw_pct: "0.0000",
            drawdown_usd_pct: "26.5000",
          },
        ],
        fills: [
          {
            broker_order_id: "BT-000001",
            idempotency_key: "idem-tm-000000000001",
            symbol: { exchange: "NASDAQ", ticker: "NVDA" },
            side: "buy",
            quantity: "45",
            fill_price: "200.1000",
            commission: "22.5113",
            tax: "0.0000",
            slippage_cost: "4.5000",
            realized_pnl: null,
            filled_at_utc: "2026-11-17T21:00:00Z",
          },
        ],
        audits: [
          {
            event_id: lagged13fEvent.event_id,
            source: "sec_13f",
            symbol: { exchange: "NASDAQ", ticker: "NVDA" },
            name_ko: "엔비디아",
            actor_name: "워런 버핏",
            trade_date: "2026-09-30",
            filed_at_utc: "2026-11-16T21:15:00Z",
            disclosure_lag_days: 47,
            status: "filled",
            entry_date: "2026-11-17",
            entry_filled_at_utc: "2026-11-17T21:00:00Z",
            entry_price: "200.1000",
            exit_date: "2026-12-15",
            exit_filled_at_utc: null,
            exit_price: "140.0000",
            quantity: "45",
            pre_filing_drift_pct: "100.00",
            trade_return_pct: "-30.03",
            benchmark_return_pct: "1.20",
            reason: "T+1 시가 체결 · 보유 평가 중",
          },
        ],
        computed_at_utc: "2026-12-18T01:00:00Z",
      });
    };

    render(
      <I18nProvider>
        <ThemeProvider>
          <DisclosureTimeMachinePanel
            events={[lagged13fEvent]}
            baseUrl="http://test"
            fetchImpl={mockFetch}
          />
        </ThemeProvider>
      </I18nProvider>,
    );

    expect(await screen.findByTestId("lag-erased-alpha-alert")).toHaveTextContent(
      "공시 시차 경고",
    );
    expect(screen.getByTestId("timeline-lag-badge")).toHaveTextContent("+47일 시차");
    expect(screen.getByTestId("timeline-entry-date")).toHaveTextContent("2026-11-17");
    expect(screen.getByTestId("kpi-strategy-return")).toHaveTextContent("-26.50%");
    expect(screen.getByTestId("kpi-alpha")).toHaveTextContent("-27.70%");
    expect(screen.getByTestId("kpi-mdd")).toHaveTextContent("-27.10%");
    expect(requestedHorizons).toEqual([90]);

    // Switch horizon to 1년 (365d)
    await user.click(screen.getByRole("radio", { name: "1년" }));
    await waitFor(() => {
      expect(requestedHorizons).toContain(365);
    });
  });
});

describe("CopyBuyDrawer (USD, KRW, and Kill Switch guard)", () => {
  it("submits USD and KRW OrderIntents through POST /api/v1/orders/intents and blocks on Kill Switch", async () => {
    const user = userEvent.setup();
    const submittedIntents: OrderIntentRequest[] = [];

    const client = new SignalLoomApiClient("http://test", async (input, init) => {
      const url = String(input);
      if (url.endsWith("/quotes/NASDAQ/NVDA")) {
        return jsonResponse({
          symbol: { exchange: "NASDAQ", ticker: "NVDA" },
          currency: "USD",
          last_price: "135.50",
          volume: 900000,
          as_of_utc: "2026-12-18T01:00:00Z",
        });
      }
      if (url.endsWith("/quotes/KRX/005930")) {
        return jsonResponse({
          symbol: { exchange: "KRX", ticker: "005930" },
          currency: "KRW",
          last_price: "58500",
          volume: 12000000,
          as_of_utc: "2026-12-18T01:00:00Z",
        });
      }
      if (url.endsWith("/orders/intents") && init?.method === "POST") {
        const body = JSON.parse(String(init.body)) as OrderIntentRequest;
        submittedIntents.push(body);
        return jsonResponse(
          {
            idempotency_key: `idem-smart-money-${submittedIntents.length.toString().padStart(6, "0")}`,
            strategy_id: body.strategy_id,
            run_id: body.run_id,
            symbol: body.symbol,
            side: body.side,
            quantity: body.quantity,
            order_kind: "limit",
            limit_price: body.spec.kind === "limit" ? body.spec.limit_price : null,
            status: "submitted",
            broker_order_id: `KIS-SM-${submittedIntents.length}`,
            filled_qty: "0",
            avg_fill_price: null,
            rejection_reason: null,
            rationale: body.rationale,
            created_at_utc: "2026-12-18T01:00:00Z",
            updated_at_utc: "2026-12-18T01:00:00Z",
          },
          201,
        );
      }
      return jsonResponse({});
    });

    // 1. USD copy-buy (NASDAQ:NVDA)
    const { rerender } = render(
      <I18nProvider>
        <ThemeProvider>
          <CopyBuyDrawer
            target={{
              symbol: { exchange: "NASDAQ", ticker: "NVDA" },
              nameKo: "엔비디아",
              nameEn: "NVIDIA",
              currency: "USD",
              strategyId: "smart-money-form4",
            }}
            onClose={() => {}}
            safetyBlocked={false}
            apiClient={client}
          />
        </ThemeProvider>
      </I18nProvider>,
    );

    const priceInput = await screen.findByLabelText(/지정가 \(USD\)/);
    await waitFor(() => expect(priceInput).toHaveValue("135.50"));
    expect(screen.getByTestId("copy-buy-estimate")).toHaveTextContent("$135.50");

    await user.click(screen.getByTestId("copy-buy-drawer-submit"));
    expect(await screen.findByTestId("copy-buy-drawer-success")).toHaveTextContent(
      "NASDAQ:NVDA",
    );
    expect(submittedIntents).toHaveLength(1);
    expect(submittedIntents[0]!.symbol).toEqual({ exchange: "NASDAQ", ticker: "NVDA" });

    // 2. KRW copy-buy (KRX:005930)
    rerender(
      <I18nProvider>
        <ThemeProvider>
          <CopyBuyDrawer
            target={{
              symbol: { exchange: "KRX", ticker: "005930" },
              nameKo: "삼성전자",
              nameEn: "Samsung Electronics",
              currency: "KRW",
              strategyId: "smart-money-dart-insider",
            }}
            onClose={() => {}}
            safetyBlocked={false}
            apiClient={client}
          />
        </ThemeProvider>
      </I18nProvider>,
    );

    const krPriceInput = await screen.findByLabelText(/지정가 \(KRW\)/);
    await waitFor(() => expect(krPriceInput).toHaveValue("58500"));
    expect(screen.getByTestId("copy-buy-estimate")).toHaveTextContent("58,500 KRW");

    await user.click(screen.getByTestId("copy-buy-drawer-submit"));
    expect(await screen.findByTestId("copy-buy-drawer-success")).toHaveTextContent(
      "KRX:005930",
    );
    expect(submittedIntents).toHaveLength(2);
    expect(submittedIntents[1]!.symbol).toEqual({ exchange: "KRX", ticker: "005930" });

    // 3. Kill Switch active -> submit button must be disabled & warning rendered (F.2)
    rerender(
      <I18nProvider>
        <ThemeProvider>
          <CopyBuyDrawer
            target={{
              symbol: { exchange: "KRX", ticker: "005930" },
              nameKo: "삼성전자",
              currency: "KRW",
              strategyId: "smart-money-dart-insider",
            }}
            onClose={() => {}}
            safetyBlocked={true}
            apiClient={client}
          />
        </ThemeProvider>
      </I18nProvider>,
    );

    expect(screen.getByTestId("copy-buy-safety-blocked")).toBeVisible();
    const blockedSubmitBtn = screen.getByTestId("copy-buy-drawer-submit");
    expect(blockedSubmitBtn).toHaveAttribute("aria-disabled", "true");
    await user.click(blockedSubmitBtn);
    expect(submittedIntents).toHaveLength(2);
  });
});
