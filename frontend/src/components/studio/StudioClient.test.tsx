import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it } from "vitest";

import { StudioClient } from "@/components/studio/StudioClient";
import { I18nProvider } from "@/design-system/i18n";
import { ThemeProvider } from "@/design-system/theme-provider";
import { SignalLoomApiClient, type FetchLike } from "@/lib/api";
import { STRATEGY_PRESETS } from "@/lib/workflow-graph";
import type { OHLCVBar, WorkflowGraph } from "@/lib/workflow-schemas";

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
      if (url.endsWith("/workflows") && init?.method === "POST") {
        const graph = JSON.parse(String(init.body));
        saves.push(graph);
        return jsonResponse(graph, 201);
      }
      if (url.endsWith("/workflows")) return jsonResponse([saved]);
      if (url.endsWith("/backtests/run")) {
        requests.push(JSON.parse(String(init?.body)));
        return jsonResponse({ code: "unavailable", message: "offline" }, 503);
      }
      return jsonResponse([]);
    }));
    expect(await screen.findByText("실전매매")).toBeInTheDocument();
    expect(screen.getByTestId("kill-switch-status")).toHaveTextContent("발동됨");
    await user.selectOptions(screen.getByLabelText("저장된 전략"), "custom-us");
    expect(screen.getByTestId("sample-source")).toHaveTextContent(/샘플.*NASDAQ:AAPL.*USD/);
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
      if (url.endsWith("/api/v1/workflows") && init?.method === "POST") {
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
    expect(screen.getByText("비주얼 전략 스튜디오")).toBeInTheDocument();
    await user.click(screen.getByText("노드 추가"));
    expect(
      await screen.findByRole("button", { name: /ohlcv_data/i }),
    ).toBeInTheDocument();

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
});
