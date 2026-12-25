import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import { formatSignedPct, RadarBriefingStrip } from "@/components/radar/RadarBriefingStrip";
import { RadarDrawer } from "@/components/radar/RadarDrawer";
import { I18nProvider } from "@/design-system/i18n";
import { ThemeProvider } from "@/design-system/theme-provider";
import {
  RadarBriefingResponseSchema,
  type EvidenceSnapshot,
  type RadarBriefingResponse,
} from "@/lib/radar-schemas";
import type { OrderIntentRequest, OrderRecord } from "@/lib/schemas";

beforeAll(() => {
  if (typeof HTMLDialogElement !== "undefined") {
    if (!HTMLDialogElement.prototype.showModal) {
      HTMLDialogElement.prototype.showModal = function showModal() {
        this.setAttribute("open", "");
      };
    }
    if (!HTMLDialogElement.prototype.close) {
      HTMLDialogElement.prototype.close = function close() {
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

const SAMPLE_BRIEFING: RadarBriefingResponse = {
  generated_at_utc: "2026-12-18T00:00:00Z",
  is_scanning: false,
  scan: {
    scan_id: "radar-20261218T000000Z-abc12345",
    scope: "tier1",
    status: "completed",
    started_at_utc: "2026-12-18T00:00:00Z",
    completed_at_utc: "2026-12-18T00:00:05Z",
    symbols_targeted: 20,
    symbols_scored: 20,
    symbols_skipped: 0,
    signals_found: 4,
    cache_hits: 18,
    broker_fetches: 2,
    rate_limited: false,
    error_message: "",
  },
  bellwethers: [
    {
      symbol: { exchange: "NASDAQ", ticker: "NVDA" },
      name_ko: "엔비디아",
      name_en: "NVIDIA",
      latest_close: "142.50",
      change_1d_pct: "0.0520",
      bar_timestamp_utc: "2026-12-17T21:00:00Z",
      theme_ko: "AI · 반도체",
    },
  ],
  signals: [
    {
      evidence_hash: "1111111111111111111111111111111111111111111111111111111111111111",
      symbol: { exchange: "KRX", ticker: "000660" },
      name_ko: "SK하이닉스",
      name_en: "SK Hynix",
      sector_ko: "반도체 · HBM",
      market: "kr",
      signal_kind: "us_kr_spillover",
      direction: "bullish",
      score: "82.50",
      latest_close: "185000",
      change_1d_pct: "0.0120",
      headline_ko: "미국 엔비디아 +5.20% 급등 → SK하이닉스 연동 강세 주목",
      explanation_ko: "간밤 엔비디아 강세로 국내 AI 반도체 대표주에 매수세가 유입될 수 있어요.",
      recommended_technique: "momentum",
      spillover_source_symbol: { exchange: "NASDAQ", ticker: "NVDA" },
      is_stale: false,
      latest_bar_date: "2026-12-17",
    },
    {
      evidence_hash: "2222222222222222222222222222222222222222222222222222222222222222",
      symbol: { exchange: "KRX", ticker: "000660" },
      name_ko: "SK하이닉스",
      name_en: "SK Hynix",
      sector_ko: "반도체 · HBM",
      market: "kr",
      signal_kind: "rsi_oversold",
      direction: "bullish",
      score: "76.00",
      latest_close: "185000",
      change_1d_pct: "0.0120",
      headline_ko: "SK하이닉스, 14일 RSI 28.50로 과매도 구간 진입",
      explanation_ko: "단기 과매도 구간 진입으로 분할 매수 검토 구간입니다.",
      recommended_technique: "rsi_reversion",
      spillover_source_symbol: null,
      is_stale: false,
      latest_bar_date: "2026-12-17",
    },
    {
      evidence_hash: "3333333333333333333333333333333333333333333333333333333333333333",
      symbol: { exchange: "KRX", ticker: "005930" },
      name_ko: "삼성전자",
      name_en: "Samsung Electronics",
      sector_ko: "반도체 · IT",
      market: "kr",
      signal_kind: "dip_pullback",
      direction: "bullish",
      score: "71.50",
      latest_close: "72000",
      change_1d_pct: "-0.0210",
      headline_ko: "삼성전자, 20일 고점 대비 -8.50% 눌림목",
      explanation_ko: "20일 고점 대비 조정 구간에 도달했습니다.",
      recommended_technique: "dip_buy",
      spillover_source_symbol: null,
      is_stale: false,
      latest_bar_date: "2026-12-17",
    },
    {
      evidence_hash: "4444444444444444444444444444444444444444444444444444444444444444",
      symbol: { exchange: "NASDAQ", ticker: "NVDA" },
      name_ko: "엔비디아",
      name_en: "NVIDIA",
      sector_ko: "AI · 반도체",
      market: "us",
      signal_kind: "turtle_breakout",
      direction: "bullish",
      score: "79.00",
      latest_close: "142.50",
      change_1d_pct: "0.0520",
      headline_ko: "엔비디아, 20일 신고가 돌파 (터틀 시그널)",
      explanation_ko: "직전 20거래일 최고가를 종가로 돌파했습니다.",
      recommended_technique: "turtle_breakout",
      spillover_source_symbol: null,
      is_stale: false,
      latest_bar_date: "2026-12-17",
    },
  ],
  total_signals: 4,
};

const SAMPLE_EVIDENCE: EvidenceSnapshot = {
  schema_version: 1,
  evidence_hash: "1111111111111111111111111111111111111111111111111111111111111111",
  source_kind: "radar_scan",
  symbol: { exchange: "KRX", ticker: "000660" },
  latest_close: "185000",
  bar_timestamp_utc: "2026-12-17T06:30:00Z",
  latest_bar_date: "2026-12-17",
  is_stale: false,
  stale_reason: "",
  indicators: [
    {
      node_id: "radar_us_bellwether_1d",
      indicator: "us_bellwether_1d_pct",
      period: 1,
      value: "0.05200000",
      previous_value: null,
    },
  ],
  conditions: [
    {
      node_id: "radar_us_kr_spillover",
      left_label: "|NVDA 1일 등락률|",
      operator: "gte",
      right_label: "3.00%",
      left_value: "0.05200000",
      right_value: "0.03",
      passed: true,
      emitted_direction: "bullish",
    },
  ],
  ai_evaluation: null,
  sizing_target_qty: null,
  sizing_delta_qty: null,
  portfolio_state: null,
  risk_checks: [],
  market_context: {
    signal_kind: "us_kr_spillover",
    spillover_source: "NASDAQ:NVDA",
  },
};

function renderWithProviders(ui: React.ReactNode) {
  return render(
    <I18nProvider>
      <ThemeProvider>{ui}</ThemeProvider>
    </I18nProvider>,
  );
}

describe("Market Radar UI components", () => {
  it("renders Top-3 distinct cards, bellwether ribbon, and exact Studio handoff URLs", async () => {
    const user = userEvent.setup();
    const onOpenDrawer = vi.fn();

    renderWithProviders(
      <RadarBriefingStrip
        briefing={SAMPLE_BRIEFING}
        onOpenDrawer={onOpenDrawer}
      />,
    );

    expect(screen.getByText("오늘의 기회 레이더")).toBeVisible();
    expect(screen.getByTestId("radar-freshness-badge")).toHaveTextContent(
      "최신 스캔 완료",
    );
    expect(screen.getByTestId("radar-bellwether-ribbon")).toHaveTextContent(
      "엔비디아",
    );

    // Deduplicated to 3 distinct symbols (000660, 005930, NVDA)
    expect(screen.getByTestId("radar-top-card-000660")).toBeVisible();
    expect(screen.getByTestId("radar-top-card-005930")).toBeVisible();
    expect(screen.getByTestId("radar-top-card-NVDA")).toBeVisible();

    const hynixLink = screen.getByTestId("radar-studio-link-000660");
    expect(hynixLink).toHaveAttribute(
      "href",
      "/studio?exchange=KRX&ticker=000660&technique=momentum",
    );
    const nvdaLink = screen.getByTestId("radar-studio-link-NVDA");
    expect(nvdaLink).toHaveAttribute(
      "href",
      "/studio?exchange=NASDAQ&ticker=NVDA&technique=turtle_breakout",
    );

    await user.click(screen.getByTestId("radar-open-drawer-btn"));
    expect(onOpenDrawer).toHaveBeenCalledTimes(1);
  });

  it("renders quiet-market empty state and triggers scan action", async () => {
    const user = userEvent.setup();
    const onTriggerScan = vi.fn();
    const emptyBriefing: RadarBriefingResponse = {
      ...SAMPLE_BRIEFING,
      bellwethers: [],
      signals: [],
      total_signals: 0,
    };

    renderWithProviders(
      <RadarBriefingStrip
        briefing={emptyBriefing}
        onTriggerScan={onTriggerScan}
      />,
    );

    expect(screen.getByTestId("radar-quiet-market-empty")).toHaveTextContent(
      "오늘은 조용한 장이에요",
    );
    await user.click(screen.getByTestId("radar-trigger-scan-btn"));
    expect(onTriggerScan).toHaveBeenCalledTimes(1);
  });

  it("filters by market SegmentedControl & signal chips and loads EvidenceSnapshot in Drawer", async () => {
    const user = userEvent.setup();
    const fetchedUrls: string[] = [];

    renderWithProviders(
      <RadarDrawer
        isOpen={true}
        onOpenChange={vi.fn()}
        briefing={SAMPLE_BRIEFING}
        safetyBlocked={false}
        baseUrl="http://test"
        fetchImpl={async (input) => {
          const url = String(input);
          fetchedUrls.push(url);
          if (url.includes("/api/v1/radar/evidence/")) {
            return jsonResponse(SAMPLE_EVIDENCE);
          }
          return jsonResponse({}, 404);
        }}
      />,
    );

    expect(screen.getByTestId("radar-drawer-item-000660-us_kr_spillover")).toBeVisible();
    expect(screen.getByTestId("radar-drawer-item-NVDA-turtle_breakout")).toBeVisible();

    // Filter to US market via SegmentedControl
    await user.click(screen.getByRole("radio", { name: "미국" }));
    expect(
      screen.queryByTestId("radar-drawer-item-000660-us_kr_spillover"),
    ).not.toBeInTheDocument();
    expect(screen.getByTestId("radar-drawer-item-NVDA-turtle_breakout")).toBeVisible();

    // Verify Studio handoff link inside drawer
    expect(screen.getByTestId("radar-drawer-studio-NVDA")).toHaveAttribute(
      "href",
      "/studio?exchange=NASDAQ&ticker=NVDA&technique=turtle_breakout",
    );

    // Filter to spillover via SegmentedControl
    await user.click(screen.getByRole("radio", { name: "미국→한국 연동" }));
    expect(screen.getByTestId("radar-drawer-item-000660-us_kr_spillover")).toBeVisible();
    expect(
      screen.queryByTestId("radar-drawer-item-NVDA-turtle_breakout"),
    ).not.toBeInTheDocument();

    // Expand EvidenceSnapshot table
    await user.click(screen.getByTestId("radar-evidence-toggle-000660"));
    const detail = await screen.findByTestId("radar-evidence-detail-000660");
    expect(detail).toHaveTextContent("|NVDA 1일 등락률|");
    expect(detail).toHaveTextContent("us_bellwether_1d_pct");
    expect(fetchedUrls[0]).toContain(
      `/api/v1/radar/evidence/${SAMPLE_EVIDENCE.evidence_hash}`,
    );

    // Signal kind filter chip: switch back to all market, pick dip_pullback
    await user.click(screen.getByRole("radio", { name: "전체" }));
    await user.click(screen.getByTestId("radar-filter-chip-dip_pullback"));
    expect(screen.getByTestId("radar-drawer-item-005930-dip_pullback")).toBeVisible();
    expect(
      screen.queryByTestId("radar-drawer-item-000660-us_kr_spillover"),
    ).not.toBeInTheDocument();
  });

  it("resends the same practice order after a timeout and starts a new one after a known outcome", async () => {
    const user = userEvent.setup();
    const sent: OrderIntentRequest[] = [];
    const replies: [number, unknown][] = [
      [504, { code: "backend_timeout", message: "timed out", detail: null }],
      [422, { code: "risk_rejected", message: "no", detail: ["market_closed:KRX"] }],
      [422, { code: "risk_rejected", message: "no", detail: ["market_closed:KRX"] }],
    ];
    const fetchImpl: typeof fetch = async (_input, init) => {
      const [status, body] = replies[sent.length] ?? [500, {}];
      sent.push(JSON.parse(String(init?.body)) as OrderIntentRequest);
      return jsonResponse(body, status);
    };
    const drawer = (price: string) => (
      <I18nProvider><ThemeProvider>
        <RadarDrawer isOpen onOpenChange={vi.fn()} safetyBlocked={false} fetchImpl={fetchImpl}
          briefing={{ ...SAMPLE_BRIEFING, signals: SAMPLE_BRIEFING.signals.map((s) => ({ ...s, latest_close: price })) }} />
      </ThemeProvider></I18nProvider>
    );
    const { rerender } = render(drawer("72000"));
    await user.click(screen.getByTestId("radar-practice-toggle-005930"));
    for (const count of [1, 2, 3]) {
      // A rescan may move the reference price while the first outcome is still unknown.
      if (count === 2) rerender(drawer("73000"));
      await user.click(screen.getByTestId("radar-practice-order-submit"));
      await waitFor(() => expect(sent).toHaveLength(count));
      await new Promise((resolve) => setTimeout(resolve, 5));
    }
    expect(sent[1]).toEqual(sent[0]);
    expect(sent[2]?.run_id).not.toBe(sent[1]?.run_id);
  });

  it.each([["rejected", "KRX 정규장 시간이 아니에요"], ["cancelled", "이미 취소된 주문"], ["unknown_submit", "증권사 접수 여부"]])(
    "does not show a %s practice order as received", async (status, message) => {
      const user = userEvent.setup();
      renderWithProviders(
        <RadarDrawer isOpen onOpenChange={vi.fn()} safetyBlocked={false} briefing={SAMPLE_BRIEFING}
          fetchImpl={async () => jsonResponse({
            idempotency_key: "idem-radar-practice-0002", strategy_id: "s", run_id: "r",
            symbol: { exchange: "KRX", ticker: "005930" }, side: "buy", quantity: "1", order_kind: "market",
            limit_price: null, status, broker_order_id: null,
            rejection_reason: status === "rejected" ? "market_closed:KRX" : null, rationale: "",
            created_at_utc: "2026-12-18T00:05:00Z", updated_at_utc: "2026-12-18T00:05:00Z",
          }, 201)} />,
      );
      await user.click(screen.getByTestId("radar-practice-toggle-005930"));
      await user.click(screen.getByTestId("radar-practice-order-submit"));
      expect(await screen.findByRole("alert")).toHaveTextContent(message);
      expect(screen.queryByTestId("radar-practice-order-result")).toBeNull();
    },
  );

  it("enforces Kill Switch fail-closed guard on 1-share practice order and submits non-optimistically when safe", async () => {
    const user = userEvent.setup();
    const submittedIntents: OrderIntentRequest[] = [];
    const onSubmit = vi.fn(async (intent: OrderIntentRequest): Promise<OrderRecord> => {
      submittedIntents.push(intent);
      return {
        idempotency_key: "idem-radar-practice-0001",
        strategy_id: intent.strategy_id,
        run_id: intent.run_id,
        symbol: intent.symbol,
        side: intent.side,
        quantity: intent.quantity,
        order_kind: intent.spec.kind,
        limit_price: intent.spec.kind === "limit" ? intent.spec.limit_price : null,
        status: "submitted",
        broker_order_id: "KIS-RADAR-01",
        filled_qty: "0",
        avg_fill_price: null,
        rejection_reason: null,
        rationale: intent.rationale,
        created_at_utc: "2026-12-18T00:05:00Z",
        updated_at_utc: "2026-12-18T00:05:00Z",
      };
    });

    // Case 1: safetyBlocked = true -> button disabled, never calls onSubmit
    const { unmount } = renderWithProviders(
      <RadarDrawer
        isOpen={true}
        onOpenChange={vi.fn()}
        briefing={SAMPLE_BRIEFING}
        safetyBlocked={true}
        safetyReason="긴급 정지 활성화됨"
        onSubmitPracticeOrder={onSubmit}
      />,
    );

    expect(screen.getByTestId("radar-safety-blocked-banner")).toHaveTextContent(
      "긴급 정지 활성화됨",
    );
    await user.click(screen.getAllByTestId("radar-practice-toggle-000660")[0]!);
    const blockedSubmit = screen.getByTestId("radar-practice-order-submit");
    expect(blockedSubmit).toHaveAttribute("aria-disabled", "true");
    await user.click(blockedSubmit);
    expect(onSubmit).not.toHaveBeenCalled();

    unmount();

    // Case 2: safetyBlocked = false -> submits 1-share OrderIntent and shows backend status
    renderWithProviders(
      <RadarDrawer
        isOpen={true}
        onOpenChange={vi.fn()}
        briefing={SAMPLE_BRIEFING}
        safetyBlocked={false}
        onSubmitPracticeOrder={onSubmit}
      />,
    );

    await user.click(screen.getAllByTestId("radar-practice-toggle-000660")[0]!);
    const submitBtn = screen.getByTestId("radar-practice-order-submit");
    expect(submitBtn).toBeEnabled();
    await user.click(submitBtn);

    const resultBanner = await screen.findByTestId("radar-practice-order-result");
    expect(resultBanner).toHaveTextContent("submitted");
    expect(resultBanner).toHaveTextContent("KRX:000660");
    expect(submittedIntents).toHaveLength(1);
    expect(submittedIntents[0]!.quantity).toBe("1");
    expect(submittedIntents[0]!.side).toBe("buy");
    expect(submittedIntents[0]!.spec).toEqual({ kind: "market" });
  });

  describe("scan polling", () => {
    beforeEach(() => vi.useFakeTimers());
    afterEach(() => vi.useRealTimers());

    function radarServer(isScanning: (reads: number) => boolean) {
      const server = { reads: 0, scanStarted: false };
      const fetchImpl = async (input: RequestInfo | URL) => {
        if (String(input).endsWith("/radar/scan")) {
          server.scanStarted = true;
          return jsonResponse({ accepted: true, coalesced: false, scope: "tier1", message: "" }, 202);
        }
        if (server.scanStarted) server.reads += 1;
        return jsonResponse({
          ...SAMPLE_BRIEFING,
          is_scanning: server.scanStarted && isScanning(server.reads),
        });
      };
      return { server, fetchImpl };
    }

    async function startScan() {
      await act(() => vi.advanceTimersByTimeAsync(0));
      fireEvent.click(screen.getByTestId("radar-trigger-scan-btn"));
      await act(() => vi.advanceTimersByTimeAsync(0));
    }

    it("follows an accepted scan until the server reports it finished, then stops", async () => {
      const { server, fetchImpl } = radarServer((reads) => reads < 10);
      renderWithProviders(<RadarBriefingStrip fetchImpl={fetchImpl} />);
      await startScan();
      await act(() => vi.advanceTimersByTimeAsync(18_500));
      expect(screen.getByTestId("radar-freshness-badge")).toHaveTextContent("스캔 중");
      await act(() => vi.advanceTimersByTimeAsync(2_000));
      expect(screen.getByTestId("radar-freshness-badge")).toHaveTextContent("최신 스캔 완료");
      await act(() => vi.advanceTimersByTimeAsync(60_000));
      expect(server.reads).toBe(10);
    });

    it("gives up on a scan that never finishes and lets the user scan again", async () => {
      const { server, fetchImpl } = radarServer(() => true);
      renderWithProviders(<RadarBriefingStrip fetchImpl={fetchImpl} />);
      await startScan();
      await act(() => vi.advanceTimersByTimeAsync(301_000));
      expect(screen.getByRole("alert")).toHaveTextContent("스캔이 예상보다 오래 걸리고 있어요");
      expect(screen.getByTestId("radar-trigger-scan-btn")).toBeEnabled();
      const reads = server.reads;
      await act(() => vi.advanceTimersByTimeAsync(60_000));
      expect(server.reads).toBe(reads);
    });

    it("stops polling after unmount", async () => {
      const { server, fetchImpl } = radarServer(() => true);
      const { unmount } = renderWithProviders(<RadarBriefingStrip fetchImpl={fetchImpl} />);
      await startScan();
      await act(() => vi.advanceTimersByTimeAsync(4_500));
      expect(server.reads).toBe(2);
      unmount();
      await vi.advanceTimersByTimeAsync(60_000);
      expect(server.reads).toBe(2);
    });
  });

  it.each([
    ["0E-8", "0.00000000"],
    ["1.5E-7", "0.00000015"],
    ["-12E-1", "-1.2"],
    ["1.25E+3", "1250"],
    ["0.0120", "0.0120"],
  ])("accepts the backend decimal %s without losing digits", (raw, expected) => {
    const signal = { ...SAMPLE_BRIEFING.signals[0], change_1d_pct: raw };
    const parsed = RadarBriefingResponseSchema.parse({ ...SAMPLE_BRIEFING, signals: [signal] });
    expect(parsed.signals[0]?.change_1d_pct).toBe(expected);
  });

  it("still rejects a value that is not a decimal", () => {
    const signal = { ...SAMPLE_BRIEFING.signals[0], change_1d_pct: "NaN" };
    expect(RadarBriefingResponseSchema.safeParse({ ...SAMPLE_BRIEFING, signals: [signal] }).success).toBe(false);
  });

  it("rounds signed percentages to two decimals", () => {
    expect(formatSignedPct("0.00570539")).toBe("+0.57%");
    expect(formatSignedPct("-0.021")).toBe("-2.10%");
    expect(formatSignedPct("0.00001")).toBe("0.00%");
  });

  it("leaves no Korean interface text in English mode beyond the server's signal text", async () => {
    const english: RadarBriefingResponse = {
      ...SAMPLE_BRIEFING,
      signals: SAMPLE_BRIEFING.signals.map((signal) => ({
        ...signal, sector_ko: "", headline_ko: "headline", explanation_ko: "explanation", is_stale: true,
      })),
    };
    const { container } = render(
      <I18nProvider defaultLocale="en">
        <ThemeProvider>
          <RadarBriefingStrip briefing={english} onOpenDrawer={vi.fn()} onSelectSignal={vi.fn()} />
          <RadarDrawer isOpen onOpenChange={vi.fn()} briefing={english} safetyBlocked onTriggerScan={vi.fn()}
            fetchImpl={async () => jsonResponse({ ...SAMPLE_EVIDENCE,
              conditions: SAMPLE_EVIDENCE.conditions.map((cond) => ({ ...cond, left_label: "NVDA 1d" })) })} />
        </ThemeProvider>
      </I18nProvider>,
    );
    fireEvent.click(screen.getAllByTestId("radar-practice-toggle-000660")[0]!);
    fireEvent.click(screen.getAllByTestId("radar-evidence-toggle-000660")[0]!);
    expect(await screen.findByText("Measured")).toBeInTheDocument();
    expect(container.innerHTML).toContain("opportunity radar");
    expect(screen.getByTestId("radar-drawer").outerHTML + container.innerHTML).not.toMatch(/[가-힣]/);
  });
});
