import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { SymbolSearchBox } from "@/components/SymbolSearchBox";
import { I18nProvider } from "@/design-system/i18n";
import { SignalLoomApiClient } from "@/lib/api";

afterEach(cleanup);

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });
}

describe("SymbolSearchBox natural-language stock search", () => {
  it("searches catalog on typing and falls back to AI natural-language search when catalog is empty", async () => {
    const user = userEvent.setup();
    const seenUrls: string[] = [];
    const onSelect = vi.fn();

    const client = new SignalLoomApiClient("http://test", async (input) => {
      const url = String(input);
      seenUrls.push(url);
      if (url.includes("use_ai=true")) {
        return jsonResponse({
          query: "유튜브 운영하는 회사",
          ai_used: true,
          items: [
            {
              symbol: { exchange: "NASDAQ", ticker: "GOOGL" },
              name_ko: "알파벳 A (구글)",
              name_en: "Alphabet Inc. Class A",
              sector_ko: "빅테크 · AI",
              sector_en: "Big Tech",
              asset_type: "stock",
              source: "ai",
              reason: "유튜브 운영 모회사",
            },
          ],
        });
      }
      if (url.includes("q=%EC%9C%A0%ED%8A%9C%EB%B8%8C")) {
        return jsonResponse({ query: "유튜브 운영하는 회사", ai_used: false, items: [] });
      }
      return jsonResponse({
        query: "",
        ai_used: false,
        items: [
          {
            symbol: { exchange: "NASDAQ", ticker: "NVDA" },
            name_ko: "엔비디아",
            name_en: "NVIDIA",
            sector_ko: "AI · 반도체",
            sector_en: "AI & Semis",
            asset_type: "stock",
            source: "catalog",
            reason: "",
          },
        ],
      });
    });

    render(
      <I18nProvider>
        <SymbolSearchBox client={client} onSelect={onSelect} />
      </I18nProvider>,
    );

    const input = screen.getByTestId("symbol-search-input");
    await user.click(input);
    expect(await screen.findByTestId("symbol-option-NVDA")).toHaveTextContent("엔비디아");

    await user.type(input, "유튜브 운영하는 회사");
    const googlOption = await screen.findByTestId("symbol-option-GOOGL");
    expect(googlOption).toHaveTextContent("알파벳 A (구글)");
    expect(googlOption).toHaveTextContent("AI 추천");
    expect(googlOption).toHaveTextContent("유튜브 운영 모회사");
    expect(seenUrls.some((u) => u.includes("use_ai=true"))).toBe(true);

    await user.click(googlOption);
    await waitFor(() => expect(onSelect).toHaveBeenCalledTimes(1));
    expect(onSelect.mock.calls[0]![0].symbol).toEqual({
      exchange: "NASDAQ",
      ticker: "GOOGL",
    });
  });
});
