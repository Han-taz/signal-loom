import { act, cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeAll, describe, expect, it } from "vitest";

import { StudioClient } from "@/components/studio/StudioClient";
import { I18nProvider } from "@/design-system/i18n";
import { ThemeProvider } from "@/design-system/theme-provider";
import { SignalLoomApiClient, type FetchLike } from "@/lib/api";
import { STRATEGY_PRESETS } from "@/lib/workflow-graph";
import type { OHLCVBar, WorkflowGraph } from "@/lib/workflow-schemas";

beforeAll(() => {
  // jsdom does not implement native <dialog> showModal/close methods
  HTMLDialogElement.prototype.showModal ??= function showModal(this: HTMLDialogElement) { this.open = true; };
  HTMLDialogElement.prototype.close ??= function close(this: HTMLDialogElement) { this.open = false; };
});

afterEach(() => {
  cleanup();
  if (typeof window.localStorage?.clear === "function") {
    window.localStorage.clear();
  }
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

function renderStudio(client: SignalLoomApiClient) {
  return render(
    <I18nProvider>
      <ThemeProvider>
        <StudioClient apiClient={client} />
      </ThemeProvider>
    </I18nProvider>,
  );
}

describe("StudioClient visual workflow editor & backtest runner", () => {
  it("does not schedule a late workflow receipt after leaving Studio", async () => {
    const user = userEvent.setup();
    let complete: () => void = () => { throw new Error("Expected a pending workflow save"); };
    let schedules = 0;
    const view = renderStudio(new SignalLoomApiClient("http://test", async (input, init) => {
      const url = String(input);
      if (url.endsWith("/system/status")) return jsonResponse({ trading_mode: "paper", broker: "kis",
        kill_switch: { active: false, reason: "", updated_at_utc: "2026-12-14T01:00:00Z" } });
      if (url.endsWith("/workflows") && init?.method === "POST") {
        return new Promise<Response>((resolve) => { complete = () => resolve(jsonResponse(JSON.parse(String(init.body)), 201)); });
      }
      if (url.endsWith("/schedules") && init?.method === "POST") schedules++;
      return jsonResponse([]);
    }));
    await screen.findByText("모의투자");
    await user.click(screen.getByTestId("start-autopilot"));
    expect(screen.getByTestId("start-autopilot")).toBeDisabled();
    view.unmount();
    await act(async () => complete());
    expect(schedules).toBe(0);
  });

  it("starts from signals only, translates fast Apple rules in English, and refuses live activation", async () => {
    const user = userEvent.setup();
    let posts = 0;
    renderStudio(new SignalLoomApiClient("http://test", async (input, init) => {
      const url = String(input);
      if (init?.method === "POST") posts++;
      if (url.endsWith("/system/status")) return jsonResponse({ trading_mode: "live", broker: "kis",
        kill_switch: { active: false, reason: "", updated_at_utc: "2026-12-14T01:00:00Z" } });
      if (url.includes("/market/symbols/search")) return mockSymbolSearch(url);
      return jsonResponse([]);
    }));
    await user.click(screen.getByTestId("locale-toggle"));
    expect(await screen.findByText("LIVE TRADING")).toBeVisible();
    expect(screen.queryByRole("radio", { name: "Apple" })).toBeNull();
    const searchInput = screen.getByTestId("symbol-search-input");
    await user.click(searchInput);
    await user.type(searchInput, "Apple");
    await user.click(await screen.findByTestId("symbol-option-AAPL"));
    expect(screen.getByTestId("selected-symbol-badge")).toHaveTextContent("Apple · NASDAQ:AAPL");
    await user.click(screen.getByRole("radio", { name: /Fast/ }));
    await user.click(screen.getByRole("radio", { name: /Practice 20%/ }));
    expect(screen.getByTestId("plain-rules")).toHaveTextContent(/Apple.*1-day.*1.5%.*20%.*\$2,000.00/);
    expect(screen.getByRole("radio", { name: "Signals only" })).toBeChecked();
    await user.click(screen.getByRole("radio", { name: "Automatic paper orders" }));
    expect(screen.getByTestId("start-autopilot")).toBeDisabled();
    await user.click(screen.getByTestId("start-autopilot"));
    expect(posts).toBe(0);
  });

  it("rechecks the halt after saving and never registers a schedule under newly blocked status", async () => {
    const user = userEvent.setup();
    let saved = false;
    let schedules = 0;
    renderStudio(new SignalLoomApiClient("http://test", async (input, init) => {
      const url = String(input);
      if (url.endsWith("/system/status")) return jsonResponse({ trading_mode: "paper", broker: "kis",
        kill_switch: { active: saved, reason: "", updated_at_utc: "2026-12-14T01:00:00Z" } });
      if (url.endsWith("/workflows") && init?.method === "POST") {
        saved = true;
        return jsonResponse(JSON.parse(String(init.body)), 201);
      }
      if (url.endsWith("/schedules") && init?.method === "POST") schedules++;
      return jsonResponse([]);
    }));
    await screen.findByText("모의투자");
    await user.click(screen.getByRole("radio", { name: "모의투자 자동매매" }));
    await user.click(screen.getByTestId("start-autopilot"));
    expect(await screen.findByRole("alert")).toHaveTextContent("규칙은 저장했지만");
    expect(screen.getByTestId("kill-switch-status")).toHaveTextContent("발동됨");
    expect(screen.getByTestId("start-autopilot")).toBeDisabled();
    expect(schedules).toBe(0);
  });

  it("reuses both identifiers after an uncertain schedule write and only confirms the server response", async () => {
    const user = userEvent.setup();
    const schedules: unknown[] = [];
    renderStudio(new SignalLoomApiClient("http://test", async (input, init) => {
      const url = String(input);
      if (url.endsWith("/system/status")) return jsonResponse({ trading_mode: "paper", broker: "kis",
        kill_switch: { active: false, reason: "", updated_at_utc: "2026-12-14T01:00:00Z" } });
      if (url.includes("/market/symbols/search")) return mockSymbolSearch(url);
      if (init?.method !== "POST") return jsonResponse([]);
      const body = JSON.parse(String(init.body));
      if (url.endsWith("/workflows")) return jsonResponse(body, 201);
      schedules.push(body);
      if (schedules.length === 1) return jsonResponse({ code: "offline", message: "offline" }, 503);
      return jsonResponse({ ...body, last_run_at_utc: null, last_status: null, last_error: null,
        created_at_utc: "2026-12-15T12:00:00Z", updated_at_utc: "2026-12-15T12:00:00Z" }, 201);
    }));
    await screen.findByText("모의투자");
    await user.click(screen.getByTestId("start-autopilot"));
    expect(await screen.findByRole("alert")).toHaveTextContent("확인하지 못했어요");
    expect(screen.queryByText("지금 1회 시험 실행")).not.toBeInTheDocument();
    await user.click(screen.getByTestId("start-autopilot"));
    expect(await screen.findByText("지금 1회 시험 실행")).toBeVisible();
    expect(schedules).toHaveLength(2);
    expect(schedules[1]).toEqual(schedules[0]);
    expect(schedules[0]).toMatchObject({ enabled: true, execution_policy: "DRY_RUN", market_hours_only: true });
  });

  it("changes the real recipe, keeps expert edits and activates the same paper rules", async () => {
    const user = userEvent.setup();
    const writes: { url: string; body: Record<string, unknown> }[] = [];
    renderStudio(new SignalLoomApiClient("http://test", async (input, init) => {
      const url = String(input);
      if (url.endsWith("/system/status")) return jsonResponse({ trading_mode: "paper", broker: "kis",
        kill_switch: { active: false, reason: "", updated_at_utc: "2026-12-14T01:00:00Z" } });
      if (url.includes("/market/symbols/search")) return mockSymbolSearch(url);
      if (init?.method !== "POST") return jsonResponse([]);
      const body = JSON.parse(String(init.body));
      writes.push({ url, body });
      if (url.endsWith("/backtests/run")) return jsonResponse({ code: "offline", message: "offline" }, 503);
      if (url.endsWith("/workflows")) return jsonResponse(body, 201);
      if (url.endsWith("/run-now")) return jsonResponse({ run_id: "trial", workflow_id: "saved", schedule_id: "trial",
        mode: "paper", execution_policy: "APPROVAL_REQUIRED", as_of_utc: "2026-12-15T12:00:00Z", status: "awaiting_approval",
        intents_emitted: 1, orders_submitted: 0, orders_rejected: 0, halted_reason: null, messages: [] });
      return jsonResponse({ ...body, last_run_at_utc: null, last_status: null, last_error: null,
        created_at_utc: "2026-12-15T12:00:00Z", updated_at_utc: "2026-12-15T12:00:00Z" }, 201);
    }));
    expect(screen.queryByText(/fast_sma|krx-samsung-sma-cross|0\.60/)).not.toBeInTheDocument();
    expect(screen.getByRole("radio", { name: /신호만 구경하기/ })).toBeChecked();
    const searchInput = screen.getByTestId("symbol-search-input");
    await user.click(searchInput);
    await user.type(searchInput, "애플");
    await user.click(await screen.findByTestId("symbol-option-AAPL"));
    expect(screen.getByTestId("plain-rules")).toHaveTextContent(/애플.*3일.*1.5%/);
    await user.clear(searchInput);
    await user.type(searchInput, "마이크로소프트");
    await user.click(await screen.findByTestId("symbol-option-MSFT"));
    await user.click(screen.getByRole("radio", { name: /신중하게/ }));
    await user.click(screen.getByRole("radio", { name: /적당히/ }));
    await user.click(screen.getByRole("radio", { name: /내 승인 후 주문/ }));
    expect(screen.getByTestId("plain-rules")).toHaveTextContent(/마이크로소프트.*5일.*12일.*40%/);
    expect(screen.getByTestId("plain-rules")).toHaveTextContent("$4,000.00");
    await user.click(screen.getByTestId("expert-mode"));
    await user.click(screen.getByRole("button", { name: /지표 · fast_sma/ }));
    const period = screen.getByLabelText("지표 기간 (봉)");
    expect(period).toHaveValue(5);
    await user.clear(period);
    await user.type(period, "4");
    expect(screen.getByTestId("expert-summary")).toHaveTextContent(/4일.*12일/);
    await user.click(screen.getByTestId("easy-mode"));
    expect(screen.getByTestId("plain-rules")).toHaveTextContent(/4일.*12일/);
    await user.click(screen.getByTestId("run-backtest-btn"));
    await waitFor(() => expect(writes).toHaveLength(1));
    const { workflow, bars } = writes[0]!.body;
    expect(bars).toEqual(STRATEGY_PRESETS[2]!.sampleBars.filter(({ symbol }) => symbol.ticker === "MSFT"));
    expect(workflow).toMatchObject({ execution_policy: "APPROVAL_REQUIRED", nodes: expect.arrayContaining([
      expect.objectContaining({ config: expect.objectContaining({ period: 4 }) }),
      expect.objectContaining({ config: expect.objectContaining({ equity_fraction: "0.40" }) }),
      expect.objectContaining({ config: expect.objectContaining({ order_kind: "limit" }) }),
    ]) });
    await user.click(screen.getByTestId("start-autopilot"));
    await user.click(await screen.findByRole("button", { name: "지금 1회 시험 실행" }));
    expect(writes.map(({ url }) => url.split("/").at(-1))).toEqual(["run", "workflows", "schedules", "run-now"]);
    expect(writes[1]!.body.nodes).toEqual((workflow as WorkflowGraph).nodes);
    expect(writes[1]!.body.id).toMatch(/^msft-/);
    expect(writes[2]!.body).toMatchObject({ workflow_id: writes[1]!.body.id, enabled: true,
      market_hours_only: true, execution_policy: "APPROVAL_REQUIRED", interval_seconds: 300 });
    expect(writes[3]!.body).toEqual({ force_market_hours: false });
    expect(await screen.findByText(/승인 대기.*1.*0/)).toBeVisible();
  });

  it("uses saved symbols, edits the shared graph immediately and refuses unsupported samples", async () => {
    const user = userEvent.setup();
    const saved = { ...STRATEGY_PRESETS[1]!.graph, id: "custom-us", name: "US saved" };
    const requests: { workflow: WorkflowGraph; bars: OHLCVBar[] }[] = [];
    const saves: WorkflowGraph[] = [];
    renderStudio(new SignalLoomApiClient("http://test", async (input, init) => {
      const url = String(input);
      if (url.endsWith("/system/status")) return jsonResponse({
        trading_mode: "live", broker: "kis",
        kill_switch: { active: true, reason: "halt", updated_at_utc: "2026-12-14T01:00:00Z" },
      });
      if (init?.method === "POST" && url.includes("/workflows?expected_revision=")) {
        const graph = JSON.parse(String(init.body));
        saves.push(graph);
        return jsonResponse(graph, 201);
      }
      if (url.endsWith("/workflows")) return jsonResponse([saved]);
      if (url.endsWith("/workflows/custom-us")) return jsonResponse(saved);
      if (url.endsWith("/workflows/custom-us/dependencies")) {
        return jsonResponse({ workflow_id: "custom-us", exists: true, revision: 3 });
      }
      if (url.endsWith("/backtests/run")) {
        requests.push(JSON.parse(String(init?.body)));
        return jsonResponse({ code: "unavailable", message: "offline" }, 503);
      }
      return jsonResponse([]);
    }));
    expect(await screen.findByText("실전매매")).toBeInTheDocument();
    expect(screen.getByTestId("kill-switch-status")).toHaveTextContent("발동됨");
    expect(screen.getByTestId("start-autopilot")).toBeDisabled();
    await user.click(screen.getByTestId("expert-mode"));
    await user.selectOptions(screen.getByLabelText("저장된 전략"), "custom-us");
    await waitFor(() => expect(screen.getByTestId("sample-source")).toHaveTextContent(/샘플.*NASDAQ:AAPL.*USD/));
    expect(screen.queryByRole("textbox", { name: /JSON/ })).not.toBeInTheDocument();
    const lookback = screen.getByLabelText("조회 기간 (봉)");
    await user.clear(lookback);
    await user.type(lookback, "17");
    await user.click(screen.getByText("노드 캔버스"));
    expect(screen.getByTestId("strategy-flow-canvas")).toBeInTheDocument();
    await user.click(screen.getByTestId("save-workflow-btn"));
    expect(saves[0]!.nodes[0]!.config.lookback).toBe(17);
    expect(saves[0]!.edges).toEqual(saved.edges);
    await user.click(screen.getByText("간편 빌더"));
    await user.click(screen.getByTestId("run-backtest-btn"));
    await waitFor(() => expect(requests).toHaveLength(1));
    expect(requests[0]!.workflow.nodes[0]!.config.lookback).toBe(17);
    expect(requests[0]!.workflow).toEqual(saves[0]);
    expect(requests[0]!.bars).toEqual(STRATEGY_PRESETS[1]!.sampleBars);
    await user.clear(screen.getByLabelText("종목코드"));
    expect(screen.queryByRole("status", { name: "전략 저장" })).not.toBeInTheDocument();
    await user.type(screen.getByLabelText("종목코드"), "TSLA");
    expect(screen.getByTestId("run-backtest-btn")).toBeDisabled();
    expect(requests).toHaveLength(1);
    await user.click(screen.getByTestId("locale-toggle"));
    expect(screen.getByText("Guided builder")).toBeInTheDocument();
    expect(screen.getByLabelText("Ticker")).toHaveValue("TSLA");
    expect(screen.getByTestId("kill-switch-status")).toHaveTextContent("Orders blocked");
  });

  it("prevents enabling or running an automatic schedule with unverified trading status", async () => {
    const user = userEvent.setup();
    let posts = 0;
    renderStudio(new SignalLoomApiClient("http://test", async (input, init) => {
      if (init?.method === "POST") posts++;
      if (String(input).endsWith("/schedules")) return jsonResponse([{
        schedule_id: "auto-test", workflow_id: "wf-test", name: "Auto", enabled: false,
        interval_seconds: 300, execution_policy: "AUTO", market_hours_only: true,
        last_run_at_utc: null, last_status: null, last_error: null,
        created_at_utc: "2026-12-15T12:00:00Z", updated_at_utc: "2026-12-15T12:00:00Z",
      }]);
      return jsonResponse([]);
    }));
    expect(screen.getByTestId("start-autopilot")).toBeDisabled();
    await user.click(screen.getByTestId("expert-mode"));
    await user.click(screen.getByRole("tab", { name: "스케줄러" }));
    const run = await screen.findByTestId("run-schedule-auto-test");
    expect(run).toBeDisabled();
    expect(screen.getByRole("button", { name: "켜기" })).toBeDisabled();
    await user.click(run);
    expect(posts).toBe(0);
  });

  it("loads node catalog, saves workflow, surfaces 422 rejection, and renders deterministic backtest results", async () => {
    let failFirstSave = true;
    const savedWfs: unknown[] = [];
    const savedScheds: unknown[] = [];
    const fakeFetch: FetchLike = async (input, init) => {
      const url = String(input);
      if (url.endsWith("/api/v1/system/status")) {
        return jsonResponse({
          trading_mode: "paper",
          broker: "kis",
          kill_switch: {
            active: false,
            reason: "",
            updated_at_utc: "2026-12-15T12:00:00Z",
          },
        });
      }
      if (url.endsWith("/api/v1/workflows/node-types")) {
        return jsonResponse([
          {
            type: "ohlcv_data",
            title: "OHLCV Market Data",
            category: "data",
            description: "Fetches historical bars",
            config_schema: {},
          },
          {
            type: "indicator",
            title: "Technical Indicator",
            category: "indicator",
            description: "Computes SMA/EMA/RSI",
            config_schema: {},
          },
        ]);
      }
      if (url.endsWith("/api/v1/workflows") && init?.method === "GET") {
        return jsonResponse(savedWfs);
      }
      if (url.endsWith("/api/v1/schedules") && init?.method === "GET") {
        return jsonResponse(savedScheds);
      }
      if (url.endsWith("/api/v1/schedules") && init?.method === "POST") {
        const parsed = JSON.parse(String(init.body));
        const row = {
          ...parsed,
          last_run_at_utc: null,
          last_status: null,
          last_error: null,
          created_at_utc: "2026-12-15T12:00:00Z",
          updated_at_utc: "2026-12-15T12:00:00Z",
        };
        savedScheds.push(row);
        return jsonResponse(row, 201);
      }
      if (url.endsWith("/api/v1/schedules/paper-loop-1/run-now") && init?.method === "POST") {
        return jsonResponse({
          run_id: "sched-paper-loop-1-1",
          workflow_id: "krx-samsung-sma-cross",
          schedule_id: "paper-loop-1",
          mode: "paper",
          execution_policy: "DRY_RUN",
          as_of_utc: "2026-12-15T12:00:00Z",
          status: "dry_run",
          intents_emitted: 1,
          orders_submitted: 0,
          orders_rejected: 0,
          halted_reason: null,
          messages: ["[DRY_RUN] BUY KRX:005930 qty=1"],
        });
      }
      if (url.includes("/api/v1/workflows?expected_revision=") && init?.method === "POST") {
        if (failFirstSave) {
          failFirstSave = false;
          return jsonResponse(
            {
              code: "workflow_validation_error",
              message: "WorkflowGraph contains a cycle",
              detail: ["WorkflowGraph contains a cycle"],
            },
            422,
          );
        }
        const wfObj = JSON.parse(String(init.body));
        savedWfs.push(wfObj);
        return jsonResponse(wfObj, 201);
      }
      if (url.endsWith("/api/v1/backtests/run") && init?.method === "POST") {
        return jsonResponse({
          run_id: "bt-krx-samsung-sma-cross",
          workflow_id: "krx-samsung-sma-cross",
          bar_count: 30,
          equity_curve: [
            {
              timestamp_utc: "2026-11-01T06:00:00Z",
              equity_krw: "10000000.0000",
              equity_usd: "10000.0000",
              cash_krw: "10000000.0000",
              cash_usd: "10000.0000",
              drawdown_krw_pct: "0.0000",
              drawdown_usd_pct: "0.0000",
            },
            {
              timestamp_utc: "2026-11-30T06:00:00Z",
              equity_krw: "10642500.0000",
              equity_usd: "10000.0000",
              cash_krw: "10642500.0000",
              cash_usd: "10000.0000",
              drawdown_krw_pct: "1.2500",
              drawdown_usd_pct: "0.0000",
            },
          ],
          fills: [
            {
              broker_order_id: "BT-000001",
              idempotency_key: "abc1234567890123",
              symbol: { exchange: "KRX", ticker: "005930" },
              side: "buy",
              quantity: "80",
              fill_price: "74200.0000",
              commission: "890.4000",
              tax: "0",
              slippage_cost: "2968.0000",
              realized_pnl: null,
              filled_at_utc: "2026-11-09T06:00:00Z",
            },
            {
              broker_order_id: "BT-000002",
              idempotency_key: "def1234567890123",
              symbol: { exchange: "KRX", ticker: "005930" },
              side: "sell",
              quantity: "80",
              fill_price: "82400.0000",
              commission: "988.8000",
              tax: "11865.6000",
              slippage_cost: "3296.0000",
              realized_pnl: "643145.6000",
              filled_at_utc: "2026-11-26T06:00:00Z",
            },
          ],
          rejected_orders: [],
          metrics: {
            total_return_krw_pct: "6.4250",
            total_return_usd_pct: "0.0000",
            max_drawdown_krw_pct: "1.2500",
            max_drawdown_usd_pct: "0.0000",
            total_fills: 2,
            closed_trades: 1,
            winning_trades: 1,
            losing_trades: 0,
            win_rate_pct: "100.0000",
            total_commission_krw: "1879.2000",
            total_commission_usd: "0.0000",
            total_tax_krw: "11865.6000",
            total_tax_usd: "0.0000",
            final_equity_krw: "10642500.0000",
            final_equity_usd: "10000.0000",
          },
        });
      }
      return jsonResponse({ code: "not_found", message: "missing" }, 404);
    };

    const user = userEvent.setup();
    const client = new SignalLoomApiClient("http://test", fakeFetch);
    renderStudio(client);

    // Korean default heading + loaded node palette button
    await user.click(screen.getByTestId("expert-mode"));
    expect(screen.getByText("비주얼 전략 스튜디오")).toBeInTheDocument();
    await user.click(screen.getByTestId("open-palette"));
    expect(await screen.findByRole("button", { name: /시세 데이터/ })).toBeInTheDocument();
    expect(screen.queryByText(/ohlcv_data/)).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: /close|닫기/i }));

    // First save fails with 422 -> surfaced cleanly
    await user.click(screen.getByTestId("save-workflow-btn"));
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "workflow_validation_error: WorkflowGraph contains a cycle",
    );

    // Second save succeeds
    await user.click(screen.getByTestId("save-workflow-btn"));
    expect(await screen.findByRole("status", { name: "전략 저장" })).toHaveTextContent(
      "전략이 저장되었습니다 (krx-samsung-sma-cross)",
    );

    // Run backtest -> displays exact metrics and fills
    await user.click(screen.getByTestId("run-backtest-btn"));
    expect(await screen.findByTestId("bt-total-return")).toHaveTextContent(
      "+6.4250%",
    );
    expect(screen.getByTestId("bt-total-fills")).toHaveTextContent(
      "2 / 100.0000%",
    );
    expect(screen.getByTestId("fill-buy")).toBeInTheDocument();
    expect(screen.getByTestId("fill-sell")).toBeInTheDocument();
    await user.click(screen.getByRole("tab", { name: "체결 내역" }));
    expect(screen.getByText("643,146 KRW")).toBeInTheDocument();
    await user.click(screen.getByTestId("easy-mode"));
    expect(screen.getByTestId("backtest-story")).toHaveTextContent(/10,000,000원.*10,642,500원.*\+642,500원.*\+6.425%/);
    expect(screen.getByTestId("trade-story")).toHaveTextContent(/삼성전자 80주.*샀어요.*2일.*5일.*팔았어요/);
    expect(screen.getByTestId("trade-story")).toHaveTextContent(/2026-11-08.*136,900원.*136,463원/);
    await user.click(screen.getByTestId("expert-mode"));
    await user.clear(screen.getByLabelText("조회 기간 (봉)"));
    expect(screen.getByTestId("stale-result")).toBeVisible();
    expect(screen.queryByTestId("bt-total-return")).not.toBeInTheDocument();

    // Register recurring schedule and trigger immediate run-now
    await user.click(screen.getByRole("tab", { name: "스케줄러" }));
    await user.click(screen.getByTestId("create-schedule-btn"));
    const runSchedBtn = await screen.findByTestId("run-schedule-paper-loop-1");
    await user.click(runSchedBtn);
    expect(
      await screen.findByText(/실행 완료 \[dry_run\] — intents:1, submitted:0, rejected:0/),
    ).toBeInTheDocument();
  });

  it("loads real KIS daily bars via API and enables backtesting custom tickers without built-in samples", async () => {
    const user = userEvent.setup();
    const fetchedBarUrls: string[] = [];
    const submittedBars: OHLCVBar[][] = [];
    const realBars: OHLCVBar[] = [
      {
        symbol: { exchange: "NASDAQ", ticker: "TSLA" },
        timestamp_utc: "2026-12-10T21:00:00Z",
        open: "350.00",
        high: "360.00",
        low: "345.00",
        close: "355.00",
        volume: 50000000,
      },
      {
        symbol: { exchange: "NASDAQ", ticker: "TSLA" },
        timestamp_utc: "2026-12-11T21:00:00Z",
        open: "356.00",
        high: "370.00",
        low: "354.00",
        close: "368.00",
        volume: 55000000,
      },
    ];

    renderStudio(
      new SignalLoomApiClient("http://test", async (input, init) => {
        const url = String(input);
        if (url.endsWith("/system/status")) {
          return jsonResponse({
            trading_mode: "paper",
            broker: "kis",
            kill_switch: { active: false, reason: "", updated_at_utc: "2026-12-14T01:00:00Z" },
          });
        }
        if (url.includes("/api/v1/market/bars/NASDAQ/TSLA")) {
          fetchedBarUrls.push(url);
          return jsonResponse({
            symbol: { exchange: "NASDAQ", ticker: "TSLA" },
            bars: realBars,
            source: "broker",
            as_of_utc: "2026-12-17T03:00:00Z",
          });
        }
        if (url.endsWith("/backtests/run") && init?.method === "POST") {
          const payload = JSON.parse(String(init.body)) as { bars: OHLCVBar[] };
          submittedBars.push(payload.bars);
          return jsonResponse({
            run_id: "bt-real-tsla",
            workflow_id: "us-aapl-momentum",
            bar_count: payload.bars.length,
            equity_curve: [
              {
                timestamp_utc: "2026-12-10T21:00:00Z",
                equity_krw: "10000000",
                equity_usd: "10000.00",
                cash_krw: "10000000",
                cash_usd: "10000.00",
                drawdown_krw_pct: "0",
                drawdown_usd_pct: "0",
              },
              {
                timestamp_utc: "2026-12-11T21:00:00Z",
                equity_krw: "10000000",
                equity_usd: "10350.00",
                cash_krw: "10000000",
                cash_usd: "10350.00",
                drawdown_krw_pct: "0",
                drawdown_usd_pct: "0",
              },
            ],
            fills: [],
            rejected_orders: [],
            metrics: {
              total_return_krw_pct: "0",
              total_return_usd_pct: "3.5000",
              max_drawdown_krw_pct: "0",
              max_drawdown_usd_pct: "0",
              total_fills: 0,
              closed_trades: 0,
              winning_trades: 0,
              losing_trades: 0,
              win_rate_pct: "0",
              total_commission_krw: "0",
              total_commission_usd: "0",
              total_tax_krw: "0",
              total_tax_usd: "0",
              final_equity_krw: "10000000",
              final_equity_usd: "10350.00",
            },
          });
        }
        if (url.includes("/market/symbols/search")) return mockSymbolSearch(url);
        return jsonResponse([]);
      }),
    );

    const searchInput = screen.getByTestId("symbol-search-input");
    await user.click(searchInput);
    await user.type(searchInput, "애플");
    await user.click(await screen.findByTestId("symbol-option-AAPL"));
    await user.click(screen.getByTestId("expert-mode"));
    const tickerInput = screen.getByLabelText("종목코드");
    await user.clear(tickerInput);
    await user.type(tickerInput, "TSLA");

    // Sample mode disables backtest for TSLA (no built-in sample)
    expect(screen.getByTestId("run-backtest-btn")).toBeDisabled();

    // Switching to real KIS daily bars enables backtest for TSLA!
    await user.click(screen.getByRole("radio", { name: "실제 KIS 일봉 (120일)" }));
    expect(screen.getByTestId("run-backtest-btn")).toBeEnabled();
    expect(screen.getByTestId("sample-source")).toHaveTextContent(/실제 KIS 일봉.*NASDAQ:TSLA.*USD/);

    await user.click(screen.getByTestId("run-backtest-btn"));
    expect(await screen.findByTestId("bt-total-return")).toHaveTextContent("+3.5000%");
    expect(fetchedBarUrls).toHaveLength(1);
    expect(fetchedBarUrls[0]).toContain("limit=120");
    expect(submittedBars).toEqual([realBars]);
  });

  it("lets beginners pick any discovered LiteLLM model in Easy Mode and persists it on activation", async () => {
    const user = userEvent.setup();
    const savedWorkflows: WorkflowGraph[] = [];
    renderStudio(
      new SignalLoomApiClient("http://test", async (input, init) => {
        const url = String(input);
        if (url.endsWith("/system/status")) {
          return jsonResponse({
            trading_mode: "paper",
            broker: "kis",
            kill_switch: { active: false, reason: "", updated_at_utc: "2026-12-18T01:00:00Z" },
          });
        }
        if (url.endsWith("/llm/models")) {
          return jsonResponse({
            configured: true,
            default_model: "solar-pro4",
            models: [
              "solar-pro4",
              "deepseek-ai/deepseek-v4.1-flash-1017",
              "anthropic/claude-sonnet-4-6",
            ],
          });
        }
        if (url.endsWith("/workflows") && init?.method === "POST") {
          const parsed = JSON.parse(String(init.body)) as WorkflowGraph;
          savedWorkflows.push(parsed);
          return jsonResponse(parsed, 201);
        }
        if (url.endsWith("/schedules") && init?.method === "POST") {
          const body = JSON.parse(String(init.body)) as Record<string, unknown>;
          return jsonResponse(
            {
              ...body,
              last_run_at_utc: null,
              last_status: null,
              last_error: null,
              created_at_utc: "2026-12-18T01:00:00Z",
              updated_at_utc: "2026-12-18T01:00:00Z",
            },
            201,
          );
        }
        return jsonResponse([]);
      }),
    );

    const modelSelect = await screen.findByTestId("easy-ai-model-select");
    await waitFor(() => {
      expect(modelSelect).toHaveTextContent("deepseek-ai/deepseek-v4.1-flash-1017");
    });

    await user.selectOptions(modelSelect, "deepseek-ai/deepseek-v4.1-flash-1017");
    expect(screen.getByTestId("plain-rules")).toHaveTextContent(/AI · deepseek-ai\/deepseek-v4\.1-flash-1017/);

    await user.click(screen.getByTestId("start-autopilot"));
    await waitFor(() => expect(savedWorkflows).toHaveLength(1));

    const aiNode = savedWorkflows[0]!.nodes.find((n) => n.type === "ai_signal");
    expect(aiNode).toBeDefined();
    expect(aiNode!.config.model).toBe("deepseek-ai/deepseek-v4.1-flash-1017");
  });

  it("lets beginners search any KR/US stock by Korean name in Easy Mode and activates with limit order for US", async () => {
    const user = userEvent.setup();
    const savedWorkflows: WorkflowGraph[] = [];
    renderStudio(
      new SignalLoomApiClient("http://test", async (input, init) => {
        const url = String(input);
        if (url.endsWith("/system/status")) {
          return jsonResponse({
            trading_mode: "paper",
            broker: "kis",
            kill_switch: { active: false, reason: "", updated_at_utc: "2026-12-18T01:00:00Z" },
          });
        }
        if (url.includes("/market/symbols/search")) {
          return jsonResponse({
            query: "엔비디아",
            ai_used: false,
            items: [
              {
                symbol: { exchange: "NASDAQ", ticker: "NVDA" },
                name_ko: "엔비디아",
                name_en: "NVIDIA",
                sector_ko: "AI · 반도체",
                sector_en: "AI & Semis",
                asset_type: "stock",
                source: "catalog",
                reason: "",
              },
            ],
          });
        }
        if (url.endsWith("/workflows") && init?.method === "POST") {
          const parsed = JSON.parse(String(init.body)) as WorkflowGraph;
          savedWorkflows.push(parsed);
          return jsonResponse(parsed, 201);
        }
        if (url.endsWith("/schedules") && init?.method === "POST") {
          const body = JSON.parse(String(init.body)) as Record<string, unknown>;
          return jsonResponse(
            {
              ...body,
              last_run_at_utc: null,
              last_status: null,
              last_error: null,
              created_at_utc: "2026-12-18T01:00:00Z",
              updated_at_utc: "2026-12-18T01:00:00Z",
            },
            201,
          );
        }
        return jsonResponse([]);
      }),
    );

    const searchInput = screen.getByTestId("symbol-search-input");
    await user.click(searchInput);
    await user.type(searchInput, "엔비디아");
    const nvda = await screen.findByTestId("symbol-option-NVDA");
    await user.click(nvda);

    expect(screen.getByTestId("selected-symbol-badge")).toHaveTextContent("엔비디아 · NASDAQ:NVDA");
    expect(screen.getByTestId("start-autopilot")).toBeEnabled();

    await user.click(screen.getByTestId("start-autopilot"));
    await waitFor(() => expect(savedWorkflows).toHaveLength(1));

    const dataNode = savedWorkflows[0]!.nodes.find((n) => n.type === "ohlcv_data");
    const intentNode = savedWorkflows[0]!.nodes.find((n) => n.type === "order_intent");
    expect(dataNode!.config.symbol).toEqual({ exchange: "NASDAQ", ticker: "NVDA" });
    expect(intentNode!.config.order_kind).toBe("limit");
  });

  it("lets beginners switch investment techniques (Bollinger, Turtle) in Easy Mode and saves the chosen graph", async () => {
    const user = userEvent.setup();
    const savedWorkflows: WorkflowGraph[] = [];
    renderStudio(
      new SignalLoomApiClient("http://test", async (input, init) => {
        const url = String(input);
        if (url.endsWith("/system/status")) {
          return jsonResponse({
            trading_mode: "paper",
            broker: "kis",
            kill_switch: { active: false, reason: "", updated_at_utc: "2026-12-18T01:00:00Z" },
          });
        }
        if (url.endsWith("/workflows") && init?.method === "POST") {
          const parsed = JSON.parse(String(init.body)) as WorkflowGraph;
          savedWorkflows.push(parsed);
          return jsonResponse(parsed, 201);
        }
        if (url.endsWith("/schedules") && init?.method === "POST") {
          const body = JSON.parse(String(init.body)) as Record<string, unknown>;
          return jsonResponse(
            {
              ...body,
              last_run_at_utc: null,
              last_status: null,
              last_error: null,
              created_at_utc: "2026-12-18T01:00:00Z",
              updated_at_utc: "2026-12-18T01:00:00Z",
            },
            201,
          );
        }
        return jsonResponse([]);
      }),
    );

    await screen.findByText("모의투자");
    const techSelect = screen.getByTestId("easy-technique-select");
    await user.selectOptions(techSelect, "bollinger_reversion");
    expect(screen.getByTestId("plain-rules")).toHaveTextContent(/볼린저 밴드/);

    await user.selectOptions(techSelect, "turtle_breakout");
    expect(screen.getByTestId("plain-rules")).toHaveTextContent(/터틀 돌파/);
    expect(screen.getByTestId("plain-rules")).toHaveTextContent(/종가/);

    await user.click(screen.getByTestId("start-autopilot"));
    await waitFor(() => expect(savedWorkflows).toHaveLength(1));
    expect(
      savedWorkflows[0]!.nodes.some(
        (n) => n.type === "indicator" && n.config.indicator === "donchian_high",
      ),
    ).toBe(true);
  });

  it("defaults Easy Mode allocation to risk-safe 10% and lets users dial exact fine-grained percentages", async () => {
    const user = userEvent.setup();
    renderStudio(
      new SignalLoomApiClient("http://test", async (input) => {
        if (String(input).endsWith("/system/status")) {
          return jsonResponse({
            trading_mode: "paper",
            broker: "kis",
            kill_switch: { active: false, reason: "", updated_at_utc: "2026-12-18T01:00:00Z" },
          });
        }
        return jsonResponse([]);
      }),
    );

    const pctInput = screen.getByTestId("allocation-percent-input");
    expect(pctInput).toHaveValue(10);
    expect(screen.getByTestId("plain-rules")).toHaveTextContent(/10%/);

    await user.click(screen.getByRole("button", { name: "15%" }));
    expect(pctInput).toHaveValue(15);
    expect(screen.getByTestId("plain-rules")).toHaveTextContent(/15%/);
  });
});
