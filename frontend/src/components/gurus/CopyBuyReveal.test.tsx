import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { GuruTrackerClient } from "@/components/gurus/GuruTrackerClient";
import { I18nProvider } from "@/design-system/i18n";
import { ThemeProvider } from "@/design-system/theme-provider";
import { SignalLoomApiClient } from "@/lib/api";

const NOW = "2026-12-18T01:00:00Z";
const GURU = {
  id: "buffett", name_ko: "워런 버핏", name_en: "Warren Buffett", fund_ko: "버크셔 해서웨이",
  fund_en: "Berkshire Hathaway", style_ko: "가치투자", style_en: "Value", cik: "0001067983",
};
const SAMPLE_REASON = "예시 데이터라 주문할 수 없어요";

function holdings(source: string) {
  return {
    guru: GURU, source, report_date: "2026-09-30", prev_report_date: "2026-06-30",
    filing_date: "2026-11-16", filing_url: "https://www.sec.gov/", total_value_usd: "100000000",
    holdings_count: 1, new_count: 1, add_count: 0, trim_count: 0, exit_count: 0, fetched_at_utc: NOW,
    holdings: [{
      symbol: { exchange: "NASDAQ", ticker: "NVDA" }, cusip: "67066G104", issuer_name: "NVIDIA CORP",
      name_ko: "엔비디아", shares: 100000, prev_shares: 0, share_delta: 100000, change_pct: null,
      value_usd: "60000000", weight_pct: "60.00", action: "NEW", option_type: "",
    }],
  };
}

function filing(source: "sec_form4" | "opendart_insider", data_origin: string) {
  const kr = source === "opendart_insider";
  return {
    event_id: `${source}:1`, source, data_origin,
    symbol: kr ? { exchange: "KRX", ticker: "005930" } : { exchange: "NASDAQ", ticker: "NVDA" },
    name_ko: kr ? "삼성전자" : "엔비디아", name_en: kr ? "Samsung Electronics" : "NVIDIA",
    actor_name: "내부자", actor_role: "Director", action_code: kr ? "INSIDER_BUY" : "P",
    currency: kr ? "KRW" : "USD", shares: "5000", price: "100", amount: "500000",
    ownership_delta_pct: null, post_transaction_shares: null, trade_date: "2026-12-08",
    filed_at_utc: "2026-12-10T09:00:00Z", disclosure_lag_days: 2, cluster_count: 1,
    accession_no: "1", filing_url: "https://dart.fss.or.kr/", note: "",
  };
}

function backend(origin: "live_api" | "curated_snapshot", replies: [number, unknown][] = []) {
  const orders: string[] = [];
  const respond = async (input: RequestInfo | URL, init?: RequestInit): Promise<Response> => {
    const url = String(input);
    let body: unknown = [];
    let status = 200;
    if (url.endsWith("/orders/intents")) {
      [status, body] = replies[orders.length] ?? [status, body];
      orders.push(String(init?.body));
    }
    if (url.endsWith("/system/status")) {
      body = { trading_mode: "paper", broker: "kis", kill_switch: { active: false, reason: "", updated_at_utc: NOW } };
    } else if (url.endsWith("/gurus")) body = [GURU];
    else if (url.includes("/holdings")) body = holdings(origin === "live_api" ? "sec_edgar_live" : origin);
    else if (url.includes("/quotes/")) {
      const [exchange, ticker] = url.split("/").slice(-2);
      body = { symbol: { exchange, ticker }, currency: exchange === "KRX" ? "KRW" : "USD",
        last_price: "100", volume: 1, as_of_utc: NOW };
    } else if (url.includes("/smart-money/time-machine")) {
      const { events: [event] } = JSON.parse(String(init?.body)) as { events: [ReturnType<typeof filing>] };
      body = {
        run_id: "tm", currency: event.currency, benchmark_symbol: { exchange: "KRX", ticker: "069500" },
        horizon_days: 90, total_events: 1, executed_events: 0, skipped_events: 1,
        strategy_return_pct: "0", max_drawdown_pct: "0", lag_erased_alpha: false,
        equity_curve: [], fills: [], computed_at_utc: NOW,
        audits: [{ ...event, status: "skipped_no_bars" }],
      };
    } else if (url.includes("/smart-money/")) {
      const kr = url.includes("/opendart");
      body = {
        source: kr ? "opendart" : "sec_form4", configured: origin === "live_api", data_origin: origin,
        items: [filing(kr ? "opendart_insider" : "sec_form4", origin)], total: 1, fetched_at_utc: NOW, notice: "",
      };
    }
    return new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
  };
  vi.stubGlobal("fetch", respond);
  render(
    <I18nProvider><ThemeProvider>
      <GuruTrackerClient apiClient={new SignalLoomApiClient("http://test", respond)} />
    </ThemeProvider></I18nProvider>,
  );
  return orders;
}

let revealed: Element[] = [];

beforeEach(() => {
  revealed = [];
  Element.prototype.scrollIntoView = function scrollIntoView() { revealed.push(this); };
  HTMLDialogElement.prototype.showModal = function showModal() { this.setAttribute("open", ""); };
  HTMLDialogElement.prototype.close = function close() { this.removeAttribute("open"); };
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  Reflect.deleteProperty(Element.prototype, "scrollIntoView");
  Reflect.deleteProperty(HTMLDialogElement.prototype, "showModal");
  Reflect.deleteProperty(HTMLDialogElement.prototype, "close");
});

const TABS = [
  ["국내 공시 (OpenDART)", "005930"],
  ["미국 내부자 (Form 4)", "NVDA"],
] as const;

describe("copy-buy panels opened from a table row", () => {
  it("reveals and focuses the 13F order panel on every click, including the same row twice", async () => {
    const user = userEvent.setup();
    backend("live_api");
    const row = await screen.findByTestId("copy-buy-NVDA");
    for (const clicks of [1, 2]) {
      await user.click(row);
      const panel = screen.getByRole("region", { name: "엔비디아 따라 사기" });
      await waitFor(() => expect(panel).toHaveFocus());
      expect(revealed).toEqual(Array(clicks).fill(panel));
    }
  });

  it.each(TABS)("%s: reveals the time machine and orders through a modal drawer", async (tab, ticker) => {
    const user = userEvent.setup();
    backend("live_api");
    await user.click(await screen.findByRole("radio", { name: tab }));
    await user.click(await screen.findByTestId(`time-machine-btn-${ticker}`));
    const panel = screen.getByRole("region", { name: "타임머신 검증 결과" });
    await waitFor(() => expect(panel).toHaveFocus());
    expect(revealed).toEqual([panel]);

    await user.click(screen.getByTestId(`copy-buy-btn-${ticker}`));
    expect(await screen.findByTestId("copy-buy-drawer-submit")).toBeVisible();
  });
});

describe("sample data cannot be ordered", () => {
  it.each(TABS)("%s: blocks the row and its time machine result", async (tab, ticker) => {
    const user = userEvent.setup();
    const orders = backend("curated_snapshot");
    await user.click(await screen.findByRole("radio", { name: tab }));
    const row = await screen.findByTestId(`insider-row-${ticker}`);
    expect(row).toHaveTextContent(SAMPLE_REASON);
    await user.click(within(row).getByRole("button", { name: /따라 사기/ }));

    await user.click(within(row).getByRole("button", { name: /타임머신 검증/ }));
    const audit = screen.getByRole("region", { name: "타임머신 검증 결과" });
    expect(await within(audit).findByText(SAMPLE_REASON)).toBeVisible();
    await user.click(within(audit).getByRole("button", { name: /따라 사기/ }));

    expect(screen.queryByTestId("copy-buy-drawer-submit")).not.toBeInTheDocument();
    expect(orders).toEqual([]);
  });

  it("blocks 13F rows served from the fallback snapshot", async () => {
    const user = userEvent.setup();
    const orders = backend("curated_snapshot");
    const button = await screen.findByTestId("copy-buy-NVDA");
    expect(screen.getByText(SAMPLE_REASON)).toBeVisible();
    await user.click(button);
    expect(screen.queryByTestId("copy-buy-panel")).not.toBeInTheDocument();
    expect(orders).toEqual([]);
  });
});

describe("sample 13F rebalance", () => {
  it("does not save a strategy built from invented holdings", async () => {
    backend("curated_snapshot");
    const button = await screen.findByTestId("copy-guru-portfolio-btn");
    expect(button.getAttribute("aria-disabled") === "true" || (button as HTMLButtonElement).disabled).toBe(true);
  });
});

describe("13F copy buy retry", () => {
  it("reuses the order key after a gateway timeout", async () => {
    const runIds: string[] = [];
    const respond = async (input: RequestInfo | URL, init?: RequestInit): Promise<Response> => {
      const url = String(input);
      let body: unknown = [];
      let status = 200;
      if (url.endsWith("/orders/intents")) {
        runIds.push((JSON.parse(String(init?.body)) as { run_id: string }).run_id);
        status = 504;
        body = { code: "backend_timeout", message: "timed out", detail: null };
      } else if (url.endsWith("/system/status")) {
        body = { trading_mode: "paper", broker: "kis", kill_switch: { active: false, reason: "", updated_at_utc: NOW } };
      } else if (url.endsWith("/gurus")) body = [GURU];
      else if (url.includes("/holdings")) body = holdings("sec_edgar_live");
      else if (url.includes("/quotes/")) {
        body = { symbol: { exchange: "NASDAQ", ticker: "NVDA" }, currency: "USD", last_price: "100", volume: 1, as_of_utc: NOW };
      }
      return new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
    };
    vi.stubGlobal("fetch", respond);
    render(
      <I18nProvider><ThemeProvider>
        <GuruTrackerClient apiClient={new SignalLoomApiClient("http://test", respond)} />
      </ThemeProvider></I18nProvider>,
    );
    const user = userEvent.setup();
    await user.click(await screen.findByTestId("copy-buy-NVDA"));
    const submit = await screen.findByRole("button", { name: "지정가로 따라 사기" });
    await waitFor(() => expect(submit).toBeEnabled());
    await user.click(submit);
    await waitFor(() => expect(runIds).toHaveLength(1));
    await new Promise((resolve) => setTimeout(resolve, 5));
    await user.click(submit);
    await waitFor(() => expect(runIds).toHaveLength(2));
    expect(runIds[1]).toBe(runIds[0]);
  });
});

type Reply = [status: number, body: unknown];

describe("copy buy order outcomes", () => {
  const record = (status: string, reason: string | null) => ({
    idempotency_key: "copy-order-key-000001", strategy_id: "s", run_id: "r",
    symbol: { exchange: "NASDAQ", ticker: "NVDA" }, side: "buy", quantity: "1", order_kind: "limit",
    limit_price: "100", status, broker_order_id: null, rejection_reason: reason, rationale: "",
    created_at_utc: NOW, updated_at_utc: NOW,
  });
  const TIMEOUT: Reply = [504, { code: "backend_timeout", message: "timed out", detail: null }];
  const REJECTED: Reply = [422, { code: "risk_rejected", message: "no", detail: ["market_closed:NASDAQ"] }];
  const STORED_REJECTION: Reply = [201, record("rejected", "market_closed:NASDAQ")];
  const UNCONFIRMED: Reply = [201, record("unknown_submit", null)];

  const SCREENS = [
    { name: "drawer", submit: () => screen.findByTestId("copy-buy-drawer-submit"),
      open: async (user: ReturnType<typeof userEvent.setup>) => {
        await user.click(await screen.findByRole("radio", { name: "미국 내부자 (Form 4)" }));
        const row = await screen.findByTestId("insider-row-NVDA");
        await user.click(within(row).getByRole("button", { name: /따라 사기/ }));
      } },
    { name: "13F panel", submit: () => screen.findByRole("button", { name: "지정가로 따라 사기" }),
      open: async (user: ReturnType<typeof userEvent.setup>) => {
        await user.click(await screen.findByTestId("copy-buy-NVDA"));
      } },
  ];

  async function submitTwice(where: typeof SCREENS[number], first: Reply, second: Reply) {
    const user = userEvent.setup();
    const orders = backend("live_api", [first, second]);
    await where.open(user);
    const submit = await where.submit();
    await waitFor(() => expect(submit).toBeEnabled());
    await user.click(submit);
    await waitFor(() => expect(orders).toHaveLength(1));
    await new Promise((resolve) => setTimeout(resolve, 20));
    await waitFor(() => expect(submit).toBeEnabled());
    await user.click(submit);
    await waitFor(() => expect(orders).toHaveLength(2));
    await new Promise((resolve) => setTimeout(resolve, 20));
    return orders.map((body) => (JSON.parse(body) as { run_id: string }).run_id);
  }

  describe.each(SCREENS)("$name", (where) => {
    it("shows a replayed rejection as a rejection", async () => {
      const [first, second] = await submitTwice(where, TIMEOUT, STORED_REJECTION);
      expect(second).toBe(first);
      expect(screen.queryByText(/주문 접수 완료/)).toBeNull();
      expect(screen.getByRole("alert")).toHaveTextContent("NASDAQ 정규장 시간이 아니에요");
    });

    it("shows a replayed cancelled order as cancelled", async () => {
      await submitTwice(where, TIMEOUT, [201, record("cancelled", null)]);
      expect(screen.queryByText(/주문 접수 완료/)).toBeNull();
      expect(screen.getByRole("alert")).toHaveTextContent("이미 취소된 주문");
    });

    it("asks for a fresh risk check after a rejection", async () => {
      const [first, second] = await submitTwice(where, REJECTED, REJECTED);
      expect(second).not.toBe(first);
    });

    it("keeps the key and shows no success while the broker outcome is unknown", async () => {
      const [first, second] = await submitTwice(where, UNCONFIRMED, UNCONFIRMED);
      expect(second).toBe(first);
      expect(screen.queryByText(/주문 접수 완료/)).toBeNull();
      expect(screen.getByRole("alert")).toHaveTextContent("증권사 접수 여부");
    });
  });

  it("keeps the key when the drawer is closed and reopened after a timeout", async () => {
    const user = userEvent.setup();
    const orders = backend("live_api", [TIMEOUT, TIMEOUT]);
    for (const count of [1, 2]) {
      await SCREENS[0]!.open(user);
      const submit = await screen.findByTestId("copy-buy-drawer-submit");
      await waitFor(() => expect(submit).toBeEnabled());
      await user.click(submit);
      await waitFor(() => expect(orders).toHaveLength(count));
      await user.click(screen.getAllByRole("button", { name: "닫기" })[0]!);
      await new Promise((resolve) => setTimeout(resolve, 5));
    }
    const [first, second] = orders.map((body) => (JSON.parse(body) as { run_id: string }).run_id);
    expect(second).toBe(first);
  });
});
