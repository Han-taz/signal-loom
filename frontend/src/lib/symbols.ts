import { SymbolSchema, type SymbolId } from "@/lib/schemas";

export function symbolKey(symbol: SymbolId): string {
  return `${symbol.exchange}:${symbol.ticker}`;
}

const PLACES: Record<Exclude<SymbolId["exchange"], "KRX">, readonly [ko: string, en: string]> = {
  NXT: ["넥스트레이드", "NXT"], NASDAQ: ["나스닥", "NASDAQ"], NYSE: ["뉴욕", "NYSE"], AMEX: ["아멕스", "AMEX"],
};

/** A stock's code for reading, such as "005930" or "AAPL 나스닥". `symbolKey` is for programs. */
export function symbolCode({ exchange, ticker }: SymbolId, locale: "ko" | "en"): string {
  return exchange === "KRX" ? ticker : `${ticker} ${PLACES[exchange][locale === "ko" ? 0 : 1]}`;
}

export function parseSymbolKey(raw: string | null | undefined): SymbolId | null {
  const [exchange, ticker, ...rest] = (raw ?? "").toUpperCase().split(":");
  if (rest.length > 0) return null;
  return SymbolSchema.safeParse({ exchange, ticker }).data ?? null;
}

export function sameSymbol(left: SymbolId | null, right: SymbolId | null): boolean {
  return left?.exchange === right?.exchange && left?.ticker === right?.ticker;
}

export function isKoreanSymbol(symbol: SymbolId): boolean {
  return symbol.exchange === "KRX" || symbol.exchange === "NXT";
}
