import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { KillSwitchControl } from "@/components/KillSwitchControl";
import { OrderIntentForm } from "@/components/OrderIntentForm";
import { COPILOT_FILL_ORDER_EVENT } from "@/components/copilot/copilot-events";
import { I18nProvider } from "@/design-system/i18n";
import { ApiRequestError, type SignalLoomApiClient } from "@/lib/api";
import type { OrderIntentRequest, Quote } from "@/lib/schemas";

describe("Wave 3 frontend resilience & safety invariants (P0-04, P1-18, P1-20)", () => {
  afterEach(() => cleanup());
  it("P0-04: preserves the same run_id across uncertain transport retries and rotates after success", async () => {
    const user = userEvent.setup();
    const submittedRunIds: string[] = [];
    let attempt = 0;

    const onSubmit = vi.fn(async (intent: OrderIntentRequest) => {
      submittedRunIds.push(intent.run_id);
      attempt += 1;
      if (attempt === 1) {
        throw new ApiRequestError(504, "GATEWAY_TIMEOUT", "gateway timeout");
      }
    });

    render(
      <I18nProvider defaultLocale="en">
        <OrderIntentForm blocked={false} mode="paper" onSubmitIntent={onSubmit} />
      </I18nProvider>,
    );

    const priceInput = screen.getByLabelText(/limit price/i);
    await user.clear(priceInput);
    await user.type(priceInput, "200");

    const submitBtn = screen.getByTestId("submit-order-intent");
    await user.click(submitBtn);

    await waitFor(() => {
      expect(screen.getByRole("alert")).toHaveTextContent(/same order key/i);
    });

    // Retry without changing inputs -> MUST reuse exact same run_id
    await user.click(submitBtn);
    await waitFor(() => expect(onSubmit).toHaveBeenCalledTimes(2));
    expect(submittedRunIds[0]).toBe(submittedRunIds[1]);

    // After confirmed success, a new submission rotates run_id (after tick)
    vi.spyOn(Date, "now").mockReturnValueOnce(Date.now() + 9999);
    await user.click(submitBtn);
    await waitFor(() => expect(onSubmit).toHaveBeenCalledTimes(3));
    expect(submittedRunIds[2]).not.toBe(submittedRunIds[1]);
  });

  it("P1-20: clears stale price on Copilot fill without limit_price and ignores stale late quotes", async () => {
    const user = userEvent.setup();
    let resolveQuote!: (q: Quote) => void;
    const mockClient = {
      getQuote: vi.fn(
        () =>
          new Promise<Quote>((resolve) => {
            resolveQuote = resolve;
          }),
      ),
    } as unknown as SignalLoomApiClient;

    render(
      <I18nProvider defaultLocale="en">
        <OrderIntentForm
          client={mockClient}
          blocked={false}
          mode="paper"
          onSubmitIntent={vi.fn(async () => {})}
        />
      </I18nProvider>,
    );

    const priceInput = screen.getByLabelText(/limit price/i) as HTMLInputElement;
    await user.type(priceInput, "180");
    expect(priceInput.value).toBe("180");

    // 1. Copilot dispatches a new symbol draft WITHOUT limit_price -> old price 180 MUST be cleared
    window.dispatchEvent(
      new CustomEvent(COPILOT_FILL_ORDER_EVENT, {
        detail: {
          exchange: "NASDAQ",
          ticker: "MSFT",
          name: "Microsoft",
          side: "buy",
          order_kind: "limit",
          quantity: "1",
        },
      }),
    );
    await waitFor(() => {
      expect((screen.getByLabelText(/limit price/i) as HTMLInputElement).value).toBe("");
    });

    // 2. User starts loading live quote, then manually types 410 before quote arrives
    await user.click(screen.getByTestId("load-quote-btn"));
    await user.type(screen.getByLabelText(/limit price/i), "410");

    resolveQuote({
      symbol: { exchange: "NASDAQ", ticker: "MSFT" },
      last_price: "399",
      currency: "USD",
      volume: 100,
      as_of_utc: "2026-12-19T10:00:00Z",
    });

    await waitFor(() => {
      expect((screen.getByLabelText(/limit price/i) as HTMLInputElement).value).toBe("410");
    });
  });

  it("P1-18: offers only a halt, never a resume, while backend status is unverified", async () => {
    const user = userEvent.setup();
    const onToggle = vi.fn(async (_active: boolean, _reason: string) => {});
    render(
      <I18nProvider defaultLocale="en">
        <KillSwitchControl
          unverified={true}
          state={{ active: true, reason: "halt", updated_at_utc: "2026-12-19T10:00:00Z" }}
          onToggle={onToggle}
        />
      </I18nProvider>,
    );

    // The stored "halted" value is stale, so the control offers a halt and never a resume.
    await user.click(screen.getByTestId("kill-switch-trigger"));
    expect(screen.queryByText(/Resume trading\?/)).toBeNull();
    await user.click(screen.getByTestId("kill-switch-confirm"));
    expect(onToggle.mock.calls).toEqual([[true, "operator-halt"]]);
  });

  it("disables an open resume confirmation when the status stops being verified", async () => {
    const user = userEvent.setup();
    const onToggle = vi.fn(async () => {});
    const control = (unverified: boolean) => (
      <I18nProvider defaultLocale="en">
        <KillSwitchControl unverified={unverified} onToggle={onToggle}
          state={{ active: true, reason: "halt", updated_at_utc: "2026-12-19T10:00:00Z" }} />
      </I18nProvider>
    );
    const { rerender } = render(control(false));
    await user.click(screen.getByTestId("kill-switch-trigger"));
    expect(screen.getByTestId("kill-switch-confirm")).toBeEnabled();
    rerender(control(true));
    expect(screen.getByTestId("kill-switch-confirm")).toBeDisabled();
  });
});
