import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { Workspace } from "@/components/Workspace";
import { I18nProvider } from "@/design-system/i18n";
import { ThemeProvider } from "@/design-system/theme-provider";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

function CrashyPanel({ shouldThrow }: { shouldThrow: boolean }) {
  if (shouldThrow) {
    throw new Error("Simulated chart render crash");
  }
  return <div data-testid="recovered-panel">Recovered content</div>;
}

describe("Workspace ErrorBoundary isolation", () => {
  it("keeps KillSwitchControl mounted when a child panel throws during render and recovers on retry", async () => {
    vi.spyOn(console, "error").mockImplementation(() => {});
    const user = userEvent.setup();

    let shouldThrow = true;
    const safety = {
      status: {
        trading_mode: "paper" as const,
        broker: "kis-paper",
        live_trading_enabled: false,
        kill_switch: {
          active: false,
          reason: "",
          updated_at_utc: "2026-12-19T00:00:00Z",
        },
        risk_limits: {
          max_order_notional_krw: "1000000",
          max_order_notional_usd: "1000",
          max_symbol_weight: "0.20",
          max_daily_loss_pct: "0.03",
          max_drawdown_pct: "0.10",
          enforce_market_hours: true,
        },
      },
      refreshing: false,
      refreshAll: async () => {},
      toggle: async () => {},
      blocked: false,
      error: null,
      unverified: false,
      paperReady: true,
      verifyPaper: async () => true,
    };

    const { rerender } = render(
      <I18nProvider>
        <ThemeProvider>
          <Workspace page="/" safety={safety}>
            <CrashyPanel shouldThrow={shouldThrow} />
          </Workspace>
        </ThemeProvider>
      </I18nProvider>,
    );

    // Child crashed, but ErrorBoundary caught it and Kill Switch stayed mounted!
    expect(screen.getByTestId("panel-error-boundary")).toBeVisible();
    expect(screen.getByTestId("kill-switch-trigger")).toBeVisible();

    shouldThrow = false;
    rerender(
      <I18nProvider>
        <ThemeProvider>
          <Workspace page="/" safety={safety}>
            <CrashyPanel shouldThrow={shouldThrow} />
          </Workspace>
        </ThemeProvider>
      </I18nProvider>,
    );

    await user.click(screen.getByTestId("error-boundary-retry-btn"));
    expect(screen.getByTestId("recovered-panel")).toBeVisible();
  });
});
