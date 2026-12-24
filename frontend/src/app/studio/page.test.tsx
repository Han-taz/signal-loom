import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import StudioPage from "@/app/studio/page";
import { I18nProvider } from "@/design-system/i18n";
import { ThemeProvider } from "@/design-system/theme-provider";
import { STRATEGY_TECHNIQUES } from "@/lib/recipes";

beforeEach(() => {
  vi.stubGlobal("fetch", async () => new Response("[]", {
    status: 200, headers: { "content-type": "application/json" },
  }));
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

async function openStudio(search: string) {
  const page = await StudioPage({
    searchParams: Promise.resolve(Object.fromEntries(new URLSearchParams(search))),
  });
  render(<I18nProvider><ThemeProvider>{page}</ThemeProvider></I18nProvider>);
}

const technique = () => screen.getByTestId("easy-technique-select");
const symbol = () => screen.getByTestId("selected-symbol-badge");

describe("/studio links", () => {
  it.each(STRATEGY_TECHNIQUES.map(({ key }) => key))("opens a radar %s signal as that technique", async (key) => {
    await openStudio(`exchange=KRX&ticker=005930&technique=${key}`);
    expect(technique()).toHaveValue(key);
    expect(symbol()).toHaveTextContent("삼성전자 · KRX:005930");
    expect(screen.queryByTestId("studio-link-rejected")).not.toBeInTheDocument();
  });

  it("opens a US signal outside the built-in stocks on real prices", async () => {
    await openStudio("exchange=NYSE&ticker=LMT&technique=turtle_breakout");
    expect(technique()).toHaveValue("turtle_breakout");
    expect(symbol()).toHaveTextContent("NYSE:LMT");
    expect(screen.getByRole("radio", { name: "실제 KIS 일봉 (120일)" })).toBeChecked();
  });

  it("keeps the stock-only links used by the home screen", async () => {
    await openStudio("stock=MSFT");
    expect(symbol()).toHaveTextContent("NASDAQ:MSFT");
    expect(technique()).toHaveValue("sma_cross");
    expect(screen.queryByTestId("studio-link-rejected")).not.toBeInTheDocument();
  });

  it("keeps the stock but warns when the technique is unknown", async () => {
    await openStudio("exchange=NASDAQ&ticker=NVDA&technique=martingale");
    expect(symbol()).toHaveTextContent("NASDAQ:NVDA");
    expect(screen.getByTestId("studio-link-rejected")).toBeVisible();
  });

  it.each([
    "exchange=MOON&ticker=005930&technique=dip_buy",
    "exchange=NASDAQ&ticker=%3Cb%3E&technique=dip_buy",
    "ticker=NVDA&technique=dip_buy",
  ])("shows the starter rules with a warning for %s", async (search) => {
    await openStudio(search);
    expect(symbol()).toHaveTextContent("KRX:005930");
    expect(technique()).toHaveValue("sma_cross");
    expect(screen.getByTestId("studio-link-rejected")).toBeVisible();
  });

  it("opens without a warning when there is no query", async () => {
    await openStudio("");
    expect(symbol()).toHaveTextContent("KRX:005930");
    expect(screen.queryByTestId("studio-link-rejected")).not.toBeInTheDocument();
  });
});
