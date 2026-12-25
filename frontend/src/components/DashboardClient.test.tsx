import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { emitFillOrderDraft } from "@/components/copilot/copilot-events";
import { DashboardClient } from "@/components/DashboardClient";
import { I18nProvider } from "@/design-system/i18n";
import { ThemeProvider } from "@/design-system/theme-provider";
import type { OrderDraftPayload } from "@/lib/a2ui-schemas";
import { SignalLoomApiClient, type FetchLike } from "@/lib/api";
import { STRATEGY_PRESETS } from "@/lib/workflow-graph";

afterEach(() => {
  cleanup();
  if (typeof window.localStorage?.clear === "function") {
    window.localStorage.clear();
  }
  delete document.documentElement.dataset.theme;
  delete document.documentElement.dataset.marketPalette;
  document.documentElement.lang = "";
});

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });
}

function mockSymbolSearch(url: string): Response {
  const catalog = [
    {
      symbol: { exchange: "KRX", ticker: "005930" },
      name_ko: "삼성전자",
      name_en: "Samsung Electronics",
      sector_ko: "반도체",
      sector_en: "Semiconductors",
      asset_type: "stock",
      source: "catalog",
      reason: "",
    },
    {
      symbol: { exchange: "NASDAQ", ticker: "AAPL" },
      name_ko: "애플",
      name_en: "Apple",
      sector_ko: "빅테크",
      sector_en: "Big Tech",
      asset_type: "stock",
      source: "catalog",
      reason: "",
    },
    {
      symbol: { exchange: "NASDAQ", ticker: "MSFT" },
      name_ko: "마이크로소프트",
      name_en: "Microsoft",
      sector_ko: "클라우드 · AI",
      sector_en: "Cloud & AI",
      asset_type: "stock",
      source: "catalog",
      reason: "",
    },
  ];
  const parsed = new URL(url, "http://test");
  const q = (parsed.searchParams.get("q") ?? "").trim().toLowerCase();
  const items = q
    ? catalog.filter(
        (item) =>
          item.name_ko.toLowerCase().includes(q) ||
          item.name_en.toLowerCase().includes(q) ||
          item.symbol.ticker.toLowerCase().includes(q),
      )
    : catalog;
  return jsonResponse({ query: q, ai_used: false, total: items.length, offset: 0, has_more: false, items });
}

function defaultAccountPayload(krwEquity = "3700000") {
  return {
    balances: {
      KRW: {
        currency: "KRW",
        cash_available: "3000000",
        total_equity: krwEquity,
        daily_pnl: "0",
        peak_equity: krwEquity,
        as_of_utc: "2026-12-14T01:00:00+00:00",
      },
      USD: {
        currency: "USD",
        cash_available: "1500.00",
        total_equity: "1920.00",
        daily_pnl: "0",
        peak_equity: "1920.00",
        as_of_utc: "2026-12-14T01:00:00+00:00",
      },
    },
    positions: [
      {
        symbol: { exchange: "NASDAQ", ticker: "AAPL" },
        quantity: "2",
        avg_cost: "190.00",
        last_price: "210.00",
        currency: "USD",
      },
    ],
  };
}

function renderDashboard(client: SignalLoomApiClient) {
  return render(
    <I18nProvider>
      <ThemeProvider>
        <DashboardClient apiClient={client} pollIntervalMs={0} />
      </ThemeProvider>
    </I18nProvider>,
  );
}

describe("DashboardClient behavioral & safety guarantees (F.2, F.3, D.1)", () => {
  it("enables a confirmed schedule and tests without bypassing market hours", async () => {
    const user = userEvent.setup();
    const graph = STRATEGY_PRESETS[1]!.graph;
    const posts: unknown[] = [];
    const schedule = { schedule_id: "signal", workflow_id: graph.id, name: "애플 신호", enabled: false,
      market_hours_only: true, interval_seconds: 300, execution_policy: "DRY_RUN", last_run_at_utc: null,
      last_status: null, last_error: null, created_at_utc: "2026-12-15T12:00:00Z", updated_at_utc: "2026-12-15T12:00:00Z" };
    renderDashboard(new SignalLoomApiClient("http://test", async (input, init) => {
      const url = String(input);
      if (url.endsWith("/system/status")) return jsonResponse({ trading_mode: "paper", broker: "kis",
        kill_switch: { active: false, reason: "", updated_at_utc: "2026-12-14T01:00:00Z" } });
      if (url.endsWith("/account/summary")) return jsonResponse(defaultAccountPayload());
      if (url.endsWith("/workflows")) return jsonResponse([graph]);
      if (url.endsWith("/schedules")) return jsonResponse([schedule]);
      if (init?.method === "POST") posts.push(JSON.parse(String(init.body)));
      if (url.endsWith("/signal/toggle")) {
        schedule.enabled = true;
        return jsonResponse(schedule);
      }
      if (url.endsWith("/signal/run-now")) return jsonResponse({ ...schedule, run_id: "trial", mode: "paper",
        as_of_utc: schedule.created_at_utc, status: "skipped_market_closed", intents_emitted: 0,
        orders_submitted: 0, orders_rejected: 0, halted_reason: null, messages: [] });
      return jsonResponse([]);
    }));
    await user.click(await screen.findByRole("button", { name: "켜기" }));
    expect(await screen.findByRole("button", { name: "일시중지" })).toBeEnabled();
    await user.click(screen.getByRole("button", { name: "지금 시험 실행" }));
    expect(await screen.findByText(/장 마감으로 건너뜀/)).toBeVisible();
    expect(posts).toEqual([{ enabled: true }, { force_market_hours: false }]);
  });

  it("offers real stock shortcuts, never a developer link, and submits the previewed side and quantity", async () => {
    const user = userEvent.setup();
    const intents: unknown[] = [];
    let halted = false;
    renderDashboard(new SignalLoomApiClient("http://test", async (input, init) => {
      const url = String(input);
      if (url.endsWith("/system/status")) return jsonResponse({ trading_mode: "paper", broker: "kis",
        kill_switch: { active: halted, reason: "", updated_at_utc: "2026-12-14T01:00:00Z" } });
      if (url.endsWith("/account/summary")) return jsonResponse(defaultAccountPayload());
      if (url.includes("/market/symbols/search")) return mockSymbolSearch(url);
      if (init?.method === "POST") {
        intents.push(JSON.parse(String(init.body)));
        return jsonResponse({ code: "rejected", message: "test rejection" }, 422);
      }
      return jsonResponse([]);
    }));
    expect(await screen.findByText("내 모의투자 계좌")).toBeVisible();
    expect(document.querySelector('a[href="/design-system"]')).toBeNull();
    expect(document.querySelector('a[href="/studio?stock=MSFT"]')).toBeInTheDocument();
    await user.click(screen.getByText("수동 주문"));
    expect(screen.queryByRole("radio", { name: "삼성전자" })).toBeNull();
    const searchInput = screen.getByTestId("symbol-search-input");
    await user.click(searchInput);
    await user.type(searchInput, "삼성전자");
    await user.click(await screen.findByTestId("symbol-option-005930"));
    expect(screen.getByTestId("order-selected-symbol")).toHaveTextContent("삼성전자 · KRX:005930");
    await user.click(screen.getByText("5주"));
    await user.click(screen.getByText("팔기"));
    await user.type(screen.getByLabelText("지정가"), "70000");
    expect(screen.getByTestId("order-preview")).toHaveTextContent("삼성전자 5주 · 모의투자 매도");
    expect(screen.getByTestId("order-preview")).toHaveTextContent("350,000원");
    await user.click(screen.getByTestId("submit-order-intent"));
    expect(intents).toMatchObject([{ side: "sell", quantity: "5", symbol: { exchange: "KRX", ticker: "005930" },
      spec: { kind: "limit", limit_price: "70000" } }]);
    await user.clear(searchInput);
    await user.type(searchInput, "마이크로소프트");
    await user.click(await screen.findByTestId("symbol-option-MSFT"));
    expect(screen.getByTestId("order-selected-symbol")).toHaveTextContent("마이크로소프트 · NASDAQ:MSFT");
    await user.click(screen.getByTestId("toggle-custom-ticker"));
    expect(screen.getByLabelText("종목코드")).toHaveValue("MSFT");
    await user.click(screen.getByTestId("toggle-custom-ticker"));
    expect(screen.queryByLabelText("종목코드")).toBeNull();
    await user.click(screen.getByText("사기"));
    await user.click(screen.getByText("10주"));
    expect(screen.getByLabelText("지정가")).toHaveValue("");
    expect(screen.getByTestId("order-preview")).toHaveTextContent("마이크로소프트 10주 · 모의투자 매수");
    await user.type(screen.getByLabelText("지정가"), "410.05");
    await user.click(screen.getByRole("button", { name: "한 주 더하기" }));
    expect(screen.getByTestId("order-preview")).toHaveTextContent("$4,510.55");
    await user.click(screen.getByRole("button", { name: "한 주 빼기" }));
    expect(screen.getByTestId("order-preview")).toHaveTextContent("$4,100.50");
    await user.click(screen.getByTestId("submit-order-intent"));
    expect(intents[1]).toMatchObject({ side: "buy", quantity: "10", symbol: { exchange: "NASDAQ", ticker: "MSFT" },
      spec: { kind: "limit", limit_price: "410.05" } });
    halted = true;
    await user.click(screen.getByTestId("refresh-now"));
    const submit = screen.getByTestId("submit-order-intent");
    expect(submit).toBeDisabled();
    fireEvent.submit(submit.closest("form")!);
    expect(intents).toHaveLength(2);
  });

  it("shows confirmed schedule state and allows pausing, but not restarting, while halted", async () => {
    const user = userEvent.setup();
    const graph = STRATEGY_PRESETS[0]!.graph;
    const schedule = { schedule_id: "daily", workflow_id: graph.id, name: "아침 연습", enabled: true,
      market_hours_only: true, interval_seconds: 300, execution_policy: "AUTO", last_run_at_utc: null,
      last_status: null, last_error: null, created_at_utc: "2026-12-15T12:00:00Z", updated_at_utc: "2026-12-15T12:00:00Z" };
    let writes = 0;
    renderDashboard(new SignalLoomApiClient("http://test", async (input, init) => {
      const url = String(input);
      if (url.endsWith("/system/status")) return jsonResponse({ trading_mode: "paper", broker: "kis",
        kill_switch: { active: true, reason: "halt", updated_at_utc: "2026-12-14T01:00:00Z" } });
      if (url.endsWith("/account/summary")) return jsonResponse(defaultAccountPayload());
      if (url.endsWith("/workflows")) return jsonResponse([graph]);
      if (url.endsWith("/schedules")) return jsonResponse([schedule]);
      if (init?.method === "POST") {
        writes++;
        if (writes === 1) return jsonResponse({ code: "failed", message: "not saved" }, 503);
        schedule.enabled = JSON.parse(String(init.body)).enabled;
        return jsonResponse(schedule);
      }
      return jsonResponse([]);
    }));
    expect(await screen.findByText("아침 연습")).toBeVisible();
    expect(screen.getByRole("button", { name: "지금 시험 실행" })).toBeDisabled();
    await user.click(screen.getByRole("button", { name: "일시중지" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(/일시중지|not saved/);
    await user.click(screen.getByRole("button", { name: "일시중지" }));
    expect(await screen.findByRole("button", { name: "켜기" })).toBeDisabled();
    expect(writes).toBe(2);
  });

  it("renders PAPER mode badge, balances, positions, and keeps Kill Switch non-optimistic on failure", async () => {
    let ksFailNext = true;
    const fakeFetch: FetchLike = async (input, init) => {
      const url = String(input);
      if (url.endsWith("/api/v1/system/status")) {
        return jsonResponse({
          trading_mode: "paper",
          broker: "kis",
          kill_switch: {
            active: false,
            reason: "",
            updated_at_utc: "2026-12-14T01:00:00+00:00",
          },
        });
      }
      if (url.endsWith("/api/v1/account/summary")) {
        return jsonResponse(defaultAccountPayload());
      }
      if (url.includes("/api/v1/orders?")) {
        return jsonResponse([]);
      }
      if (url.endsWith("/api/v1/risk/kill-switch") && init?.method === "POST") {
        if (ksFailNext) {
          ksFailNext = false;
          return jsonResponse(
            { code: "db_error", message: "sqlite busy", detail: null },
            500,
          );
        }
        return jsonResponse({
          active: true,
          reason: "volatility halt",
          updated_at_utc: "2026-12-14T01:05:00+00:00",
        });
      }
      return jsonResponse({ code: "not_found", message: "missing" }, 404);
    };

    const user = userEvent.setup();
    const client = new SignalLoomApiClient("http://test", fakeFetch);
    renderDashboard(client);

    expect(await screen.findByTestId("trading-mode-badge")).toHaveTextContent(
      "모의투자",
    );
    expect(screen.getByTestId("krw-equity")).toHaveTextContent("3,700,000 KRW");
    expect(screen.getByTestId("usd-equity")).toHaveTextContent("$1,920.00");
    expect(screen.getByText("NASDAQ:AAPL")).toBeInTheDocument();
    expect(screen.getByText("+$40.00")).toBeInTheDocument();

    // Attempt Kill Switch activation via Radix AlertDialog when backend fails -> MUST NOT optimistically flip (F.2)
    await user.click(screen.getByTestId("kill-switch-trigger"));
    await user.type(screen.getByLabelText("감사 로그 사유"), "volatility halt");
    await user.click(screen.getByTestId("kill-switch-confirm"));

    expect(await screen.findByRole("alert")).toHaveTextContent("sqlite busy");
    expect(screen.getByTestId("kill-switch-status")).toHaveTextContent(
      "해제됨 — 리스크 엔진 정상 가동",
    );

    // Retry when backend confirms -> state flips strictly from backend truth
    await user.click(screen.getByTestId("kill-switch-confirm"));
    await waitFor(() => {
      expect(screen.getByTestId("kill-switch-status")).toHaveTextContent(
        "발동됨 — 모든 신규 주문 차단",
      );
    });
  });

  it("switches Dark/Light theme, KR/Global palette, and KO/EN locale live", async () => {
    const fakeFetch: FetchLike = async (input) => {
      const url = String(input);
      if (url.endsWith("/api/v1/system/status")) {
        return jsonResponse({
          trading_mode: "paper",
          broker: "kis",
          kill_switch: {
            active: false,
            reason: "",
            updated_at_utc: "2026-12-14T01:00:00+00:00",
          },
        });
      }
      if (url.endsWith("/api/v1/account/summary")) {
        return jsonResponse(defaultAccountPayload());
      }
      return jsonResponse([]);
    };

    const user = userEvent.setup();
    const client = new SignalLoomApiClient("http://test", fakeFetch);
    renderDashboard(client);

    await screen.findByTestId("trading-mode-badge");
    expect(document.documentElement.dataset.theme).toBe("dark");
    const neutral = document.querySelector('div[data-astryx-theme="neutral"]');
    expect(neutral).toHaveAttribute("data-theme", "dark");
    expect(screen.getByText("본문으로 건너뛰기")).toBeInTheDocument();
    expect(document.documentElement.dataset.marketPalette).toBe("kr");
    expect(document.documentElement.lang).toBe("ko");
    expect(screen.getByTestId("trading-mode-badge")).toHaveTextContent("모의투자");

    await user.click(screen.getByTestId("locale-toggle"));
    expect(document.documentElement.lang).toBe("en");
    expect(screen.getByText("Skip to content")).toBeInTheDocument();
    expect(screen.getByTestId("trading-mode-badge")).toHaveTextContent(
      "PAPER MODE",
    );

    await user.click(screen.getByTestId("locale-toggle"));
    expect(document.documentElement.lang).toBe("ko");
    expect(screen.getByTestId("trading-mode-badge")).toHaveTextContent("모의투자");

    await user.click(screen.getByTestId("theme-toggle"));
    expect(document.documentElement.dataset.theme).toBe("light");
    expect(neutral).toHaveAttribute("data-theme", "light");

    await user.click(screen.getByTestId("market-palette-toggle"));
    expect(document.documentElement.dataset.marketPalette).toBe("global");
  });

  it("surfaces backend risk rejection (422) on OrderIntent submission", async () => {
    let attempts = 0;
    const fakeFetch: FetchLike = async (input, init) => {
      const url = String(input);
      if (url.endsWith("/api/v1/system/status")) {
        return jsonResponse({
          trading_mode: "paper",
          broker: "kis",
          kill_switch: {
            active: false,
            reason: "",
            updated_at_utc: "2026-12-14T01:00:00+00:00",
          },
        });
      }
      if (url.endsWith("/api/v1/account/summary")) {
        return jsonResponse(defaultAccountPayload());
      }
      if (url.includes("/api/v1/orders?")) {
        return jsonResponse([]);
      }
      if (url.endsWith("/api/v1/orders/intents") && init?.method === "POST") {
        attempts++;
        return jsonResponse(
          {
            code: "risk_rejected",
            message: "kill_switch_active (halt)",
            detail: ["kill_switch_active (halt)"],
          },
          422,
        );
      }
      return jsonResponse({}, 404);
    };

    const user = userEvent.setup();
    const client = new SignalLoomApiClient("http://test", fakeFetch);
    renderDashboard(client);

    await screen.findByTestId("trading-mode-badge");
    await user.click(screen.getByText("수동 주문"));
    await user.type(screen.getByLabelText("지정가"), "200.00");
    await user.click(screen.getByTestId("submit-order-intent"));

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "긴급 정지가 켜져 있어 주문할 수 없어요 (halt).",
    );
    expect(attempts).toBe(1);
  });

  it("aborts a poll and ignores its late success after a confirmed halt", async () => {
    const user = userEvent.setup();
    const clear = { active: false, reason: "", updated_at_utc: "2026-12-14T01:00:00Z" };
    const status = { trading_mode: "paper", broker: "kis", kill_switch: clear };
    let resolvePoll!: (result: Response) => void;
    let confirm!: (result: Response) => void;
    let signal: AbortSignal | null | undefined;
    let polls = 0;
    let submissions = 0;
    renderDashboard(new SignalLoomApiClient("http://test", async (input, init) => {
      const url = String(input);
      if (url.endsWith("/system/status")) {
        if (++polls === 1) return jsonResponse(status);
        signal = init?.signal;
        return new Promise<Response>((resolve) => { resolvePoll = resolve; });
      }
      if (url.endsWith("/risk/kill-switch")) return new Promise<Response>((resolve) => { confirm = resolve; });
      if (url.endsWith("/account/summary")) return jsonResponse(defaultAccountPayload());
      if (url.endsWith("/orders/intents")) submissions++;
      return jsonResponse([]);
    }));
    await screen.findByText("모의투자");
    await user.click(screen.getByTestId("refresh-now"));
    await user.click(screen.getByTestId("kill-switch-trigger"));
    await user.click(screen.getByTestId("kill-switch-confirm"));
    expect(signal?.aborted).toBe(true);
    expect(screen.getByTestId("submit-order-intent")).toBeDisabled();
    expect(screen.getByTestId("kill-switch-status")).not.toHaveTextContent("발동됨");
    fireEvent.click(screen.getByTestId("refresh-now"));
    expect(polls).toBe(2);
    await act(async () => confirm(jsonResponse({ ...clear, active: true })));
    await act(async () => resolvePoll(jsonResponse(status)));
    expect(screen.getByTestId("kill-switch-status")).toHaveTextContent("발동됨");
    await user.click(screen.getByText("수동 주문"));
    const submit = screen.getByTestId("submit-order-intent");
    expect(submit).toBeDisabled();
    fireEvent.submit(submit.closest("form")!);
    expect(submissions).toBe(0);
  });

  it("fails closed on unknown status and clears market orders when leaving KRX", async () => {
    const user = userEvent.setup();
    let submissions = 0;
    renderDashboard(new SignalLoomApiClient("http://test", async (input, init) => {
      if (init?.method === "POST") submissions++;
      return jsonResponse({ message: String(input) }, 503);
    }));
    await user.click(screen.getByText("수동 주문"));
    const submit = screen.getByTestId("submit-order-intent");
    expect(submit).toBeDisabled();
    fireEvent.submit(submit.closest("form")!);
    expect(submissions).toBe(0);
    await user.click(screen.getByTestId("toggle-custom-ticker"));
    const exchange = screen.getByLabelText("거래소");
    const kind = screen.getByLabelText("주문유형");
    await user.selectOptions(exchange, "KRX");
    await user.selectOptions(kind, "market");
    for (const market of ["NYSE", "NASDAQ", "AMEX"]) {
      await user.selectOptions(exchange, market);
      expect(kind).toHaveValue("limit");
      expect(kind).not.toHaveTextContent("시장가");
    }
  });

  it("prevents stale out-of-order responses from overwriting newer state", async () => {
    const slowHolder: { resolve?: (res: Response) => void } = {};
    let accountCallCount = 0;

    const fakeFetch: FetchLike = async (input) => {
      const url = String(input);
      if (url.endsWith("/api/v1/system/status")) {
        return jsonResponse({
          trading_mode: "paper",
          broker: "kis",
          kill_switch: {
            active: false,
            reason: "",
            updated_at_utc: "2026-12-14T01:00:00+00:00",
          },
        });
      }
      if (url.includes("/api/v1/orders?")) {
        return jsonResponse([]);
      }
      if (url.endsWith("/api/v1/account/summary")) {
        accountCallCount += 1;
        if (accountCallCount === 1) {
          return new Promise<Response>((resolve) => {
            slowHolder.resolve = resolve;
          });
        }
        return jsonResponse(defaultAccountPayload("9900000"));
      }
      return jsonResponse({}, 404);
    };

    const user = userEvent.setup();
    const client = new SignalLoomApiClient("http://test", fakeFetch);
    renderDashboard(client);

    await waitFor(() => {
      expect(accountCallCount).toBe(1);
    });

    await user.click(screen.getByTestId("refresh-now"));
    await waitFor(() => {
      expect(screen.getByTestId("krw-equity")).toHaveTextContent("9,900,000 KRW");
    });

    slowHolder.resolve?.(jsonResponse(defaultAccountPayload("1100000")));
    await new Promise((r) => setTimeout(r, 30));
    expect(screen.getByTestId("krw-equity")).toHaveTextContent("9,900,000 KRW");
  });

  it("loads a live quote into the quick order form and renders starter strategy cards", async () => {
    const user = userEvent.setup();
    const fakeFetch: FetchLike = async (input) => {
      const url = String(input);
      if (url.endsWith("/api/v1/system/status")) {
        return jsonResponse({
          trading_mode: "paper",
          broker: "kis",
          kill_switch: { active: false, reason: "", updated_at_utc: "2026-12-14T01:00:00Z" },
        });
      }
      if (url.endsWith("/api/v1/account/summary")) return jsonResponse(defaultAccountPayload());
      if (url.endsWith("/api/v1/quotes/NASDAQ/AAPL")) {
        return jsonResponse({
          symbol: { exchange: "NASDAQ", ticker: "AAPL" },
          currency: "USD",
          last_price: "212.50",
          volume: 12000,
          as_of_utc: "2026-12-14T01:05:00Z",
        });
      }
      return jsonResponse([]);
    };

    renderDashboard(new SignalLoomApiClient("http://test", fakeFetch));
    expect(await screen.findByText("입문 추천")).toBeInTheDocument();
    expect(screen.getByText("삼성전자 따라하기")).toBeInTheDocument();
    await user.click(screen.getByText("수동 주문"));
    await user.click(screen.getByTestId("load-quote-btn"));
    await waitFor(() => {
      expect(screen.getByLabelText("지정가")).toHaveValue("212.50");
    });
    expect(screen.getByTestId("order-preview")).toHaveTextContent("$212.50");
  });

  it("reconciles open orders via POST /api/v1/orders/reconcile, displays avg fill price, and removes Cancel button", async () => {
    const user = userEvent.setup();
    let reconciled = false;
    let reconcileCalls = 0;

    const fakeFetch: FetchLike = async (input, init) => {
      const url = String(input);
      if (url.endsWith("/api/v1/system/status")) {
        return jsonResponse({
          trading_mode: "paper",
          broker: "kis",
          kill_switch: { active: false, reason: "", updated_at_utc: "2026-12-17T01:00:00Z" },
        });
      }
      if (url.endsWith("/api/v1/account/summary")) return jsonResponse(defaultAccountPayload());
      if (url.endsWith("/api/v1/orders/reconcile") && init?.method === "POST") {
        reconcileCalls += 1;
        reconciled = true;
        return jsonResponse({
          checked: 1,
          updated: 1,
          filled: 1,
          partially_filled: 0,
          cancelled: 0,
          rejected: 0,
          unchanged: 0,
          as_of_utc: "2026-12-17T01:05:00Z",
        });
      }
      if (url.includes("/api/v1/orders?")) {
        return jsonResponse([
          {
            idempotency_key: "reconcile-test-key-0001",
            strategy_id: "samsung-auto",
            run_id: "run-1",
            symbol: { exchange: "KRX", ticker: "005930" },
            side: "buy",
            quantity: "5",
            order_kind: "market",
            limit_price: null,
            status: reconciled ? "filled" : "submitted",
            broker_order_id: "0000022193",
            filled_qty: reconciled ? "5" : "0",
            avg_fill_price: reconciled ? "176720" : null,
            rejection_reason: null,
            rationale: "auto",
            created_at_utc: "2026-12-17T01:00:00Z",
            updated_at_utc: "2026-12-17T01:05:00Z",
          },
        ]);
      }
      return jsonResponse([]);
    };

    renderDashboard(new SignalLoomApiClient("http://test", fakeFetch));
    expect(await screen.findByRole("button", { name: "취소" })).toBeInTheDocument();

    await user.click(screen.getByTestId("reconcile-orders-btn"));
    await waitFor(() => expect(reconcileCalls).toBe(1));
    expect(await screen.findByText("176,720 KRW")).toBeInTheDocument();
    expect(screen.getByText("5/5")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "취소" })).not.toBeInTheDocument();
  });

  it("renders pending APPROVAL_REQUIRED proposals and executes one-click approve and decline", async () => {
    const user = userEvent.setup();
    let pendingItems = [
      {
        approval_id: "appr-live-0001",
        schedule_id: "sched-samsung-appr",
        schedule_name: "삼성전자 · 내 승인 후 주문",
        workflow_id: "wf-samsung",
        intent: {
          strategy_id: "wf-samsung",
          run_id: "run-1",
          symbol: { exchange: "KRX", ticker: "005930" },
          side: "buy",
          quantity: "1",
          spec: { kind: "market" },
          reference_price: "177000",
          rationale: "SMA 돌파",
          created_at_utc: "2026-12-18T00:10:00Z",
        },
        status: "pending",
        decision_reason: "",
        order_idempotency_key: null,
        created_at_utc: "2026-12-18T00:10:00Z",
        expires_at_utc: "2026-12-18T00:40:00Z",
        decided_at_utc: null,
      },
      {
        approval_id: "appr-live-0002",
        schedule_id: "sched-aapl-appr",
        schedule_name: "애플 · 내 승인 후 주문",
        workflow_id: "wf-aapl",
        intent: {
          strategy_id: "wf-aapl",
          run_id: "run-2",
          symbol: { exchange: "NASDAQ", ticker: "AAPL" },
          side: "sell",
          quantity: "2",
          spec: { kind: "limit", limit_price: "325.00" },
          reference_price: "325.00",
          rationale: "목표가 도달",
          created_at_utc: "2026-12-18T00:11:00Z",
        },
        status: "pending",
        decision_reason: "",
        order_idempotency_key: null,
        created_at_utc: "2026-12-18T00:11:00Z",
        expires_at_utc: "2026-12-18T00:41:00Z",
        decided_at_utc: null,
      },
    ];
    const decisions: string[] = [];

    const fakeFetch: FetchLike = async (input, init) => {
      const url = String(input);
      if (url.endsWith("/api/v1/system/status")) {
        return jsonResponse({
          trading_mode: "paper",
          broker: "kis",
          kill_switch: { active: false, reason: "", updated_at_utc: "2026-12-18T00:10:00Z" },
        });
      }
      if (url.endsWith("/api/v1/account/summary")) return jsonResponse(defaultAccountPayload());
      if (url.includes("/api/v1/approvals?approval_status=pending")) {
        return jsonResponse(pendingItems);
      }
      if (url.endsWith("/api/v1/approvals/appr-live-0001/approve") && init?.method === "POST") {
        decisions.push("approve:appr-live-0001");
        const target = pendingItems[0]!;
        pendingItems = pendingItems.filter((x) => x.approval_id !== "appr-live-0001");
        return jsonResponse({
          approval: { ...target, status: "approved", decided_at_utc: "2026-12-18T00:12:00Z" },
          order: {
            idempotency_key: "approved-order-key-0001",
            strategy_id: "wf-samsung",
            run_id: "run-1",
            symbol: { exchange: "KRX", ticker: "005930" },
            side: "buy",
            quantity: "1",
            order_kind: "market",
            limit_price: null,
            status: "submitted",
            broker_order_id: "0000099999",
            filled_qty: "0",
            avg_fill_price: null,
            rejection_reason: null,
            rationale: "SMA 돌파",
            created_at_utc: "2026-12-18T00:12:00Z",
            updated_at_utc: "2026-12-18T00:12:00Z",
          },
        });
      }
      if (url.endsWith("/api/v1/approvals/appr-live-0002/reject") && init?.method === "POST") {
        decisions.push("reject:appr-live-0002");
        const target = pendingItems.find((x) => x.approval_id === "appr-live-0002")!;
        pendingItems = pendingItems.filter((x) => x.approval_id !== "appr-live-0002");
        return jsonResponse({
          ...target,
          status: "rejected",
          decision_reason: "dashboard_declined",
          decided_at_utc: "2026-12-18T00:13:00Z",
        });
      }
      return jsonResponse([]);
    };

    renderDashboard(new SignalLoomApiClient("http://test", fakeFetch));
    expect(await screen.findByTestId("pending-approvals-panel")).toBeVisible();
    expect(screen.getByText("대기 2건")).toBeVisible();

    await user.click(screen.getByTestId("approve-order-appr-live-0001"));
    await waitFor(() => expect(decisions).toContain("approve:appr-live-0001"));
    expect(await screen.findByText("대기 1건")).toBeVisible();

    await user.click(screen.getByTestId("reject-order-appr-live-0002"));
    await waitFor(() => expect(decisions).toContain("reject:appr-live-0002"));
    await waitFor(() =>
      expect(screen.queryByTestId("pending-approvals-panel")).not.toBeInTheDocument(),
    );
  });

  it("lets users delete a registered autopilot rule directly from Home with 2-step confirmation even when Kill Switch is active", async () => {
    const user = userEvent.setup();
    const deleted: string[] = [];
    let schedules = [
      {
        schedule_id: "watch-samsung-abc123",
        workflow_id: "samsung-abc123",
        name: "삼성전자 · 신호만 확인",
        enabled: true,
        interval_seconds: 300,
        market_hours_only: true,
        execution_policy: "DRY_RUN",
        last_run_at_utc: null,
        last_status: null,
        last_error: null,
        created_at_utc: "2026-12-18T00:00:00Z",
        updated_at_utc: "2026-12-18T00:00:00Z",
      },
    ];

    const fakeFetch: FetchLike = async (input, init) => {
      const url = String(input);
      if (url.endsWith("/api/v1/system/status")) {
        return jsonResponse({
          trading_mode: "paper",
          broker: "kis",
          kill_switch: { active: true, reason: "halt", updated_at_utc: "2026-12-18T00:00:00Z" },
        });
      }
      if (url.endsWith("/api/v1/account/summary")) {
        return jsonResponse({ balances: {}, positions: [] });
      }
      if (url.endsWith("/api/v1/schedules")) {
        return jsonResponse(schedules);
      }
      if (url.endsWith("/api/v1/schedules/watch-samsung-abc123") && init?.method === "DELETE") {
        deleted.push("schedule:watch-samsung-abc123");
        schedules = [];
        return new Response(null, { status: 204 });
      }
      if (url.endsWith("/api/v1/workflows/samsung-abc123") && init?.method === "DELETE") {
        deleted.push("workflow:samsung-abc123");
        return new Response(null, { status: 204 });
      }
      return jsonResponse([]);
    };

    renderDashboard(new SignalLoomApiClient("http://test", fakeFetch));
    expect(await screen.findByText("삼성전자 · 신호만 확인")).toBeVisible();

    const deleteBtn = screen.getByTestId("delete-schedule-watch-samsung-abc123");
    expect(deleteBtn).toBeEnabled();
    await user.click(deleteBtn);

    const confirmBtn = screen.getByTestId("confirm-delete-schedule-watch-samsung-abc123");
    await user.click(confirmBtn);

    await waitFor(() =>
      expect(deleted).toEqual(["schedule:watch-samsung-abc123", "workflow:samsung-abc123"]),
    );
    await waitFor(() =>
      expect(screen.queryByText("삼성전자 · 신호만 확인")).not.toBeInTheDocument(),
    );
  });

  const BASE_ORDER = {
    idempotency_key: "rejected-order-key-0001",
    strategy_id: "manual-dashboard",
    run_id: "manual-1",
    symbol: { exchange: "NASDAQ", ticker: "AAPL" },
    side: "buy",
    quantity: "1",
    order_kind: "limit",
    limit_price: "200",
    status: "rejected",
    broker_order_id: null,
    filled_qty: "0",
    avg_fill_price: null,
    rejection_reason: "symbol_weight_exceeds_limit:0.2223541666666666666666666667>0.20; market_closed:NASDAQ",
    rationale: "",
    created_at_utc: "2026-12-18T00:00:00Z",
    updated_at_utc: "2026-12-18T00:00:00Z",
  };

  function dashboardFetch(handle: FetchLike): FetchLike {
    return async (input, init) => {
      const url = String(input);
      if (url.endsWith("/system/status")) return jsonResponse({ trading_mode: "paper", broker: "kis",
        kill_switch: { active: false, reason: "", updated_at_utc: "2026-12-18T00:00:00Z" } });
      if (url.endsWith("/account/summary")) return jsonResponse(defaultAccountPayload());
      return handle(input, init);
    };
  }

  it("shows a rejected manual order in the audit log without a reload and retries it as a new order", async () => {
    const user = userEvent.setup();
    const runIds: string[] = [];
    renderDashboard(new SignalLoomApiClient("http://test", dashboardFetch(async (input, init) => {
      const url = String(input);
      if (url.endsWith("/orders/intents")) {
        runIds.push(JSON.parse(String(init?.body)).run_id);
        return jsonResponse({ code: "risk_rejected", message: BASE_ORDER.rejection_reason,
          detail: BASE_ORDER.rejection_reason.split("; ") }, 422);
      }
      if (url.includes("/orders?")) return jsonResponse(runIds.length ? [BASE_ORDER] : []);
      return jsonResponse([]);
    })));
    await screen.findByText("내 모의투자 계좌");
    await user.click(screen.getByText("수동 주문"));
    await user.type(screen.getByLabelText("지정가"), "200");
    await user.click(screen.getByTestId("submit-order-intent"));

    const log = screen.getByRole("region", { name: "주문 감사 로그" });
    const row = await within(log).findByRole("row", { name: /NASDAQ:AAPL/ });
    expect(row).toHaveTextContent("22.24%가 되어 한 종목 한도 20%를 넘어요. 지금은 NASDAQ 정규장 시간이 아니에요.");
    expect(document.body).not.toHaveTextContent("symbol_weight_exceeds_limit");

    await new Promise((resolve) => setTimeout(resolve, 5));
    await user.click(screen.getByTestId("submit-order-intent"));
    await waitFor(() => expect(runIds).toHaveLength(2));
    expect(runIds[1]).not.toBe(runIds[0]);
  });

  it("never reports success when the server replays a stored rejection", async () => {
    const user = userEvent.setup();
    renderDashboard(new SignalLoomApiClient("http://test", dashboardFetch(async (input) =>
      String(input).endsWith("/orders/intents") ? jsonResponse(BASE_ORDER, 201) : jsonResponse([]))));
    await screen.findByText("내 모의투자 계좌");
    await user.click(screen.getByText("수동 주문"));
    await user.type(screen.getByLabelText("지정가"), "200");
    await user.click(screen.getByTestId("submit-order-intent"));
    expect(await screen.findByRole("alert")).toHaveTextContent("지금은 NASDAQ 정규장 시간이 아니에요.");
    expect(screen.queryByText(/주문 요청이 접수되었습니다/)).toBeNull();
  });

  it("reports the result of a fill sync even when nothing changed", async () => {
    const user = userEvent.setup();
    renderDashboard(new SignalLoomApiClient("http://test", dashboardFetch(async (input) =>
      jsonResponse(String(input).endsWith("/orders/reconcile")
        ? { checked: 0, updated: 0, filled: 0, partially_filled: 0, cancelled: 0, rejected: 0, unchanged: 0,
            as_of_utc: "2026-12-18T00:00:00Z" }
        : []))));
    await screen.findByText("내 모의투자 계좌");
    await user.click(screen.getByTestId("reconcile-orders-btn"));
    expect(await screen.findByText(/확인할 미체결 주문이 없어요/)).toBeVisible();
  });

  it("explains a risk rejection on the approval card it belongs to and offers skipping", async () => {
    const user = userEvent.setup();
    const approval = (id: string) => ({
      approval_id: id, schedule_id: "sched", schedule_name: id, workflow_id: "wf",
      intent: { strategy_id: "wf", run_id: id, symbol: { exchange: "KRX", ticker: "005930" }, side: "buy",
        quantity: "10", spec: { kind: "limit", limit_price: "177000" }, reference_price: "177000", rationale: "",
        created_at_utc: "2026-12-18T00:00:00Z" },
      status: "pending", decision_reason: "", order_idempotency_key: null,
      created_at_utc: "2026-12-18T00:00:00Z", expires_at_utc: "2026-12-18T00:30:00Z", decided_at_utc: null,
    });
    renderDashboard(new SignalLoomApiClient("http://test", dashboardFetch(async (input) => {
      const url = String(input);
      if (url.endsWith("/approve")) return jsonResponse({ code: "risk_rejected", message: "",
        detail: ["order_notional_exceeds_limit:1770000>1000000"] }, 422);
      if (url.includes("/approvals?")) return jsonResponse([approval("approval-1"), approval("approval-2")]);
      return jsonResponse([]);
    })));
    await user.click(await screen.findByTestId("approve-order-approval-1"));
    const card = screen.getByTestId("pending-approval-approval-1");
    const alert = await within(card).findByRole("alert");
    expect(alert).toHaveTextContent("1회 매수 한도를 넘어요 (주문 1,770,000원, 한도 1,000,000원).");
    expect(alert).toHaveTextContent("건너뛰기");
    expect(within(screen.getByTestId("pending-approval-approval-2")).queryByRole("alert")).toBeNull();
  });

  it("opens the manual order form and scrolls to it when the assistant fills a draft", async () => {
    const scrolled: Element[] = [];
    const original = Element.prototype.scrollIntoView;
    Element.prototype.scrollIntoView = function scrollIntoView() { scrolled.push(this); };
    try {
      renderDashboard(new SignalLoomApiClient("http://test", dashboardFetch(async () => jsonResponse([]))));
      await screen.findByText("내 모의투자 계좌");
      expect(scrolled).toHaveLength(0);
      act(() => emitFillOrderDraft({ exchange: "NASDAQ", ticker: "MSFT", name: "Microsoft", side: "buy",
        order_kind: "limit", quantity: "3", limit_price: "410" } as OrderDraftPayload));
      expect(scrolled).toHaveLength(1);
      expect(scrolled[0]).toContainElement(screen.getByLabelText("수량"));
      expect(scrolled[0]).toHaveAttribute("open");
    } finally {
      Element.prototype.scrollIntoView = original;
    }
  });

  it("keeps polling a radar scan started from the dashboard until the server finishes it", async () => {
    vi.useFakeTimers();
    let reads = 0;
    let started = false;
    const radarFetch = vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = String(input);
      if (url.endsWith("/radar/scan")) {
        started = true;
        return jsonResponse({ accepted: true, coalesced: false, scope: "tier1", message: "" }, 202);
      }
      if (url.includes("/radar/briefing")) {
        if (started) reads += 1;
        return jsonResponse({ generated_at_utc: new Date().toISOString(), is_scanning: started && reads < 3 });
      }
      return jsonResponse({ code: "not_found", message: "missing" }, 404);
    });
    try {
      renderDashboard(new SignalLoomApiClient("http://test", dashboardFetch(async () => jsonResponse([]))));
      await act(() => vi.advanceTimersByTimeAsync(0));
      fireEvent.click(screen.getByTestId("radar-trigger-scan-btn"));
      await act(() => vi.advanceTimersByTimeAsync(0));
      await act(() => vi.advanceTimersByTimeAsync(4_500));
      expect(screen.getByTestId("radar-freshness-badge")).toHaveTextContent("스캔 중");
      await act(() => vi.advanceTimersByTimeAsync(2_000));
      expect(screen.getByTestId("radar-freshness-badge")).not.toHaveTextContent("스캔 중");
      expect(reads).toBe(3);
    } finally {
      radarFetch.mockRestore();
      vi.useRealTimers();
    }
  });

  it("keeps the order key and reports no success while the broker outcome is unknown", async () => {
    const runIds: string[] = [];
    const user = userEvent.setup();
    renderDashboard(new SignalLoomApiClient("http://test", async (input, init) => {
      const url = String(input);
      if (url.endsWith("/system/status")) return jsonResponse({ trading_mode: "paper", broker: "kis",
        kill_switch: { active: false, reason: "", updated_at_utc: "2026-12-14T01:00:00Z" } });
      if (url.endsWith("/account/summary")) return jsonResponse(defaultAccountPayload());
      if (url.endsWith("/orders/intents") && init?.method === "POST") {
        const intent = JSON.parse(String(init.body)) as Record<string, unknown> & { run_id: string };
        runIds.push(intent.run_id);
        return jsonResponse({ idempotency_key: "k1-unknown-outcome-0001", strategy_id: "manual-dashboard", run_id: intent.run_id,
          symbol: intent.symbol, side: intent.side, quantity: intent.quantity, order_kind: "limit",
          limit_price: "200.00", status: "unknown_submit", broker_order_id: null, rejection_reason: null, rationale: "test",
          created_at_utc: "2026-12-14T01:00:00Z", updated_at_utc: "2026-12-14T01:00:00Z" }, 201);
      }
      return jsonResponse([]);
    }));
    await screen.findByTestId("trading-mode-badge");
    await user.click(screen.getByText("수동 주문"));
    await user.type(screen.getByLabelText("지정가"), "200.00");
    await user.click(screen.getByTestId("submit-order-intent"));
    expect(await screen.findByRole("alert")).toHaveTextContent("증권사 접수 여부를 아직 확인하지 못했어요");
    await user.click(screen.getByTestId("submit-order-intent"));
    expect(runIds).toHaveLength(2);
    expect(runIds[1]).toBe(runIds[0]);
    expect(screen.queryByText(/주문 요청이 접수되었습니다/)).toBeNull();
  });

  it("halts trading while the status endpoint is failing", async () => {
    const user = userEvent.setup();
    const halts: unknown[] = [];
    renderDashboard(new SignalLoomApiClient("http://test", async (input, init) => {
      if (String(input).endsWith("/risk/kill-switch")) {
        const body = JSON.parse(String(init?.body)) as { active: boolean; reason: string };
        halts.push(body);
        return jsonResponse({ ...body, updated_at_utc: "2026-12-14T01:05:00Z" });
      }
      return jsonResponse({ code: "unavailable", message: "down", detail: null }, 503);
    }));
    await screen.findAllByRole("alert");
    await user.click(screen.getByTestId("kill-switch-trigger"));
    await user.click(screen.getByTestId("kill-switch-confirm"));
    await waitFor(() => expect(halts).toEqual([{ active: true, reason: "operator-halt" }]));
    await waitFor(() => expect(screen.queryByTestId("kill-switch-confirm")).toBeNull());
  });

  describe("an order the broker never confirmed", () => {
    const order = {
      idempotency_key: "k1-unknown-outcome-0001", strategy_id: "s", run_id: "r",
      symbol: { exchange: "NASDAQ", ticker: "AAPL" }, side: "buy", quantity: "1", order_kind: "limit",
      limit_price: "200.00", status: "unknown_submit", broker_order_id: null,
      rejection_reason: "transport_uncertain: timeout", rationale: "",
      created_at_utc: "2026-12-14T01:00:00Z", updated_at_utc: "2026-12-14T01:00:00Z",
    };

    function renderWithOrder(respond: (body: unknown) => Response, record: object = order) {
      const bodies: unknown[] = [];
      renderDashboard(new SignalLoomApiClient("http://test", async (input, init) => {
        const url = String(input);
        if (url.endsWith("/system/status")) return jsonResponse({ trading_mode: "paper", broker: "kis",
          kill_switch: { active: false, reason: "", updated_at_utc: "2026-12-14T01:00:00Z" } });
        if (url.endsWith("/account/summary")) return jsonResponse(defaultAccountPayload());
        if (url.includes("/orders?")) return jsonResponse([record]);
        if (url.endsWith("/orders/k1-unknown-outcome-0001/resolve")) {
          bodies.push(JSON.parse(String(init?.body)));
          return respond(bodies.at(-1));
        }
        return jsonResponse([]);
      }));
      return bodies;
    }

    it("is closed as not placed only after the operator gives a reason", async () => {
      const user = userEvent.setup();
      const bodies = renderWithOrder(() => jsonResponse({ ...order, status: "rejected" }));
      await user.click(await screen.findByTestId("resolve-order-btn"));
      expect(screen.getByTestId("resolve-order-confirm")).toBeDisabled();
      await user.type(screen.getByLabelText("확인한 내용"), "앱에 주문 없음");
      await user.click(screen.getByTestId("resolve-order-confirm"));
      await waitFor(() => expect(screen.queryByTestId("resolve-order-confirm")).toBeNull());
      expect(bodies).toEqual([
        { reason: "앱에 주문 없음", broker_order_id: null, ruled_out_broker_order_ids: [] },
      ]);
    });

    it.each([
      ["0030012345", { broker_order_id: "0030012345", ruled_out_broker_order_ids: [] }],
      ["모두 이 주문이 아니에요", { broker_order_id: null, ruled_out_broker_order_ids: ["0030012345"] }],
    ])("asks about a listed broker order and sends the answer %s", async (choice, expected) => {
      const user = userEvent.setup();
      let calls = 0;
      const bodies = renderWithOrder(() => ++calls === 1
        ? jsonResponse({ code: "order_may_exist_at_broker", message: "maybe", detail: ["0030012345"] }, 409)
        : jsonResponse({ ...order, status: "submitted", broker_order_id: "0030012345" }));
      await user.click(await screen.findByTestId("resolve-order-btn"));
      await user.type(screen.getByLabelText("확인한 내용"), "checked");
      await user.click(screen.getByTestId("resolve-order-confirm"));
      const option = await screen.findByRole("radio", { name: choice });
      expect(screen.getByTestId("resolve-order-confirm")).toBeDisabled();
      await user.click(option);
      await user.click(screen.getByTestId("resolve-order-confirm"));
      await waitFor(() => expect(bodies).toHaveLength(2));
      expect(bodies[1]).toEqual({ reason: "checked", ...expected });
    });

    it("says so when the broker proves that an order closed as not placed was placed", async () => {
      const user = userEvent.setup();
      renderWithOrder(() => jsonResponse({ ...order, status: "filled", broker_order_id: "0030012345" }));
      await user.click(await screen.findByTestId("resolve-order-btn"));
      await user.type(screen.getByLabelText("확인한 내용"), "앱에 주문 없음");
      await user.click(screen.getByTestId("resolve-order-confirm"));
      expect(await screen.findByText(/증권사 기록에서 이 주문을 찾았어요 \(주문번호 0030012345\)/)).toBeVisible();
      await user.click(screen.getByRole("button", { name: "확인" }));
      expect(screen.queryByText(/증권사 기록에서/)).toBeNull();
    });

    it("keeps the dialog open with the error when the broker cannot be checked", async () => {
      const user = userEvent.setup();
      renderWithOrder(() => jsonResponse({ code: "broker_unavailable", message: "KIS down", detail: null }, 503));
      await user.click(await screen.findByTestId("resolve-order-btn"));
      await user.type(screen.getByLabelText("확인한 내용"), "checked");
      await user.click(screen.getByTestId("resolve-order-confirm"));
      expect(await screen.findByText(/KIS down/)).toBeVisible();
      expect(screen.getByTestId("resolve-order-confirm")).toBeEnabled();
    });

    it("is not offered once the order has a broker number", async () => {
      renderWithOrder(() => jsonResponse({}), { ...order, broker_order_id: "0030012345" });
      await screen.findByText("0030012345");
      expect(screen.queryByTestId("resolve-order-btn")).toBeNull();
    });
  });
});
