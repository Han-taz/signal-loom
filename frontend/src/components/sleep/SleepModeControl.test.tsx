import { cleanup, render as renderBare, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState, type ReactElement } from "react";
import { afterEach, beforeAll, describe, expect, it, vi } from "vitest";

import { SleepDigestCard } from "@/components/sleep/SleepDigestCard";
import { SleepModeControl } from "@/components/sleep/SleepModeControl";
import { I18nProvider, type Locale } from "@/design-system/i18n";
import type {
  SleepModeConfigUpdate,
  SleepModeStatusResponse,
  SleepMorningDigest,
} from "@/lib/sleep-schemas";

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

afterEach(() => {
  cleanup();
});

function render(ui: ReactElement, locale: Locale = "ko") {
  return renderBare(ui, {
    wrapper: ({ children }) => <I18nProvider defaultLocale={locale}>{children}</I18nProvider>,
  });
}

function makeStatus(overrides?: Partial<SleepModeStatusResponse>): SleepModeStatusResponse {
  return {
    config: {
      enabled: false,
      schedule_mode: "us_market_auto",
      start_kst: "23:00",
      end_kst: "06:30",
      target_markets: "us_only",
      action_policy: "cap_size",
      buy_size_multiplier: "0.50",
      macro_blackout_enabled: true,
      digest_hour_kst: 7,
      digest_minute_kst: 30,
      updated_at_utc: "2026-12-18T12:00:00Z",
    },
    status: {
      now_utc: "2026-12-18T12:00:00Z",
      now_kst_iso: "2026-12-18T21:00:00+09:00",
      now_ny_iso: "2026-12-18T07:00:00-05:00",
      is_sleep_window_active: false,
      window_reason: "us_regular_session_closed",
      active_blackout_event: null,
      effective_state: "off",
      calendar_health: "ok",
      calendar_version: "2025-2027.v1",
      calendar_coverage_end_utc: "2027-12-10T13:30:00Z",
      next_macro_events: [
        {
          event_id: "builtin-fomc-2026-12-09",
          kind: "FOMC",
          title: "FOMC Rate Decision (2026-12-09)",
          scheduled_at_utc: "2026-12-09T19:00:00Z",
          pre_minutes: 30,
          post_minutes: 60,
          enabled: true,
          source: "builtin",
        },
      ],
    },
    events: [
      {
        event_id: "builtin-fomc-2026-12-09",
        kind: "FOMC",
        title: "FOMC Rate Decision (2026-12-09)",
        scheduled_at_utc: "2026-12-09T19:00:00Z",
        pre_minutes: 30,
        post_minutes: 60,
        enabled: true,
        source: "builtin",
      },
    ],
    ...overrides,
  };
}

function makeDigest(overrides?: Partial<SleepMorningDigest>): SleepMorningDigest {
  return {
    digest_id: "sleep-digest-2026-12-19",
    kst_date: "2026-12-19",
    window_start_utc: "2026-12-18T11:00:00Z",
    window_end_utc: "2026-12-18T22:35:00Z",
    blocked_buy_count: 1,
    capped_buy_count: 1,
    macro_blackout_block_count: 1,
    protective_sell_count: 2,
    valuation_status: "valued",
    estimated_delta_usd: "28.00",
    estimated_delta_krw: null,
    calendar_health: "ok",
    rows: [
      {
        receipt_id: "rcpt-sleep-block-0001",
        symbol: { exchange: "NASDAQ", ticker: "AAPL" },
        side: "buy",
        outcome: "sleep_mode_blocked",
        primary_reason_code: "SLEEP_MODE_BLOCKED",
        original_quantity: "4",
        executed_quantity: "0",
        protected_quantity: "4",
        reference_price: "200.00",
        morning_price: "190.00",
        estimated_delta: "40.00",
        currency: "USD",
        decided_at_utc: "2026-12-18T15:00:00Z",
        valuation_status: "valued",
      },
    ],
    generated_at_utc: "2026-12-18T22:35:00Z",
    notified: true,
    ...overrides,
  };
}

describe("SleepModeControl & SleepDigestCard behavioral guarantees (F.2, F.3)", () => {
  it("never optimistically flips the master switch when backend save fails (F.2)", async () => {
    const user = userEvent.setup();
    const failingSave = vi.fn(async () => {
      throw new Error("서버 저장 실패 (HTTP 503)");
    });

    render(
      <SleepModeControl
        status={makeStatus()}
        defaultOpen
        onSaveConfig={failingSave}
      />,
    );

    const masterSwitch = screen.getByRole("switch", { name: "수면 모드 활성화" });
    expect(masterSwitch).not.toBeChecked();

    await user.click(masterSwitch);

    expect(failingSave).toHaveBeenCalledTimes(1);
    expect(await screen.findByTestId("sleep-mode-error")).toHaveTextContent(
      "서버 저장 실패 (HTTP 503)",
    );
    // Must stay unchecked because backend rejected the update
    expect(masterSwitch).not.toBeChecked();
    expect(screen.getByTestId("sleep-mode-pill")).toHaveTextContent("수면 방패 OFF");
  });

  it("flips master switch only after server confirms the update (F.2)", async () => {
    const user = userEvent.setup();
    let resolveServer!: (val: SleepModeStatusResponse) => void;

    function StatefulHarness() {
      const [data, setData] = useState<SleepModeStatusResponse>(() => makeStatus());
      const handleSave = (next: SleepModeConfigUpdate) =>
        new Promise<SleepModeStatusResponse>((resolve) => {
          resolveServer = (confirmed) => {
            setData(confirmed);
            resolve(confirmed);
          };
          void next;
        });

      return <SleepModeControl status={data} defaultOpen onSaveConfig={handleSave} />;
    }

    render(<StatefulHarness />);

    const masterSwitch = screen.getByRole("switch", { name: "수면 모드 활성화" });
    expect(masterSwitch).not.toBeChecked();

    await user.click(masterSwitch);
    // While in-flight, switch must STILL remain unchecked (non-optimistic)
    expect(masterSwitch).not.toBeChecked();

    const confirmed = makeStatus();
    confirmed.config.enabled = true;
    confirmed.status.effective_state = "active_sleep";
    resolveServer(confirmed);

    await waitFor(() => {
      expect(masterSwitch).toBeChecked();
    });
    expect(screen.getByTestId("sleep-mode-pill")).toHaveTextContent("수면 방패 작동중");
  });

  it("renders fixed non-toggleable protective SELL reassurance banner", () => {
    render(<SleepModeControl status={makeStatus()} defaultOpen />);

    const banner = screen.getByTestId("protective-sell-banner");
    expect(banner).toHaveTextContent("손절·익절 매도 주문은 항상 허용돼요");
    // Must contain zero checkboxes or switches — invariant cannot be disabled
    expect(within(banner).queryByRole("switch")).toBeNull();
    expect(within(banner).queryByRole("checkbox")).toBeNull();
  });

  it("shows stale macro calendar alert on both pill and drawer", () => {
    const base = makeStatus();
    const staleStatus = makeStatus({
      status: {
        ...base.status,
        calendar_health: "stale_or_empty",
        next_macro_events: [],
      },
    });

    render(<SleepModeControl status={staleStatus} defaultOpen />);

    expect(screen.getByTestId("sleep-pill-calendar-stale")).toHaveTextContent("캘린더 만료");
    expect(screen.getByTestId("macro-calendar-stale-alert")).toHaveTextContent(
      "내장 매크로 캘린더가 만료되었거나 비어 있어요",
    );
  });

  it("renders morning digest metrics, expands receipt rows, handles pending_quote, and dismisses", async () => {
    const user = userEvent.setup();
    const onDismiss = vi.fn();

    const { rerender } = render(
      <SleepDigestCard digest={makeDigest()} onDismiss={onDismiss} />,
    );

    const card = screen.getByTestId("sleep-digest-card");
    expect(card).toHaveTextContent("간밤 야간 방패 요약");
    expect(card).toHaveTextContent("2건"); // 1 sleep block + 1 macro blackout
    expect(screen.getByTestId("sleep-digest-delta")).toHaveTextContent("+$28.00");
    expect(card).toHaveTextContent("방어한 추정 손실");

    // Expand receipt rows
    expect(screen.queryByTestId("sleep-digest-rows")).toBeNull();
    await user.click(screen.getByRole("button", { name: "상세 영수증 보기" }));
    const rows = screen.getByTestId("sleep-digest-rows");
    expect(rows).toHaveTextContent("NASDAQ:AAPL");
    expect(rows).toHaveTextContent("4주 → 0주");

    // Offline pending_quote fallback rendering
    rerender(
      <SleepDigestCard
        digest={makeDigest({
          valuation_status: "pending_quote",
          estimated_delta_usd: null,
        })}
        onDismiss={onDismiss}
      />,
    );
    expect(screen.getByTestId("sleep-digest-delta")).toHaveTextContent("아침 시세 대기 중");

    // Dismiss hides card
    await user.click(screen.getByRole("button", { name: "요약 카드 닫기" }));
    expect(onDismiss).toHaveBeenCalledTimes(1);
    expect(screen.queryByTestId("sleep-digest-card")).toBeNull();
  });

  it("shows no Korean in the pill, drawer or morning digest when the locale is English", async () => {
    const user = userEvent.setup();
    const base = makeStatus();
    const { container } = render(
      <>
        <SleepModeControl
          status={makeStatus({ status: { ...base.status, calendar_health: "stale_or_empty" } })}
          defaultOpen
        />
        <SleepDigestCard digest={makeDigest()} />
      </>,
      "en",
    );
    await user.click(screen.getByRole("button", { name: "Show receipts" }));

    expect(screen.getByTestId("sleep-mode-pill")).toHaveTextContent("Sleep Shield off");
    expect(screen.getByRole("switch", { name: "Enable Sleep Mode" })).toBeInTheDocument();
    expect(container.innerHTML).not.toMatch(/[가-힣]/);
  });
});
