import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it } from "vitest";

import { GuruTrackerClient } from "@/components/gurus/GuruTrackerClient";
import { I18nProvider } from "@/design-system/i18n";
import { ThemeProvider } from "@/design-system/theme-provider";
import { SignalLoomApiClient } from "@/lib/api";
import type { OrderIntentRequest } from "@/lib/schemas";
import type { WorkflowGraph } from "@/lib/workflow-schemas";

afterEach(cleanup);

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });
}

describe("GuruTrackerClient SEC 13F viewer and copy-follow", () => {
  it("filters buys/sells, submits live-quoted copy buy via OrderIntent, and saves Top-5 rebalance strategy", async () => {
    const user = userEvent.setup();
    const submittedIntents: OrderIntentRequest[] = [];
    const savedWorkflows: WorkflowGraph[] = [];

    const client = new SignalLoomApiClient("http://test", async (input, init) => {
      const url = String(input);
      if (url.endsWith("/system/status")) {
        return jsonResponse({
          trading_mode: "paper",
          broker: "kis",
          kill_switch: { active: false, reason: "", updated_at_utc: "2026-12-18T01:00:00Z" },
        });
      }
      if (url.endsWith("/gurus")) {
        return jsonResponse([
          {
            id: "buffett",
            name_ko: "워런 버핏",
            name_en: "Warren Buffett",
            fund_ko: "버크셔 해서웨이",
            fund_en: "Berkshire Hathaway",
            style_ko: "가치투자",
            style_en: "Value",
            cik: "0001067983",
          },
        ]);
      }
      if (url.includes("/gurus/buffett/holdings")) {
        return jsonResponse({
          guru: {
            id: "buffett",
            name_ko: "워런 버핏",
            name_en: "Warren Buffett",
            fund_ko: "버크셔 해서웨이",
            fund_en: "Berkshire Hathaway",
            style_ko: "가치투자",
            style_en: "Value",
            cik: "0001067983",
          },
          source: "sec_edgar_live",
          report_date: "2026-09-30",
          prev_report_date: "2026-06-30",
          filing_date: "2026-11-16",
          filing_url: "https://www.sec.gov/Archives/edgar/data/1067983/index.htm",
          total_value_usd: "100000000",
          holdings_count: 2,
          new_count: 1,
          add_count: 0,
          trim_count: 1,
          exit_count: 0,
          fetched_at_utc: "2026-12-18T01:00:00Z",
          holdings: [
            {
              symbol: { exchange: "NASDAQ", ticker: "NVDA" },
              cusip: "67066G104",
              issuer_name: "NVIDIA CORP",
              name_ko: "엔비디아",
              shares: 100000,
              prev_shares: 0,
              share_delta: 100000,
              change_pct: null,
              value_usd: "60000000",
              weight_pct: "60.00",
              action: "NEW",
              option_type: "",
            },
            {
              symbol: { exchange: "NYSE", ticker: "BAC" },
              cusip: "060505104",
              issuer_name: "BANK OF AMER CORP",
              name_ko: "Bank of America",
              shares: 200000,
              prev_shares: 250000,
              share_delta: -50000,
              change_pct: "-20.00",
              value_usd: "40000000",
              weight_pct: "40.00",
              action: "TRIM",
              option_type: "",
            },
          ],
        });
      }
      if (url.endsWith("/quotes/NASDAQ/NVDA")) {
        return jsonResponse({
          symbol: { exchange: "NASDAQ", ticker: "NVDA" },
          currency: "USD",
          last_price: "135.50",
          volume: 1200000,
          as_of_utc: "2026-12-18T01:00:00Z",
        });
      }
      if (url.endsWith("/orders/intents") && init?.method === "POST") {
        const body = JSON.parse(String(init.body)) as OrderIntentRequest;
        submittedIntents.push(body);
        return jsonResponse(
          {
            idempotency_key: "idem-guru-copy-000001",
            strategy_id: body.strategy_id,
            run_id: body.run_id,
            symbol: body.symbol,
            side: body.side,
            quantity: body.quantity,
            order_kind: "limit",
            limit_price: "135.50",
            status: "submitted",
            broker_order_id: "KIS-GURU-1",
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
      if (url.endsWith("/workflows") && init?.method === "POST") {
        const graph = JSON.parse(String(init.body)) as WorkflowGraph;
        savedWorkflows.push(graph);
        return jsonResponse(graph, 201);
      }
      return jsonResponse([]);
    });

    render(
      <I18nProvider>
        <ThemeProvider>
          <GuruTrackerClient apiClient={client} />
        </ThemeProvider>
      </I18nProvider>,
    );

    expect(await screen.findByText("SEC EDGAR 실시간")).toBeVisible();
    expect(screen.getByText("엔비디아")).toBeVisible();
    expect(screen.getByText("Bank of America")).toBeVisible();

    // Filter to buys only -> Bank of America hidden
    await user.click(screen.getByRole("radio", { name: "산 종목 (신규·확대)" }));
    expect(screen.getByText("엔비디아")).toBeVisible();
    expect(screen.queryByText("Bank of America")).not.toBeInTheDocument();

    // Copy-buy NVDA -> fetches live quote 135.50 -> submits standard OrderIntent
    await user.click(screen.getByTestId("copy-buy-NVDA"));
    const priceInput = await screen.findByLabelText(/지정가/);
    await waitFor(() => expect(priceInput).toHaveValue("135.50"));

    await user.click(screen.getByTestId("confirm-copy-buy-btn"));
    expect(await screen.findByTestId("copy-buy-success")).toHaveTextContent("NASDAQ:NVDA");
    expect(submittedIntents).toHaveLength(1);
    expect(submittedIntents[0]!.symbol).toEqual({ exchange: "NASDAQ", ticker: "NVDA" });
    expect(submittedIntents[0]!.side).toBe("buy");

    // Copy Top 5 as rebalance_allocator workflow with APPROVAL_REQUIRED
    await user.click(screen.getByTestId("copy-guru-portfolio-btn"));
    expect(await screen.findByTestId("guru-portfolio-saved")).toHaveTextContent("guru-buffett-top5");
    expect(savedWorkflows).toHaveLength(1);
    expect(savedWorkflows[0]!.execution_policy).toBe("APPROVAL_REQUIRED");
    expect(savedWorkflows[0]!.nodes[0]!.config.target_weights).toEqual({
      "NASDAQ:NVDA": "0.1000",
      "NYSE:BAC": "0.1000",
    });
    expect(savedWorkflows[0]!.description).toContain("종목당 최대 10%");
  });
});
