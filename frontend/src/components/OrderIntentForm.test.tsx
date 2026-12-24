import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { OrderIntentForm } from "@/components/OrderIntentForm";
import { I18nProvider } from "@/design-system/i18n";
import type { OrderIntentRequest } from "@/lib/schemas";

afterEach(cleanup);

function renderForm() {
  const onSubmit = vi.fn<(intent: OrderIntentRequest) => Promise<void>>(async () => {});
  render(
    <I18nProvider>
      <OrderIntentForm blocked={false} mode="paper" onSubmitIntent={onSubmit} />
    </I18nProvider>,
  );
  return onSubmit;
}

function fill(quantity: string, price: string) {
  fireEvent.change(screen.getByLabelText("수량"), { target: { value: quantity } });
  fireEvent.change(screen.getByLabelText("지정가"), { target: { value: price } });
}

describe("OrderIntentForm validation", () => {
  it.each([
    ["0", "200", "수량은 1주 이상이어야 해요."],
    ["-1", "200", "수량은 1주 이상이어야 해요."],
    ["abc", "200", "수량은 숫자로만 입력해 주세요."],
    ["", "200", "수량을 입력해 주세요."],
    ["1.5", "200", "수량은 1주 단위로만 주문할 수 있어요."],
    ["1", "", "지정가를 입력하거나 현재가를 불러와 주세요."],
    ["1", "0", "지정가는 0보다 커야 해요."],
    ["1", "-5", "지정가는 0보다 커야 해요."],
    ["1", "1,000", "지정가는 쉼표 없이 숫자로만 입력해 주세요."],
  ])("blocks quantity %j at price %j and names the field", (quantity, price, message) => {
    const onSubmit = renderForm();
    fill(quantity, price);
    expect(screen.getAllByText(message)[0]).toBeInTheDocument();
    const submit = screen.getByTestId("submit-order-intent");
    expect(submit).toBeDisabled();
    fireEvent.submit(submit.closest("form")!);
    expect(onSubmit).not.toHaveBeenCalled();
  });

  it("submits a whole-share quantity at a positive price", async () => {
    const onSubmit = renderForm();
    fill("3", "200.25");
    fireEvent.click(screen.getByTestId("submit-order-intent"));
    await waitFor(() => expect(onSubmit).toHaveBeenCalledTimes(1));
    expect(onSubmit.mock.calls[0]?.[0]).toMatchObject({
      quantity: "3",
      spec: { kind: "limit", limit_price: "200.25" },
    });
  });
});
