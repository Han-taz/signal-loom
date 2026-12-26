import type { SymbolId } from "@/lib/schemas";

/** A new strategy for one symbol. `technique` is a key of `STRATEGY_TECHNIQUES`. */
export function newStrategyHref(symbol: SymbolId, technique?: string): string {
  return `/strategies/new?${new URLSearchParams({ exchange: symbol.exchange, ticker: symbol.ticker, ...(technique ? { technique } : {}) })}`;
}
