import { describe, expect, it } from "vitest";

import { AccountSnapshotSchema, QuoteSchema } from "@/lib/schemas";
import { atNewestPrices, newestQuote, withQuote, type PriceBook } from "@/lib/trading/price-book";
import { ACCOUNT, NOW } from "@/test/fake-server";

const account = AccountSnapshotSchema.parse(ACCOUNT);
const samsung = { exchange: "KRX", ticker: "005930" } as const;
const quote = (last_price: string, as_of_utc: string) => QuoteSchema.parse({ symbol: samsung, last_price, currency: "KRW", volume: 1, as_of_utc });
const later = "2026-12-18T01:00:30Z";
const earlier = "2026-12-18T00:59:30Z";
const resource = { kind: "ready", data: account, loadedAt: 0 } as const;
const held = (book: PriceBook) => {
  const priced = atNewestPrices(resource, book);
  return priced.kind === "ready" ? priced.data.positions.find(({ symbol }) => symbol.ticker === "005930")!.last_price : null;
};

describe("one price per stock on a page", () => {
  it.each([["a later quote", "73000", later, "73000"], ["an earlier quote", "71000", earlier, "72000"]])("lets the newest of the quote and the account win: %s", (_name, price, at, expected) => {
    const book = withQuote(new Map(), quote(price, at));
    expect(held(book)).toBe(expected);
    expect(newestQuote(samsung, account, book)?.price).toBe(expected);
  });

  it("keeps the newest quote when answers arrive out of order", () => {
    expect(withQuote(withQuote(new Map(), quote("73000", later)), quote("71000", NOW)).get("KRX:005930")?.last_price).toBe("73000");
  });
});
