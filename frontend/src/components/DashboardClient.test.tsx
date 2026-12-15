import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it } from "vitest";

import { DashboardClient } from "@/components/DashboardClient";
import { I18nProvider } from "@/design-system/i18n";
import { ThemeProvider } from "@/design-system/theme-provider";
import { SignalLoomApiClient, type FetchLike } from "@/lib/api";

afterEach(() => {
  cleanup();
  if (typeof window.localStorage?.clear === "function") {
    window.localStorage.clear();
  }
  delete document.documentElement.dataset.theme;
  delete document.documentElement.dataset.marketPalette;
  document.documentElement.lang = "";
});

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });
}

function defaultAccountPayload(krwEquity = "3700000") {
  return {
    balances: {
      KRW: {
        currency: "KRW",
        cash_available: "3000000",
        total_equity: krwEquity,
        daily_pnl: "0",
        peak_equity: krwEquity,
        as_of_utc: "2026-12-14T01:00:00+00:00",
      },
      USD: {
        currency: "USD",
        cash_available: "1500.00",
        total_equity: "1920.00",
        daily_pnl: "0",
        peak_equity: "1920.00",
        as_of_utc: "2026-12-14T01:00:00+00:00",
      },
    },
    positions: [
      {
        symbol: { exchange: "NASDAQ", ticker: "AAPL" },
        quantity: "2",
        avg_cost: "190.00",
        last_price: "210.00",
        currency: "USD",
      },
    ],
  };
}

function renderDashboard(client: SignalLoomApiClient) {
  return render(
    <I18nProvider>
      <ThemeProvider>
        <DashboardClient apiClient={client} pollIntervalMs={0} />
      </ThemeProvider>
    </I18nProvider>,
  );
}

describe("DashboardClient behavioral & safety guarantees (F.2, F.3, D.1)", () => {
  it("renders PAPER mode badge, balances, positions, and keeps Kill Switch non-optimistic on failure", async () => {
    let ksFailNext = true;
    const fakeFetch: FetchLike = async (input, init) => {
      const url = String(input);
      if (url.endsWith("/api/v1/system/status")) {
        return jsonResponse({
          trading_mode: "paper",
          broker: "kis",
          kill_switch: {
            active: false,
            reason: "",
            updated_at_utc: "2026-12-14T01:00:00+00:00",
          },
        });
      }
      if (url.endsWith("/api/v1/account/summary")) {
        return jsonResponse(defaultAccountPayload());
      }
      if (url.includes("/api/v1/orders?")) {
        return jsonResponse([]);
      }
      if (url.endsWith("/api/v1/risk/kill-switch") && init?.method === "POST") {
        if (ksFailNext) {
          ksFailNext = false;
          return jsonResponse(
            { code: "db_error", message: "sqlite busy", detail: null },
            500,
          );
        }
        return jsonResponse({
          active: true,
          reason: "volatility halt",
          updated_at_utc: "2026-12-14T01:05:00+00:00",
        });
      }
      return jsonResponse({ code: "not_found", message: "missing" }, 404);
    };

    const user = userEvent.setup();
    const client = new SignalLoomApiClient("http://test", fakeFetch);
    renderDashboard(client);

    expect(await screen.findByTestId("trading-mode-badge")).toHaveTextContent(
      "모의투자",
    );
    expect(screen.getByTestId("krw-equity")).toHaveTextContent("3,700,000 KRW");
    expect(screen.getByTestId("usd-equity")).toHaveTextContent("$1,920.00");
    expect(screen.getByText("NASDAQ:AAPL")).toBeInTheDocument();
    expect(screen.getByText("+$40.00")).toBeInTheDocument();

    // Attempt Kill Switch activation via Radix AlertDialog when backend fails -> MUST NOT optimistically flip (F.2)
    await user.click(screen.getByTestId("kill-switch-trigger"));
    await user.type(screen.getByLabelText("감사 로그 사유"), "volatility halt");
    await user.click(screen.getByTestId("kill-switch-confirm"));

    expect(await screen.findByRole("alert")).toHaveTextContent("sqlite busy");
    expect(screen.getByTestId("kill-switch-status")).toHaveTextContent(
      "해제됨 — 리스크 엔진 정상 가동",
    );

    // Retry when backend confirms -> state flips strictly from backend truth
    await user.click(screen.getByTestId("kill-switch-confirm"));
    await waitFor(() => {
      expect(screen.getByTestId("kill-switch-status")).toHaveTextContent(
        "발동됨 — 모든 신규 주문 차단",
      );
    });
  });

  it("switches Dark/Light theme, KR/Global palette, and KO/EN locale live", async () => {
    const fakeFetch: FetchLike = async (input) => {
      const url = String(input);
      if (url.endsWith("/api/v1/system/status")) {
        return jsonResponse({
          trading_mode: "paper",
          broker: "kis",
          kill_switch: {
            active: false,
            reason: "",
            updated_at_utc: "2026-12-14T01:00:00+00:00",
          },
        });
      }
      if (url.endsWith("/api/v1/account/summary")) {
        return jsonResponse(defaultAccountPayload());
      }
      return jsonResponse([]);
    };

    const user = userEvent.setup();
    const client = new SignalLoomApiClient("http://test", fakeFetch);
    renderDashboard(client);

    await screen.findByTestId("trading-mode-badge");
    expect(document.documentElement.dataset.theme).toBe("dark");
    const neutral = document.querySelector('div[data-astryx-theme="neutral"]');
    expect(neutral).toHaveAttribute("data-theme", "dark");
    expect(screen.getByText("본문으로 건너뛰기")).toBeInTheDocument();
    expect(document.documentElement.dataset.marketPalette).toBe("kr");
    expect(document.documentElement.lang).toBe("ko");
    expect(screen.getByTestId("trading-mode-badge")).toHaveTextContent("모의투자");

    await user.click(screen.getByTestId("locale-toggle"));
    expect(document.documentElement.lang).toBe("en");
    expect(screen.getByText("Skip to content")).toBeInTheDocument();
    expect(screen.getByTestId("trading-mode-badge")).toHaveTextContent(
      "PAPER MODE",
    );

    await user.click(screen.getByTestId("locale-toggle"));
    expect(document.documentElement.lang).toBe("ko");
    expect(screen.getByTestId("trading-mode-badge")).toHaveTextContent("모의투자");

    await user.click(screen.getByTestId("theme-toggle"));
    expect(document.documentElement.dataset.theme).toBe("light");
    expect(neutral).toHaveAttribute("data-theme", "light");

    await user.click(screen.getByTestId("market-palette-toggle"));
    expect(document.documentElement.dataset.marketPalette).toBe("global");
  });

  it("surfaces backend risk rejection (422) on OrderIntent submission", async () => {
    let attempts = 0;
    const fakeFetch: FetchLike = async (input, init) => {
      const url = String(input);
      if (url.endsWith("/api/v1/system/status")) {
        return jsonResponse({
          trading_mode: "paper",
          broker: "kis",
          kill_switch: {
            active: false,
            reason: "",
            updated_at_utc: "2026-12-14T01:00:00+00:00",
          },
        });
      }
      if (url.endsWith("/api/v1/account/summary")) {
        return jsonResponse(defaultAccountPayload());
      }
      if (url.includes("/api/v1/orders?")) {
        return jsonResponse([]);
      }
      if (url.endsWith("/api/v1/orders/intents") && init?.method === "POST") {
        attempts++;
        return jsonResponse(
          {
            code: "risk_rejected",
            message: "kill_switch_active (halt)",
            detail: ["kill_switch_active (halt)"],
          },
          422,
        );
      }
      return jsonResponse({}, 404);
    };

    const user = userEvent.setup();
    const client = new SignalLoomApiClient("http://test", fakeFetch);
    renderDashboard(client);

    await screen.findByTestId("trading-mode-badge");
    await user.click(screen.getByText("수동 주문"));
    await user.click(screen.getByTestId("submit-order-intent"));

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "risk_rejected: kill_switch_active (halt)",
    );
    expect(attempts).toBe(1);
  });

  it("aborts a poll and ignores its late success after a confirmed halt", async () => {
    const user = userEvent.setup();
    const clear = { active: false, reason: "", updated_at_utc: "2026-12-14T01:00:00Z" };
    const status = { trading_mode: "paper", broker: "kis", kill_switch: clear };
    let resolvePoll!: (result: Response) => void;
    let confirm!: (result: Response) => void;
    let signal: AbortSignal | null | undefined;
    let polls = 0;
    let submissions = 0;
    renderDashboard(new SignalLoomApiClient("http://test", async (input, init) => {
      const url = String(input);
      if (url.endsWith("/system/status")) {
        if (++polls === 1) return jsonResponse(status);
        signal = init?.signal;
        return new Promise<Response>((resolve) => { resolvePoll = resolve; });
      }
      if (url.endsWith("/risk/kill-switch")) return new Promise<Response>((resolve) => { confirm = resolve; });
      if (url.endsWith("/account/summary")) return jsonResponse(defaultAccountPayload());
      if (url.endsWith("/orders/intents")) submissions++;
      return jsonResponse([]);
    }));
    await screen.findByText("모의투자");
    await user.click(screen.getByTestId("refresh-now"));
    await user.click(screen.getByTestId("kill-switch-trigger"));
    await user.click(screen.getByTestId("kill-switch-confirm"));
    expect(signal?.aborted).toBe(true);
    expect(screen.getByTestId("submit-order-intent")).toBeDisabled();
    expect(screen.getByTestId("kill-switch-status")).not.toHaveTextContent("발동됨");
    fireEvent.click(screen.getByTestId("refresh-now"));
    expect(polls).toBe(2);
    await act(async () => confirm(jsonResponse({ ...clear, active: true })));
    await act(async () => resolvePoll(jsonResponse(status)));
    expect(screen.getByTestId("kill-switch-status")).toHaveTextContent("발동됨");
    await user.click(screen.getByText("수동 주문"));
    const submit = screen.getByTestId("submit-order-intent");
    expect(submit).toBeDisabled();
    fireEvent.submit(submit.closest("form")!);
    expect(submissions).toBe(0);
  });

  it("fails closed on unknown status and clears market orders when leaving KRX", async () => {
    const user = userEvent.setup();
    let submissions = 0;
    renderDashboard(new SignalLoomApiClient("http://test", async (input, init) => {
      if (init?.method === "POST") submissions++;
      return jsonResponse({ message: String(input) }, 503);
    }));
    await user.click(screen.getByText("수동 주문"));
    const submit = screen.getByTestId("submit-order-intent");
    expect(submit).toBeDisabled();
    fireEvent.submit(submit.closest("form")!);
    expect(submissions).toBe(0);
    const exchange = screen.getByLabelText("거래소");
    const kind = screen.getByLabelText("주문유형");
    await user.selectOptions(exchange, "KRX");
    await user.selectOptions(kind, "market");
    for (const market of ["NYSE", "NASDAQ", "AMEX"]) {
      await user.selectOptions(exchange, market);
      expect(kind).toHaveValue("limit");
      expect(kind).not.toHaveTextContent("시장가");
    }
  });

  it("prevents stale out-of-order responses from overwriting newer state", async () => {
    const slowHolder: { resolve?: (res: Response) => void } = {};
    let accountCallCount = 0;

    const fakeFetch: FetchLike = async (input) => {
      const url = String(input);
      if (url.endsWith("/api/v1/system/status")) {
        return jsonResponse({
          trading_mode: "paper",
          broker: "kis",
          kill_switch: {
            active: false,
            reason: "",
            updated_at_utc: "2026-12-14T01:00:00+00:00",
          },
        });
      }
      if (url.includes("/api/v1/orders?")) {
        return jsonResponse([]);
      }
      if (url.endsWith("/api/v1/account/summary")) {
        accountCallCount += 1;
        if (accountCallCount === 1) {
          return new Promise<Response>((resolve) => {
            slowHolder.resolve = resolve;
          });
        }
        return jsonResponse(defaultAccountPayload("9900000"));
      }
      return jsonResponse({}, 404);
    };

    const user = userEvent.setup();
    const client = new SignalLoomApiClient("http://test", fakeFetch);
    renderDashboard(client);

    await waitFor(() => {
      expect(accountCallCount).toBe(1);
    });

    await user.click(screen.getByTestId("refresh-now"));
    await waitFor(() => {
      expect(screen.getByTestId("krw-equity")).toHaveTextContent("9,900,000 KRW");
    });

    slowHolder.resolve?.(jsonResponse(defaultAccountPayload("1100000")));
    await new Promise((r) => setTimeout(r, 30));
    expect(screen.getByTestId("krw-equity")).toHaveTextContent("9,900,000 KRW");
  });
});
