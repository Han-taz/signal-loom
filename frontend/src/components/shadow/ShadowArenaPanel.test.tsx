import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeAll, describe, expect, it } from "vitest";

import { ShadowArenaPanel } from "@/components/shadow/ShadowArenaPanel";
import { I18nProvider } from "@/design-system/i18n";
import { ThemeProvider } from "@/design-system/theme-provider";
import { ShadowArenaApiClient } from "@/lib/shadow-api";
import type {
  PromoteShadowEntryRequest,
  ShadowEntryView,
  ShadowLeaderboardResponse,
} from "@/lib/shadow-schemas";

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

function buildEntry(overrides: Partial<ShadowEntryView> = {}): ShadowEntryView {
  const base: ShadowEntryView = {
    entry_id: "entry-graduated",
    arena_id: "arena-kr-1",
    workflow_id: "wf-sma",
    workflow_name: "삼성전자 골든크로스",
    is_benchmark: false,
    rank: 1,
    status: "graduated",
    enrolled_graph_hash: "aaaa1111bbbb2222",
    live_graph_hash: "aaaa1111bbbb2222",
    version_intact: true,
    cash_krw: "5200000",
    cash_usd: "0",
    equity_krw: "10850000",
    equity_usd: "0",
    peak_equity_krw: "10900000",
    peak_equity_usd: "0",
    net_return_pct: "0.0850",
    benchmark_alpha_pct: "0.0350",
    max_drawdown_pct: "0.0420",
    trading_days_observed: 45,
    total_fills: 14,
    closed_trades: 7,
    winning_trades: 5,
    win_rate_pct: "0.7143",
    halt_count: 0,
    positions: [],
    equity_curve: [
      {
        tick_id: "tick-1",
        entry_id: "entry-graduated",
        trading_date: "2026-10-01",
        timestamp_utc: "2026-10-01T02:00:00Z",
        equity_krw: "10000000",
        equity_usd: "0",
        cash_krw: "10000000",
        cash_usd: "0",
        drawdown_pct: "0",
        net_return_pct: "0",
      },
      {
        tick_id: "tick-2",
        entry_id: "entry-graduated",
        trading_date: "2026-12-18",
        timestamp_utc: "2026-12-18T02:00:00Z",
        equity_krw: "10850000",
        equity_usd: "0",
        cash_krw: "5200000",
        cash_usd: "0",
        drawdown_pct: "0.0420",
        net_return_pct: "0.0850",
      },
    ],
    graduation: {
      eligible: true,
      required_passed_count: 5,
      required_total_count: 5,
      trading_days_observed: 45,
      min_trading_days: 45,
      checks: [
        {
          gate_id: "min_trading_days",
          label_ko: "최소 실전 관측 거래일",
          required: true,
          passed: true,
          observed: "45",
          threshold: "45",
          detail: "45 / 45 거래일",
        },
        {
          gate_id: "max_drawdown",
          label_ko: "최대 낙폭 (MDD) 한도",
          required: true,
          passed: true,
          observed: "0.0420",
          threshold: "0.1000",
          detail: "최대 낙폭 4.20% (한도 10.00% 이하)",
        },
        {
          gate_id: "min_closed_trades",
          label_ko: "최소 완결 거래 수",
          required: true,
          passed: true,
          observed: "7",
          threshold: "5",
          detail: "7 / 5회 완결",
        },
        {
          gate_id: "positive_net_return",
          label_ko: "수수료·세금 반영 순수익률",
          required: true,
          passed: true,
          observed: "0.0850",
          threshold: "0.0000",
          detail: "순수익률 +8.50% (기준 0.00% 초과)",
        },
        {
          gate_id: "version_integrity",
          label_ko: "전략 무결성 및 무오류 가동",
          required: true,
          passed: true,
          observed: "0",
          threshold: "0",
          detail: "전략 규칙 유지 및 무오류 가동",
        },
        {
          gate_id: "beat_benchmark",
          label_ko: "단순보유 대비 초과수익 (알파)",
          required: false,
          passed: true,
          observed: "0.0350",
          threshold: "0",
          detail: "알파 +3.50%",
        },
      ],
      blocking_reasons: [],
      benchmark_alpha_pct: "0.0350",
    },
    promoted_schedule_id: null,
    enrolled_at_utc: "2026-10-01T00:00:00Z",
    graduated_at_utc: "2026-12-18T02:00:00Z",
    promoted_at_utc: null,
    updated_at_utc: "2026-12-18T02:00:00Z",
  };
  return { ...base, ...overrides };
}

function buildLeaderboard(): ShadowLeaderboardResponse {
  const graduated = buildEntry();
  const inProgress = buildEntry({
    entry_id: "entry-progress",
    workflow_id: "wf-rsi",
    workflow_name: "삼성전자 RSI 반등",
    rank: 2,
    status: "active",
    net_return_pct: "0.0210",
    benchmark_alpha_pct: "-0.0290",
    max_drawdown_pct: "0.0310",
    trading_days_observed: 18,
    closed_trades: 3,
    winning_trades: 2,
    win_rate_pct: "0.6667",
    graduated_at_utc: null,
    graduation: {
      eligible: false,
      required_passed_count: 3,
      required_total_count: 5,
      trading_days_observed: 18,
      min_trading_days: 45,
      checks: graduated.graduation.checks,
      blocking_reasons: ["min_trading_days", "min_closed_trades"],
      benchmark_alpha_pct: "-0.0290",
    },
  });
  const drifted = buildEntry({
    entry_id: "entry-drifted",
    workflow_id: "wf-mom",
    workflow_name: "삼성전자 모멘텀 추세",
    rank: 3,
    status: "invalidated_edited",
    version_intact: false,
    live_graph_hash: "ffff9999eeee8888",
    net_return_pct: "0.0600",
    benchmark_alpha_pct: "0.0100",
    graduation: {
      ...graduated.graduation,
      eligible: false,
      required_passed_count: 4,
      blocking_reasons: ["version_integrity"],
    },
  });
  const benchmark = buildEntry({
    entry_id: "bench-kr-1",
    workflow_id: "__benchmark_buy_and_hold__",
    workflow_name: "단순보유 (Buy & Hold)",
    is_benchmark: true,
    rank: null,
    status: "active",
    net_return_pct: "0.0500",
    benchmark_alpha_pct: null,
    max_drawdown_pct: "0.0600",
    trading_days_observed: 45,
  });

  return {
    arena: {
      arena_id: "arena-kr-1",
      name: "삼성전자 3파전 스타터 아레나",
      description: "동일 시세 격리 대결",
      currency: "KRW",
      initial_cash_krw: "10000000",
      initial_cash_usd: "0",
      benchmark_symbol: { exchange: "KRX", ticker: "005930" },
      tick_interval_seconds: 300,
      policy: {
        min_trading_days: 45,
        max_drawdown_pct: "0.10",
        min_closed_trades: 5,
        min_net_return_pct: "0",
        require_beat_benchmark: false,
      },
      status: "active",
      last_tick_at_utc: "2026-12-18T02:00:00Z",
      last_tick_id: "tick-arena-kr-1-1797559200",
      created_at_utc: "2026-10-01T00:00:00Z",
      updated_at_utc: "2026-12-18T02:00:00Z",
    },
    entries: [graduated, inProgress, drifted],
    benchmark,
    latest_evidence: null,
    recent_fills: [],
  };
}

function renderPanel(apiClient: ShadowArenaApiClient) {
  return render(
    <ThemeProvider>
      <I18nProvider>
        <ShadowArenaPanel apiClient={apiClient} />
      </I18nProvider>
    </ThemeProvider>,
  );
}

describe("ShadowArenaPanel leaderboard, drift lock, and promotion review", () => {
  it("renders empty-state starter CTA and creates starter arena on click", async () => {
    const user = userEvent.setup();
    const board = buildLeaderboard();
    let createdStarter = false;

    const api = new ShadowArenaApiClient("http://test", async (input, init) => {
      const url = String(input);
      if (url.endsWith("/api/v1/shadow/arenas") && (!init?.method || init.method === "GET")) {
        return jsonResponse(createdStarter ? [board.arena] : []);
      }
      if (url.endsWith("/api/v1/shadow/arenas") && init?.method === "POST") {
        const body = JSON.parse(String(init.body)) as { starter_preset?: string };
        expect(body.starter_preset).toBe("kr_samsung_race");
        createdStarter = true;
        return jsonResponse(board, 201);
      }
      return jsonResponse({ code: "not_found", message: "not found" }, 404);
    });

    renderPanel(api);

    const cta = await screen.findByRole("button", { name: /삼성전자 3파전 스타터 아레나 시작/ });
    await user.click(cta);

    expect(await screen.findByText("삼성전자 3파전 스타터 아레나")).toBeInTheDocument();
    expect(screen.getByTestId("shadow-row-benchmark")).toBeInTheDocument();
  });

  it("enforces 승격 검토 gating, displays drift lock + fork action, and confirms promotion defaulting to APPROVAL_REQUIRED", async () => {
    const user = userEvent.setup();
    const board = buildLeaderboard();
    const forkedIds: string[] = [];
    const promotedPayloads: { entryId: string; payload: PromoteShadowEntryRequest }[] = [];

    const api = new ShadowArenaApiClient("http://test", async (input, init) => {
      const url = String(input);
      if (url.endsWith("/api/v1/shadow/arenas") && (!init?.method || init.method === "GET")) {
        return jsonResponse([board.arena]);
      }
      if (url.endsWith("/api/v1/shadow/arenas/arena-kr-1")) {
        return jsonResponse(board);
      }
      if (url.endsWith("/api/v1/shadow/entries/entry-drifted/fork") && init?.method === "POST") {
        forkedIds.push("entry-drifted");
        return jsonResponse(
          buildEntry({
            entry_id: "entry-forked-new",
            workflow_name: "삼성전자 모멘텀 추세",
            trading_days_observed: 0,
            status: "active",
            version_intact: true,
          }),
          201,
        );
      }
      if (
        url.endsWith("/api/v1/shadow/entries/entry-graduated/promote") &&
        init?.method === "POST"
      ) {
        const payload = JSON.parse(String(init.body)) as PromoteShadowEntryRequest;
        promotedPayloads.push({ entryId: "entry-graduated", payload });
        return jsonResponse({
          entry: buildEntry({ status: "promoted", promoted_schedule_id: "shadow-entry-grad" }),
          schedule: {
            schedule_id: "shadow-entry-grad",
            workflow_id: "wf-sma",
            name: "[Shadow승격] 삼성전자 골든크로스",
            enabled: true,
            interval_seconds: 300,
            market_hours_only: true,
            execution_policy: payload.target_policy,
            last_run_at_utc: null,
            last_status: null,
            last_error: null,
            created_at_utc: "2026-12-18T02:05:00Z",
            updated_at_utc: "2026-12-18T02:05:00Z",
          },
          trading_mode: "paper",
          message: "'삼성전자 골든크로스' 전략이 APPROVAL_REQUIRED 정책으로 승격되었습니다.",
        });
      }
      return jsonResponse({ code: "not_found", message: "not found" }, 404);
    });

    renderPanel(api);

    // Wait for leaderboard + Buy & Hold baseline + SVG benchmark curve
    expect(await screen.findByTestId("shadow-row-entry-graduated")).toBeInTheDocument();
    expect(screen.getByTestId("shadow-row-benchmark")).toBeInTheDocument();
    expect(screen.getByTestId("shadow-line-benchmark")).toBeInTheDocument();
    expect(screen.getByText("18/45 거래일")).toBeInTheDocument();

    // Ineligible entry (18/45 days) MUST have 승격 검토 disabled (Astryx uses aria-disabled="true")
    const progressRow = screen.getByTestId("shadow-row-entry-progress");
    const progressPromoteBtn = within(progressRow).getByRole("button", { name: /승격 검토/ });
    expect(progressPromoteBtn).toHaveAttribute("aria-disabled", "true");
    await user.click(progressPromoteBtn);
    expect(screen.queryByText(/실전 승격 검토/)).not.toBeInTheDocument();

    // Drifted entry MUST show drift lock badge, disabled 승격 검토, and working fork CTA
    const driftedRow = screen.getByTestId("shadow-row-entry-drifted");
    expect(within(driftedRow).getByText("규칙 변경됨 · 승격 잠금")).toBeInTheDocument();
    expect(within(driftedRow).getByRole("button", { name: /승격 검토/ })).toHaveAttribute(
      "aria-disabled",
      "true",
    );

    const forkBtn = within(driftedRow).getByRole("button", {
      name: /새 버전으로 0일부터 재참가/,
    });
    await user.click(forkBtn);
    await waitFor(() => expect(forkedIds).toEqual(["entry-drifted"]));

    // Graduated intact entry MUST have 승격 검토 enabled -> opens PromotionReviewCard
    const gradRow = screen.getByTestId("shadow-row-entry-graduated");
    const gradPromoteBtn = within(gradRow).getByRole("button", { name: /승격 검토/ });
    expect(gradPromoteBtn).toBeEnabled();
    await user.click(gradPromoteBtn);

    // Verify 5-gate checklist + paper-first warning + default APPROVAL_REQUIRED confirmation
    expect(await screen.findByText(/실전 승격 검토 · 삼성전자 골든크로스/)).toBeInTheDocument();
    expect(screen.getByText(/모의투자 우선 안전 원칙/)).toBeInTheDocument();
    expect(screen.getByTestId("gate-check-min_trading_days")).toBeInTheDocument();
    expect(screen.getByTestId("gate-check-version_integrity")).toBeInTheDocument();

    const confirmBtn = screen.getByRole("button", { name: "확인하고 승격하기" });
    await user.click(confirmBtn);

    await waitFor(() => expect(promotedPayloads).toHaveLength(1));
    expect(promotedPayloads[0]!.entryId).toBe("entry-graduated");
    expect(promotedPayloads[0]!.payload.confirm).toBe(true);
    expect(promotedPayloads[0]!.payload.target_policy).toBe("APPROVAL_REQUIRED");
  });
});
