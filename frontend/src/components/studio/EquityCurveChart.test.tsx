import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it } from "vitest";
import { EquityCurveChart } from "@/components/studio/EquityCurveChart";
import { I18nProvider } from "@/design-system/i18n";

afterEach(cleanup);

it("keeps exact extrema and inspection values beyond safe integer precision in both views", () => {
  const points = ["9007199254740993.01001", "9007199254740993.01000"].map((equity, index) => ({
    timestamp_utc: `2026-11-0${index + 1}T06:00:00Z`, equity_usd: equity, equity_krw: "1",
    cash_usd: "0", cash_krw: "0", drawdown_krw_pct: "0", drawdown_usd_pct: index ? "0.00001200" : "0",
  }));
  render(<I18nProvider><EquityCurveChart points={points} currency="USD" /></I18nProvider>);
  expect(screen.getByTestId("curve-min")).toHaveTextContent("9,007,199,254,740,993.01000");
  expect(screen.getByTestId("curve-max")).toHaveTextContent("9,007,199,254,740,993.01001");
  fireEvent.mouseEnter(screen.getByTestId("curve-point-1"));
  expect(screen.getByRole("tooltip")).toHaveTextContent("2026-11-02");
  expect(screen.getByRole("tooltip")).toHaveTextContent("9,007,199,254,740,993.01000");
  fireEvent.click(screen.getByText("낙폭"));
  expect(screen.getByTestId("curve-max")).toHaveTextContent("0.00001200%");
});
