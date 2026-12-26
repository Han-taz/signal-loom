import { act, cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ChartScreen } from "@/components/chart/ChartScreen";
import type { Drawing, DrawingStore } from "@/components/chart/drawing-store";
import type { PriceChartEvents, PriceChartState } from "@/components/chart/price-chart-engine";
import { ACCOUNT, fakeClient, json, NOW, orderFor, type Handler } from "@/test/fake-server";
import { renderApp } from "@/test/render-app";

/** jsdom has no canvas. The stub keeps the props, so tests can act as the pointer. */
let chart: PriceChartState & PriceChartEvents;
vi.mock("@/components/chart/PriceChart", () => ({
  PriceChart: (props: PriceChartState & PriceChartEvents) => { chart = props; return <div data-testid="price-chart" />; },
}));

const SYMBOL = { exchange: "KRX", ticker: "005930" } as const;

beforeEach(() => vi.useFakeTimers({ now: new Date("2026-12-24T07:00:00Z"), shouldAdvanceTime: true }));
afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

function bars(count: number, extra: Record<string, unknown> = {}) {
  const items = Array.from({ length: count }, (_, index) => {
    const day = new Date(Date.UTC(2026, 11, 23 - (count - 1 - index), 6, 30));
    const close = String(70_000 + index * 100);
    return { symbol: SYMBOL, timestamp_utc: day.toISOString(), open: close, high: close, low: close, close, volume: 1000 + index };
  });
  return { symbol: SYMBOL, bars: items, source: "cache", as_of_utc: NOW, basis: "split_adjusted", listed_since: null, ...extra };
}

function open(handle: Handler, store?: DrawingStore) {
  const server = fakeClient(handle);
  renderApp(<ChartScreen requested={SYMBOL} drawingStore={store} />, { client: server.client, path: "/chart" });
  return { server, user: userEvent.setup({ advanceTimers: vi.advanceTimersByTime }) };
}
const isBars = (path: string) => path.startsWith("/market/bars/");
const range = (name: string | RegExp) => screen.getByRole("radio", { name });

describe("price history", () => {
  it("asks for a date range and shows the last bar with exact prices", async () => {
    const { server } = open((path) => isBars(path) ? bars(200) : undefined);
    expect(await screen.findByTestId("price-chart")).toBeInTheDocument();
    expect(server.calls.find(({ path }) => isBars(path))?.path).toMatch(/\/market\/bars\/KRX\/005930\?start=2025-0\d-\d\d$/);
    const readout = screen.getByTestId("chart-readout");
    expect(readout).toHaveTextContent("2026-12-23");
    expect(readout).toHaveTextContent("89,900");
    act(() => chart.onHover(100));
    expect(readout).toHaveTextContent("80,000");
  });

  it("falls back to 365 bars on a server without ranges, and disables longer ranges with the reason", async () => {
    const { server, user } = open((path) => {
      if (!isBars(path)) return undefined;
      const { basis: _basis, listed_since: _listed, ...old } = bars(path.includes("limit=365") ? 365 : 120);
      return old;
    });
    await screen.findByTestId("price-chart");
    await waitFor(() => expect(chart.bars).toHaveLength(365));
    expect(server.calls.filter(({ path }) => isBars(path)).at(-1)?.path).toContain("limit=365");
    const tenYears = range(/^10년/);
    expect(tenYears).toHaveAttribute("aria-disabled", "true");
    expect(tenYears).toHaveAccessibleName(/서버가 2025-12-24부터만 가지고 있습니다/);
    await user.click(tenYears);
    expect(range("1년")).toBeChecked();
  });

  it("fetches a range the server has not stored as soon as it is chosen, and says what is shown meanwhile", async () => {
    let stored = false;
    let polls = 0;
    const job = (state: string, done: number) => ({ job_id: "job-1", state, paused: false, done_requests: done, total_requests: 26, eta_seconds: 60, symbols: [{ symbol: SYMBOL, done: false }] });
    const { user } = open((path) => {
      if (isBars(path)) {
        const start = /start=(\d{4})/.exec(path)?.[1] ?? "";
        return Number(start) < 2024 && !stored ? json({ code: "history_not_loaded", message: "needs 26 requests", detail: ["KRX:005930"] }, 409) : bars(stored ? 900 : 300);
      }
      if (path === "/market/history/backfill") return job("queued", 0);
      if (path === "/market/history/backfill/job-1") {
        stored = ++polls >= 2;
        return job(stored ? "succeeded" : "running", polls * 13);
      }
      return undefined;
    });
    await screen.findByTestId("price-chart");
    await user.click(range("5년"));
    expect(await screen.findByText(/5년을 골랐지만 지금은 .*부터만 보입니다/)).toBeVisible();
    expect(range(/^5년/)).toHaveAttribute("data-partial", "true");
    expect(screen.getByTestId("price-chart")).toBeInTheDocument();
    expect(await screen.findByText(/일봉 받는 중 0\/26/)).toBeVisible();
    await act(() => vi.advanceTimersByTimeAsync(2_000));
    expect(await screen.findByText(/일봉 받는 중 13\/26/)).toBeVisible();
    await act(() => vi.advanceTimersByTimeAsync(2_100));
    await waitFor(() => expect(chart.bars).toHaveLength(900));
    expect(screen.queryByText(/일봉 받는 중/)).toBeNull();
    expect(range("5년")).not.toHaveAttribute("data-partial");
  });

  it("keeps the range over a reload, and then asks before fetching", async () => {
    const handle: Handler = (path) => isBars(path) ? (/start=2025/.test(path) ? bars(300) : json({ code: "history_not_loaded", message: "x", detail: [] }, 409)) : undefined;
    window.localStorage.setItem("signalloom.chart.range", JSON.stringify("10y"));
    const { server } = open(handle);
    expect(await screen.findByRole("button", { name: "받아오기" })).toBeVisible();
    expect(range(/^10년/)).toBeChecked();
    expect(server.sent("/market/history/backfill")).toHaveLength(0);
    // The chart is not empty until then: it shows what the broker gives at once.
    await waitFor(() => expect(chart.bars).toHaveLength(300));
    expect(range(/^10년/)).toHaveAttribute("data-partial", "true");
  });

  it("keeps the shown range when a longer one fails", async () => {
    const { user } = open((path) => isBars(path) ? (/start=2025/.test(path) ? bars(300) : json({ code: "broker_unavailable", message: "KIS timeout" }, 503)) : undefined);
    await screen.findByTestId("price-chart");
    await user.click(range("3년"));
    expect(await screen.findByText(/새 기간을 읽지 못했습니다: 증권사가 답하지 않습니다/)).toBeVisible();
    expect(chart.bars).toHaveLength(300);
  });

  it("tells a failed read from a symbol without prices", async () => {
    open((path) => isBars(path) ? json({ code: "x", message: "KIS timeout" }, 503) : undefined);
    expect(await screen.findByText("일봉을 읽지 못했습니다")).toBeVisible();
    cleanup();
    open((path) => isBars(path) ? bars(0) : undefined);
    expect(await screen.findByText("이 종목의 일봉이 없습니다")).toBeVisible();
  });

  it("says a missing quote is a missing quote and shows the last close with its day", async () => {
    open((path) => isBars(path) ? bars(30) : path === "/account/summary" ? { ...ACCOUNT, positions: [] } : path.startsWith("/quotes/") ? json({ code: "x", message: "down" }, 503) : undefined);
    expect(await screen.findByText("시세 없음, 2026-12-23 종가")).toBeVisible();
    expect(screen.getByTestId("chart-price")).toHaveTextContent("72,900");
  });
});

describe("one current price per stock", () => {
  it.each([["the quote is newer", "2026-12-24T07:00:00Z", "73,000", "730,000원"], ["the account is newer", "2026-12-18T00:59:00Z", "72,000", "720,000원"]])("shows the same price in the header and in the holdings when %s", async (_name, asOf, price, value) => {
    open((path) => isBars(path) ? bars(30) : path.startsWith("/quotes/")
      ? { symbol: SYMBOL, currency: "KRW", last_price: "73000", volume: 1, as_of_utc: asOf } : undefined);
    await waitFor(() => expect(screen.getByTestId("chart-price")).toHaveTextContent(price));
    const holding = within(screen.getByRole("table", { name: "보유 종목" })).getByRole("row", { name: /005930/ });
    expect(holding).toHaveTextContent(price);
    // Value and profit follow the same price.
    expect(holding).toHaveTextContent(value);
  });
});

describe("market state", () => {
  it("names the holiday in the top bar and beside the price, and never calls the clock an open market", async () => {
    vi.setSystemTime(new Date("2026-12-25T02:00:00Z"));
    const session = { session_opens_at_utc: "2026-12-28T00:00:00Z", session_closes_at_utc: "2026-12-28T06:30:00Z" };
    open((path) => isBars(path) ? bars(30) : path === "/market/calendar" ? { calendar_status: "ok", valid_until: "2027-12-31",
      markets: [{ market: "kr", local_date: "2026-12-25", holiday_name: "성탄절", ...session }, { market: "us", local_date: "2026-12-24", holiday_name: null, session_opens_at_utc: "2026-12-28T14:30:00Z", session_closes_at_utc: "2026-12-28T21:00:00Z" }] } : undefined);
    await waitFor(() => expect(screen.getByTestId("market-states")).toHaveTextContent("국내 휴장미국 폐장"));
    expect(screen.getByText("휴장")).toHaveAttribute("title", expect.stringMatching(/^성탄절\. 12\. 28\./));
    cleanup();
    open((path) => isBars(path) ? bars(30) : path === "/market/calendar" ? json({ code: "down", message: "down" }, 503) : undefined);
    await waitFor(() => expect(screen.getByTestId("market-states")).toHaveTextContent("국내 정규장 시간"));
  });
});

function memoryStore() {
  const saved = new Map<string, readonly Drawing[]>();
  const store: DrawingStore = {
    load: async ({ ticker }) => [...(saved.get(ticker) ?? [])],
    save: async ({ ticker }, drawings) => { saved.set(ticker, drawings); },
  };
  return { store, saved };
}

describe("acting on the chart", () => {
  const healthy: Handler = (path) => isBars(path) ? bars(300) : undefined;

  it("puts a price from the chart into the ticket and never sends an order", async () => {
    const { server, user } = open(healthy);
    await screen.findByTestId("price-chart");
    act(() => chart.onPriceMenu({ price: 71_234.6, x: 10, y: 10 }));
    await user.click(screen.getByRole("menuitem", { name: "주문서에 이 가격 넣기" }));
    expect(screen.getByRole("textbox", { name: "지정가" })).toHaveValue("71200");
    expect(server.sent("/orders/intents")).toHaveLength(0);
  });

  it("saves lines per symbol, loads them again, and deletes the selected one", async () => {
    const { store, saved } = memoryStore();
    const { user } = open(healthy, store);
    await screen.findByTestId("price-chart");
    act(() => chart.onPriceMenu({ price: 71_200, x: 0, y: 0 }));
    await user.click(screen.getByRole("menuitem", { name: "이 가격에 수평선 긋기" }));
    expect(saved.get("005930")).toMatchObject([{ kind: "horizontal", price: "71200" }]);
    cleanup();
    open(healthy, store);
    await screen.findByTestId("price-chart");
    await waitFor(() => expect(chart.drawings).toHaveLength(1));
    act(() => chart.onSelectDrawing(chart.drawings[0]!.id));
    expect(screen.getByRole("button", { name: "선 지우기" })).toBeVisible();
    fireEvent.keyDown(window, { key: "Delete" });
    await waitFor(() => expect(saved.get("005930")).toEqual([]));
  });

  it("lists the drawn lines, so that one can be deleted without finding it on the chart", async () => {
    const { store, saved } = memoryStore();
    const { user } = open(healthy, store);
    await screen.findByTestId("price-chart");
    expect(screen.queryByRole("button", { name: /그은 선/ })).toBeNull();
    act(() => chart.onPriceMenu({ price: 71_200, x: 0, y: 0 }));
    await user.click(screen.getByRole("menuitem", { name: "이 가격에 수평선 긋기" }));
    await user.click(screen.getByRole("button", { name: "그은 선 1" }));
    await user.click(screen.getByRole("button", { name: "수평선 71,200 지우기" }));
    await waitFor(() => expect(saved.get("005930")).toEqual([]));
  });

  it("keeps lines on the server, sends only the changed one, and says when a save failed", async () => {
    const lines = new Map<string, { line_id: string; symbol: typeof SYMBOL; shape: unknown }>();
    const kept = { line_id: "line-kept", symbol: SYMBOL, shape: { kind: "trend", start: { date: "2026-01-02", price: "60000" }, end: { date: "2026-12-01", price: "80000" } } };
    lines.set(kept.line_id, kept);
    let down = false;
    const { server, user } = open((path, init) => {
      if (path.startsWith("/chart-lines?")) return [...lines.values()];
      const id = /^\/chart-lines\/(.+)$/.exec(path)?.[1];
      if (!id) return healthy(path, init);
      if (down) return json({ code: "down", message: "down" }, 503);
      if (init?.method === "DELETE") { lines.delete(id); return new Response(null, { status: 204 }); }
      const line = { line_id: id, ...(JSON.parse(String(init?.body)) as { symbol: typeof SYMBOL; shape: unknown }) };
      lines.set(id, line);
      return line;
    });
    await waitFor(() => expect(chart?.drawings).toEqual([{ kind: "trend", id: "line-kept", from: { date: "2026-01-02", price: "60000" }, to: { date: "2026-12-01", price: "80000" } }]));
    const add = async () => {
      act(() => chart.onPriceMenu({ price: 71_200, x: 0, y: 0 }));
      await user.click(screen.getByRole("menuitem", { name: "이 가격에 수평선 긋기" }));
    };
    await add();
    await waitFor(() => expect(lines.size).toBe(2));
    expect(server.calls.filter(({ method }) => method === "PUT")).toHaveLength(1);
    expect([...lines.values()].at(-1)).toMatchObject({ symbol: SYMBOL, shape: { kind: "horizontal", price: "71200" } });

    act(() => chart.onSelectDrawing("line-kept"));
    await user.click(screen.getByRole("button", { name: "선 지우기" }));
    await waitFor(() => expect([...lines.keys()]).not.toContain("line-kept"));

    down = true;
    await add();
    expect(await screen.findByRole("alert")).toHaveTextContent("선을 저장하지 못했습니다");
    expect(chart.drawings).toHaveLength(2);
    down = false;
    await user.click(screen.getByRole("button", { name: "다시 저장" }));
    await waitFor(() => expect(lines.size).toBe(2));
    expect(screen.queryByText("선을 저장하지 못했습니다")).toBeNull();
  });

  it("moves lines that this browser kept to the server once", async () => {
    window.localStorage.setItem("signalloom.chart.lines.KRX:005930", JSON.stringify([{ kind: "horizontal", id: "lx1abcde-0", price: "65000" }]));
    const { server } = open((path, init) => path.startsWith("/chart-lines?") ? [] : path === "/chart-lines/lx1abcde-0"
      ? { line_id: "lx1abcde-0", ...(JSON.parse(String(init?.body)) as object) } : healthy(path, init));
    await waitFor(() => expect(chart?.drawings).toEqual([{ kind: "horizontal", id: "lx1abcde-0", price: "65000" }]));
    expect(server.calls.filter(({ method }) => method === "PUT")).toHaveLength(1);
    expect(window.localStorage.getItem("signalloom.chart.lines.KRX:005930")).toBeNull();
  });

  it("marks the average cost and open orders of this symbol, and writes the cost out", async () => {
    const of = (run: string, patch: object) => ({ ...orderFor({ strategy_id: "s", run_id: run, symbol: SYMBOL, side: "buy", quantity: "5", spec: { kind: "limit", limit_price: "69000" }, reference_price: "69000", rationale: "" }), ...patch });
    open((path, init) => path.startsWith("/orders?") ? [of("open", { status: "partially_filled", filled_qty: "2" }), of("done", { status: "cancelled" }), of("other", { symbol: { exchange: "KRX", ticker: "000660" } })] : healthy(path, init));
    await screen.findByTestId("price-chart");
    await waitFor(() => expect(chart.ownPrices.map(({ label, price }) => [label, price])).toEqual([["내 평균", "80000"], ["매수 3", "69000"]]));
    expect(screen.getByTestId("chart-readout")).toHaveTextContent("내 평균80,000");
  });

  it("opens the fill behind a marker in the dock", async () => {
    const fill = { ...orderFor({ strategy_id: "s", run_id: "r", symbol: SYMBOL, side: "buy", quantity: "3", spec: { kind: "limit", limit_price: "72000" }, reference_price: "72000", rationale: "" }),
      status: "filled" as const, filled_qty: "3", avg_fill_price: "72000", updated_at_utc: "2026-12-22T03:00:00Z" };
    open((path) => path.startsWith("/orders?") ? [fill] : healthy(path, undefined));
    await screen.findByTestId("price-chart");
    await waitFor(() => expect(chart.markers).toHaveLength(1));
    act(() => chart.onMarker(chart.markers[0]!.id));
    expect(screen.getByRole("tab", { name: /^체결/ })).toHaveAttribute("aria-selected", "true");
    expect(within(await screen.findByRole("table", { name: "체결" })).getByRole("row", { name: /005930/ })).toHaveAttribute("aria-selected", "true");
  });

  it("uses a percent axis while comparing, so the log switch waits", async () => {
    const { user } = open((path) => isBars(path) ? bars(300) : undefined);
    await screen.findByTestId("price-chart");
    await user.click(screen.getByRole("button", { name: "비교" }));
    await user.type(screen.getByRole("combobox", { name: "비교할 종목" }), "069500");
    await user.click(await screen.findByTestId("symbol-option-069500"));
    await waitFor(() => expect(chart.comparison?.label).toBe("069500"));
    expect(screen.getByRole("button", { name: "로그" })).toBeDisabled();
    await user.click(screen.getByRole("button", { name: "비교 끝내기" }));
    expect(chart.comparison).toBeNull();
  });
});
