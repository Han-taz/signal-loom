import { act, cleanup, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { DiscoverScreen } from "@/components/discover/DiscoverScreen";
import type { SmartMoneyEvent } from "@/lib/smart-money-schemas";
import { json, NOW, type Handler } from "@/test/fake-server";
import { navigation } from "@/test/navigation";
import { renderApp } from "@/test/render-app";
import { screenServer } from "@/test/screens";

vi.mock("@/components/chart/EquityDrawdownChart", () => ({ EquityDrawdownChart: ({ label }: { label: string }) => <div role="img" aria-label={label} /> }));

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

type Props = Partial<Parameters<typeof DiscoverScreen>[0]>;
function open(handle: Handler, props: Props = {}, locale: "ko" | "en" = "ko") {
  const user = userEvent.setup();
  const server = screenServer(handle);
  renderApp(<DiscoverScreen initialTab="signals" initialSource="13f" {...props} />, { client: server.client, locale, path: "/discover" });
  return { user, server };
}
/** The dock below lists positions, so rows are looked up in the screen itself. */
const main = () => within(screen.getByRole("main"));
/** No screen may send an order. The ticket is the only place that can. */
const ordersSent = (server: ReturnType<typeof screenServer>) => server.sent("/orders/intents").length;

const HASH = "1".repeat(64);
const signal = (patch: object = {}) => ({
  evidence_hash: HASH, symbol: { exchange: "KRX", ticker: "005930" }, name_ko: "삼성전자", name_en: "Samsung Electronics", market: "kr", signal_kind: "dip_pullback", direction: "bullish",
  score: "71.50", latest_close: "72000", change_1d_pct: "-0.0210", headline_ko: "20일 고점 대비 -8.50%", explanation_ko: "조정 구간", recommended_technique: "dip_buy", latest_bar_date: "2026-12-17", ...patch,
});
const scan = { scan_id: "x", scope: "tier1", status: "completed", started_at_utc: NOW, completed_at_utc: NOW, symbols_targeted: 35, symbols_scored: 34, symbols_skipped: 1, signals_found: 2, cache_hits: 0, broker_fetches: 0 };
const BRIEFING = {
  generated_at_utc: NOW, scan, total_signals: 2,
  bellwethers: [{ symbol: { exchange: "NASDAQ", ticker: "NVDA" }, name_ko: "엔비디아", name_en: "NVIDIA", latest_close: "142.50", change_1d_pct: "0.0520", bar_timestamp_utc: NOW }],
  signals: [signal(), signal({ evidence_hash: "2".repeat(64), symbol: { exchange: "NASDAQ", ticker: "AAPL" }, name_ko: "애플", name_en: "Apple", market: "us", signal_kind: "turtle_breakout", score: "79.00", latest_close: "142.50", recommended_technique: "turtle_breakout", is_stale: true })],
};
const EVIDENCE = {
  evidence_hash: HASH, source_kind: "radar_scan", latest_close: "72000", latest_bar_date: "2026-12-17",
  conditions: [{ node_id: "c", left_label: "20일 고점 대비 낙폭", operator: "lte", right_label: "-7.00%", left_value: "-0.08500000", right_value: "-0.07", passed: true, emitted_direction: "bullish" }],
  indicators: [{ node_id: "i", indicator: "drawdown_pct", period: 20, value: "-0.08500000", previous_value: "-0.04" }],
};
const radar: Handler = (path) => path.startsWith("/radar/briefing") ? BRIEFING : path === `/radar/evidence/${HASH}` ? EVIDENCE : undefined;

describe("조건 검색", () => {
  it("lists signals strongest first with their price date, scan time and the automatic schedule", async () => {
    open(radar);
    const rows = await waitFor(() => { const all = within(screen.getByRole("table", { name: "찾은 종목" })).getAllByRole("row"); expect(all).toHaveLength(3); return all; });
    expect(rows[1]).toHaveTextContent("AAPL");
    expect(rows[1]).toHaveTextContent("오래됨");
    expect(rows[2]).toHaveTextContent("-2.10%");
    expect(screen.getByTestId("scan-status")).toHaveTextContent("35개 중 34개 확인, 1개는 시세가 없어 건너뜀");
    expect(screen.getByTestId("scan-status")).toHaveTextContent("서울 08:00, 뉴욕 08:00");
    expect(screen.getByTestId("scan-status")).toHaveTextContent("엔비디아 +5.20%");
  });

  it("filters by market and condition, and tells an empty filter from an empty scan", async () => {
    const { user } = open(radar);
    const table = () => screen.getByRole("table", { name: "찾은 종목" });
    await screen.findByRole("table", { name: "찾은 종목" });
    await user.selectOptions(screen.getByLabelText("시장"), "kr");
    expect(within(table()).queryByRole("row", { name: /AAPL/ })).toBeNull();
    await user.selectOptions(screen.getByRole("combobox", { name: "조건" }), "turtle_breakout");
    expect(screen.getByText("이 필터에 맞는 종목이 없습니다")).toBeVisible();
    await user.click(screen.getByRole("button", { name: "필터 풀기" }));
    expect(within(table()).getAllByRole("row")).toHaveLength(3);
  });

  it.each([["아직 검색한 적이 없습니다", null], ["조건에 맞는 종목이 없습니다", scan]])("says %s", async (text, last) => {
    open((path) => path.startsWith("/radar/briefing") ? { generated_at_utc: NOW, scan: last } : undefined);
    expect(await screen.findByText(text)).toBeVisible();
  });

  it("opens the measured values and sends the symbol to chart, ticket or a new strategy", async () => {
    const { user, server } = open(radar);
    const row = await main().findByRole("row", { name: /005930/ });
    expect(within(row).getByRole("link", { name: "005930 새 전략" })).toHaveAttribute("href", "/strategies/new?exchange=KRX&ticker=005930&technique=dip_buy");
    await user.click(within(row).getByText("고점 대비 하락"));
    const detail = await screen.findByTestId("signal-detail");
    expect(await within(detail).findByRole("row", { name: /낙폭/ })).toHaveTextContent("-8.5%≤ -7.00%충족");
    expect(within(detail).getByRole("row", { name: /기간 고점 대비/ })).toHaveTextContent("20일-8.5%-4%");
    await user.click(within(detail).getByRole("button", { name: "005930 주문서" }));
    expect(screen.getByTestId("ticket-symbol")).toHaveTextContent("005930");
    expect(screen.getByRole("textbox", { name: "수량 (주)" })).toHaveValue("1");
    await user.click(within(detail).getByRole("button", { name: "005930 차트" }));
    expect(navigation.push).toHaveBeenCalledWith("/chart?symbol=KRX%3A005930");
    expect(ordersSent(server)).toBe(0);
  });

  it("shows only the server's own Korean text in English", async () => {
    open(radar, {}, "en");
    await screen.findByRole("table", { name: "Found symbols" });
    const copy = document.querySelector("main")!.cloneNode(true) as HTMLElement;
    copy.querySelectorAll('[lang="ko"]').forEach((node) => node.remove());
    expect(copy.textContent!.match(/[가-힣]+/g) ?? []).toEqual([]);
  });

  describe("a scan", () => {
    function scanning(finishAfter: number) {
      vi.useFakeTimers({ shouldAdvanceTime: true });
      let started = false;
      let reads = 0;
      const server = screenServer((path) => {
        if (path === "/radar/scan") { started = true; return { accepted: true, coalesced: false, scope: "kr" }; }
        if (!path.startsWith("/radar/briefing")) return undefined;
        if (started) reads += 1;
        return { ...BRIEFING, generated_at_utc: new Date().toISOString(), is_scanning: started && reads < finishAfter };
      });
      renderApp(<DiscoverScreen initialTab="signals" initialSource="13f" />, { client: server.client, path: "/discover" });
      return { server, reads: () => reads, user: userEvent.setup({ advanceTimers: vi.advanceTimersByTime }) };
    }

    it("is followed to its end, for the chosen range", async () => {
      const { user, server, reads } = scanning(3);
      await user.selectOptions(await screen.findByLabelText("검색 범위"), "kr");
      await user.click(screen.getByTestId("radar-scan"));
      expect(server.sent("/radar/scan")[0]?.body).toEqual({ scope: "kr", refresh: false });
      expect(screen.getByTestId("radar-scan")).toBeDisabled();
      await act(() => vi.advanceTimersByTimeAsync(7_000));
      expect(reads()).toBe(3);
      expect(screen.getByTestId("radar-scan")).toBeEnabled();
      await act(() => vi.advanceTimersByTimeAsync(10_000));
      expect(reads()).toBe(3);
    });

    it("shows how far it is and how long it takes, never that nothing was scanned, and is found again on return", async () => {
      const first = { ...BRIEFING, scan: null, signals: [], total_signals: 0, is_scanning: true, progress: { scope: "tier1", done: 12, total: 30, eta_seconds: 95 } };
      for (const _visit of ["first", "return"]) {
        open((path) => path.startsWith("/radar/briefing") ? { ...first, generated_at_utc: new Date().toISOString() } : undefined, { initialTab: "signals", initialSource: "13f" });
        expect(await screen.findByText("일봉을 읽는 중 12 / 30종목")).toBeVisible();
        expect(screen.getByText("약 2분 남음")).toBeVisible();
        expect(screen.getByRole("progressbar", { name: "검색 진행률" })).toHaveAttribute("value", "12");
        expect(screen.queryByText("아직 검색한 적이 없습니다")).toBeNull();
        cleanup();
      }
    });

    it("whose server falls silent is given up after a minute and can be started again", async () => {
      vi.useFakeTimers({ shouldAdvanceTime: true });
      let silent = false;
      const server = screenServer((path) => path === "/radar/scan" ? (silent = true, { accepted: true, coalesced: false, scope: "tier1", message: "" })
        : path.startsWith("/radar/briefing") ? silent ? json({ code: "x", message: "x" }, 503) : BRIEFING : undefined);
      renderApp(<DiscoverScreen initialTab="signals" initialSource="13f" />, { client: server.client, path: "/discover" });
      const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
      await user.click(await screen.findByTestId("radar-scan"));
      await act(() => vi.advanceTimersByTimeAsync(61_000));
      expect(screen.getByRole("alert")).toHaveTextContent("1분 동안 서버의 답이 없어");
      expect(screen.getByTestId("radar-scan")).toBeEnabled();
    });

    it("stops being followed when the screen closes", async () => {
      const { user, reads } = scanning(Infinity);
      await user.click(await screen.findByTestId("radar-scan"));
      await act(() => vi.advanceTimersByTimeAsync(3_000));
      cleanup();
      const before = reads();
      await vi.advanceTimersByTimeAsync(20_000);
      expect(reads()).toBe(before);
    });
  });
});

const BUFFETT = { id: "buffett", name_ko: "워런 버핏", name_en: "Warren Buffett", fund_ko: "버크셔", fund_en: "Berkshire", style_ko: "가치", style_en: "Value", cik: "1" };
const holding = (ticker: string, weight: string, patch: object = {}) => ({
  symbol: { exchange: "NASDAQ", ticker }, cusip: ticker, issuer_name: ticker, name_ko: ticker, shares: 100, prev_shares: 100, share_delta: 0, value_usd: "75900000000", weight_pct: weight, action: "HOLD", ...patch,
});
const FILING = {
  guru: BUFFETT, source: "sec_edgar_live", report_date: "2026-09-30", filing_date: "2026-11-16", filing_url: "https://www.sec.gov/x", total_value_usd: "304100000000",
  holdings_count: 7, new_count: 1, add_count: 0, trim_count: 1, exit_count: 1, fetched_at_utc: NOW,
  holdings: [holding("AAPL", "60"), holding("KO", "20", { action: "NEW" }), holding("SPY", "9", { option_type: "PUT" }), holding("BAC", "8", { action: "TRIM", change_pct: "-5.70" }), holding("AXP", "2"), holding("CVX", "1"), holding("OXY", "1"), holding("HPQ", "0", { action: "EXIT" })],
};
const people = (filing: object = FILING, more: Handler = () => undefined): Handler => (path, init) => more(path, init) ?? (path === "/gurus" ? [BUFFETT] : path.startsWith("/gurus/") ? filing : undefined);

describe("유명 투자자 보유 종목", () => {
  const props: Props = { initialTab: "people" };

  it("shows how old the filing is and filters what was bought or sold", async () => {
    const { user } = open(people(), props);
    expect(await screen.findByText(/2026-09-30 기준, 2026-11-16 공시/)).toHaveTextContent("45일까지 늦게");
    await user.selectOptions(screen.getByLabelText("변화"), "sold");
    const rows = within(screen.getByRole("table", { name: "공시된 보유 종목" })).getAllByRole("row").slice(1);
    expect(rows.map((row) => row.textContent)).toEqual([expect.stringMatching(/BAC.*줄임 -5.7%/), expect.stringMatching(/HPQ.*모두 팖/)]);
  });

  it("fills the ticket from a holding, and offers none for options and sold positions", async () => {
    const { user, server } = open(people(), props);
    const table = await screen.findByRole("table", { name: "공시된 보유 종목" });
    await user.click(within(table).getByRole("button", { name: "KO 주문서" }));
    expect(screen.getByTestId("ticket-symbol")).toHaveTextContent("KO 나스닥");
    expect(within(table).queryByRole("button", { name: "SPY 주문서" })).toBeNull();
    expect(within(table).queryByRole("button", { name: "HPQ 주문서" })).toBeNull();
    expect(ordersSent(server)).toBe(0);
  });

  it("never shows the server's example holdings", async () => {
    open(people({ ...FILING, source: "curated_snapshot" }), props);
    expect(await screen.findByText("SEC에서 공시를 읽지 못했습니다")).toBeVisible();
    expect(main().queryByText("AAPL")).toBeNull();
    expect(screen.queryByTestId("copy-portfolio")).toBeNull();
  });

  const saves = (server: ReturnType<typeof screenServer>) => server.calls.filter(({ path, method }) => path.startsWith("/workflows?") && method === "POST");

  it("saves the top five at 10% or less, asking first before every order", async () => {
    const { user, server } = open(people(FILING, (path, init) => path.endsWith("/dependencies") ? { workflow_id: "guru-buffett-top5", exists: false, revision: null } : path.startsWith("/workflows?") ? JSON.parse(String(init?.body)) : undefined), props);
    await user.click(await screen.findByTestId("copy-portfolio"));
    expect(await screen.findByRole("link", { name: "전략 열기" })).toHaveAttribute("href", "/strategies/guru-buffett-top5");
    expect(saves(server)).toMatchObject([{ path: "/workflows?expected_revision=0", body: { execution_policy: "APPROVAL_REQUIRED",
      nodes: [{ config: { target_weights: { "NASDAQ:AAPL": "0.1000", "NASDAQ:KO": "0.1000", "NASDAQ:BAC": "0.0791", "NASDAQ:AXP": "0.0197", "NASDAQ:CVX": "0.0098" } } }] } }]);
  });

  it("replaces an existing strategy only after a confirmation, and only the version it showed", async () => {
    const { user, server } = open(people(FILING, (path) => path.endsWith("/dependencies") ? { workflow_id: "guru-buffett-top5", exists: true, revision: 4 }
      : path.startsWith("/workflows?") ? json({ code: "workflow_revision_conflict", message: "changed elsewhere" }, 409) : undefined), props);
    await user.click(await screen.findByTestId("copy-portfolio"));
    const dialog = await screen.findByRole("alertdialog");
    expect(dialog).toHaveTextContent("직접 고친 규칙은 사라지고");
    expect(saves(server)).toHaveLength(0);
    await user.click(screen.getByTestId("confirm-dialog-confirm"));
    expect(await within(dialog).findByRole("alert")).toHaveTextContent("다른 곳에서 이 전략을 저장했습니다");
    expect(saves(server)[0]?.path).toBe("/workflows?expected_revision=4");
    await user.click(within(dialog).getByRole("button", { name: "취소" }));
    await waitFor(() => expect(screen.queryByRole("alertdialog")).toBeNull());
  });
});

const event = (patch: Partial<SmartMoneyEvent> = {}): SmartMoneyEvent => ({
  event_id: "e1", source: "sec_form4", data_origin: "live_api", symbol: { exchange: "NASDAQ", ticker: "NVDA" }, name_ko: "엔비디아", name_en: "NVIDIA", actor_name: "Mark Stevens", actor_role: "Director",
  action_code: "P", currency: "USD", shares: "5000.0000", price: "132.40", amount: "662000.00", ownership_delta_pct: null, post_transaction_shares: null, trade_date: "2026-12-08", filed_at_utc: "2026-12-10T21:18:00Z",
  disclosure_lag_days: 2, cluster_count: 2, accession_no: "a", filing_url: "https://www.sec.gov/y", note: "", ...patch,
});
const feed = (patch: object) => ({ source: "sec_form4", configured: true, data_origin: "live_api", items: [], total: 0, fetched_at_utc: NOW, notice: "", ...patch });
const REPLAY = {
  run_id: "r", currency: "USD", benchmark_symbol: { exchange: "AMEX", ticker: "SPY" }, horizon_days: 90, total_events: 1, executed_events: 1, skipped_events: 0, pre_filing_drift_pct: "6.20", strategy_return_pct: "-3.10",
  benchmark_return_pct: "1.20", alpha_pct: "-4.30", max_drawdown_pct: "8.00", lag_erased_alpha: true, equity_curve: [], fills: [], computed_at_utc: NOW,
  audits: [{ event_id: "e1", source: "sec_form4", symbol: { exchange: "NASDAQ", ticker: "NVDA" }, name_ko: "엔비디아", actor_name: "x", trade_date: "2026-12-08", filed_at_utc: NOW, disclosure_lag_days: 2, status: "filled", entry_date: "2026-12-11", entry_price: "140.60" }],
};

describe("내부자 공시", () => {
  it("shows who bought with whom, and filters by size and code on the server", async () => {
    const { user, server } = open((path) => path.startsWith("/smart-money/form4") ? feed({ items: [event()] }) : undefined, { initialTab: "people", initialSource: "us" });
    const row = await screen.findByRole("row", { name: /NVDA/ });
    expect(row).toHaveTextContent("Mark Stevens Director");
    expect(row).toHaveTextContent("2명");
    expect(row).toHaveTextContent("$662,000.00 5,000주");
    expect(row).toHaveTextContent("2026-12-08 → 12-10");
    await user.selectOptions(screen.getByLabelText("최소 금액"), "500000");
    await user.type(screen.getByLabelText("종목 코드로 찾기"), "nvda{Enter}");
    await waitFor(() => expect(server.calls.at(-1)?.path ?? "").toMatch(/min_amount_usd=500000.*ticker=NVDA/));
  });

  it("asks OpenDART without examples, says when the key is missing, and filters the kind", async () => {
    let configured = false;
    const { user, server } = open((path) => path.startsWith("/smart-money/opendart") ? feed({ source: "opendart", configured, data_origin: configured ? "live_api" : "unconfigured" }) : undefined, { initialTab: "people", initialSource: "kr" });
    expect(await screen.findByText(/OpenDART 키가 없어/)).toBeVisible();
    configured = true;
    await user.selectOptions(screen.getByLabelText("공시 종류"), "major");
    expect(await screen.findByText("조건에 맞는 매수 공시가 없습니다")).toBeVisible();
    const asked = server.calls.filter(({ path }) => path.startsWith("/smart-money/opendart"));
    expect(asked.every(({ path }) => path.includes("include_samples=false"))).toBe(true);
    expect(asked.at(-1)?.path).toContain("kind=major");
  });

  it("never shows example filings as trades", async () => {
    open((path) => path.startsWith("/smart-money/form4") ? feed({ data_origin: "curated_snapshot", items: [event({ data_origin: "curated_snapshot" })] }) : undefined, { initialTab: "people", initialSource: "us" });
    expect(await screen.findByText("공시를 읽지 못했습니다")).toBeVisible();
    expect(screen.queryByText("Mark Stevens")).toBeNull();
  });

  it("replays following a filing, warns when the gain was gone, and changes the holding period", async () => {
    const { user, server } = open((path) => path.startsWith("/smart-money/form4") ? feed({ items: [event()] }) : path === "/smart-money/time-machine" ? REPLAY : undefined, { initialTab: "people", initialSource: "us" });
    await user.click(await screen.findByText(/Mark Stevens/));
    const panel = await screen.findByTestId("filing-replay");
    expect(await within(panel).findByTestId("replay-return")).toHaveTextContent("-3.1%");
    expect(panel).toHaveTextContent("그사이 가격 +6.2%");
    expect(panel).toHaveTextContent("2026-12-11 시가 $140.60");
    expect(within(panel).getByRole("alert")).toHaveTextContent("이미 오른 뒤라");
    await user.selectOptions(within(panel).getByLabelText("보유 기간"), "365");
    await waitFor(() => expect(server.sent("/smart-money/time-machine").map(({ body }) => (body as { horizon_days: number }).horizon_days)).toEqual([90, 365]));
    await user.click(within(panel).getByRole("button", { name: "NVDA 주문서" }));
    expect(screen.getByTestId("ticket-symbol")).toHaveTextContent("NVDA 나스닥");
    expect(ordersSent(server)).toBe(0);
  });

  it("does not show a return for a trade that could not be made", async () => {
    const { user } = open((path) => path.startsWith("/smart-money/form4") ? feed({ items: [event()] })
      : path === "/smart-money/time-machine" ? { ...REPLAY, strategy_return_pct: "0", audits: [{ ...REPLAY.audits[0], status: "skipped_no_bars", entry_date: null, entry_price: null }] } : undefined, { initialTab: "people", initialSource: "us" });
    await user.click(await screen.findByText(/Mark Stevens/));
    expect(await screen.findByText(/일봉이 아직 없어/)).toBeVisible();
    expect(screen.queryByTestId("replay-return")).toBeNull();
  });
});

describe("순위 매기기", () => {
  const ranked = (excluded: string | null = null) => ({ period_start: "2026-12-01", ranked_on: "2026-11-30", warnings: ["survivorship"], symbols: [
    { symbol: { exchange: "KRX", ticker: "005930" }, rank: 1, score: "1", values: ["0.092"], percentiles: ["1"], target_weight: "0.98", excluded: null },
    { symbol: { exchange: "KRX", ticker: "069500" }, rank: excluded ? null : 2, score: excluded ? null : "0E-8", values: excluded ? [] : ["-0.12"], percentiles: [], target_weight: null, excluded },
  ] });
  const catalog = (tickers: string[]): Handler => (path) => path.startsWith("/market/symbols/search?q=&") ? { query: "", items: tickers.map((ticker) => ({ symbol: { exchange: "KRX", ticker }, name_ko: ticker, name_en: ticker })) } : undefined;
  const start = (more: Handler) => open((path, init) => catalog(["005930", "069500", "000660"])(path, init) ?? more(path, init), { initialTab: "rank" });

  it("needs three symbols and one measure, and sends weights that sum to one", async () => {
    const { user, server } = start((path) => path === "/quant/rank/preview" ? ranked() : undefined);
    expect(screen.getByTestId("run-rank")).toBeDisabled();
    await user.click(screen.getByRole("button", { name: "많이 찾는 종목 30개" }));
    await user.click(screen.getByRole("checkbox", { name: /오른 폭/ }));
    expect(await screen.findByText("기준을 하나 이상 고르세요")).toBeVisible();
    for (const name of [/오른 폭/, /덜 흔들림/, /고점에 가까움/]) await user.click(screen.getByRole("checkbox", { name }));
    await user.selectOptions(screen.getByLabelText("고를 종목 수"), "1");
    await user.click(screen.getByTestId("run-rank"));
    const row = await main().findByRole("row", { name: /005930/ });
    expect(row).toHaveTextContent("98%");
    expect(server.sent("/quant/rank/preview")[0]?.body).toMatchObject({ config: { top_n: 1, keep_rank: 2, order_kind: "market", factors: [{ kind: "momentum", weight: "0.34", skip_recent: 21 }, { weight: "0.33" }, { weight: "0.33" }] } });
  });

  it("loads missing prices, then ranks again", async () => {
    let loaded = false;
    const job = (state: string) => ({ job_id: "j", state, paused: false, done_requests: 1, total_requests: 1, eta_seconds: null, symbols: [] });
    const { user, server } = start((path) => {
      if (path === "/quant/rank/preview") return ranked(loaded ? null : "no_bars");
      if (path === "/market/history/backfill") { loaded = true; return job("succeeded"); }
      return undefined;
    });
    await user.click(screen.getByRole("button", { name: "많이 찾는 종목 30개" }));
    await user.selectOptions(screen.getByLabelText("고를 종목 수"), "1");
    await user.click(screen.getByTestId("run-rank"));
    expect(await screen.findByText(/1개 종목은 저장된 일봉이 없거나/)).toBeVisible();
    await user.click(screen.getByRole("button", { name: "1종목 일봉 불러오기" }));
    await waitFor(() => expect(server.sent("/quant/rank/preview")).toHaveLength(2));
    expect(await screen.findByText("-12.0%")).toBeVisible();
    expect(server.sent("/market/history/backfill")[0]?.body).toMatchObject({ symbols: [{ ticker: "069500" }] });
  });

  it("does not present a ranking of the few symbols with prices as one, and finds its download again", async () => {
    const symbols = Array.from({ length: 10 }, (_, index) => ({ symbol: { exchange: "KRX", ticker: String(100_000 + index) }, rank: index < 3 ? index + 1 : null, score: index < 3 ? "1" : null, values: index < 3 ? ["0.1"] : [], target_weight: index < 1 ? "1" : null, excluded: index < 3 ? null : "no_bars" }));
    const running = { job_id: "job-9", state: "running", paused: false, done_requests: 3, total_requests: 28, eta_seconds: 62, symbols: [] };
    const answer: Handler = (path) => path === "/quant/rank/preview" ? { period_start: "2026-12-01", ranked_on: "2026-11-30", symbols }
      : path.startsWith("/market/history/backfill") ? running : undefined;
    const { user } = start(answer);
    await user.click(screen.getByRole("button", { name: "많이 찾는 종목 30개" }));
    await user.selectOptions(screen.getByLabelText("고를 종목 수"), "1");
    await user.click(screen.getByTestId("run-rank"));
    expect(await screen.findByTestId("rank-unusable")).toHaveTextContent("10종목 중 3종목만 시세가 있어 순위로 쓸 수 없습니다");
    expect(screen.queryByRole("table", { name: "순위" })).toBeNull();
    expect(screen.queryByRole("button", { name: "이 순위로 전략 만들기" })).toBeNull();
    await user.click(screen.getByRole("button", { name: "7종목 일봉 불러오기" }));
    expect(await screen.findByText(/일봉을 불러오는 중 3 \/ 28, 약 2분 남음/)).toBeVisible();
    cleanup();

    // The list and the download are both still there on the next visit.
    const again = start(answer);
    await again.user.selectOptions(screen.getByLabelText("고를 종목 수"), "1");
    await again.user.click(screen.getByTestId("run-rank"));
    expect(await screen.findByText(/일봉을 불러오는 중 3 \/ 28/)).toBeVisible();
    expect(again.server.sent("/market/history/backfill")).toHaveLength(0);
  });

  it("saves a new strategy that asks before ordering", async () => {
    const { user, server } = start((path, init) => path === "/quant/rank/preview" ? ranked() : path.startsWith("/workflows?") ? JSON.parse(String(init?.body)) : undefined);
    await user.click(screen.getByRole("button", { name: "많이 찾는 종목 30개" }));
    await user.selectOptions(screen.getByLabelText("고를 종목 수"), "1");
    await user.click(screen.getByTestId("run-rank"));
    await user.click(await screen.findByRole("button", { name: "이 순위로 전략 만들기" }));
    expect(await screen.findByRole("link", { name: "전략 열기" })).toBeVisible();
    const saved = server.calls.find(({ path, method }) => path === "/workflows?expected_revision=0" && method === "POST");
    expect(saved?.body).toMatchObject({ execution_policy: "APPROVAL_REQUIRED", nodes: [{ type: "universe_rank" }] });
  });

  it("says when the server cannot rank", async () => {
    const { user } = start(() => undefined);
    await user.click(screen.getByRole("button", { name: "많이 찾는 종목 30개" }));
    await user.selectOptions(screen.getByLabelText("고를 종목 수"), "1");
    await user.click(screen.getByTestId("run-rank"));
    expect(await screen.findByText("이 서버는 순위 계산을 지원하지 않습니다")).toBeVisible();
  });
});
