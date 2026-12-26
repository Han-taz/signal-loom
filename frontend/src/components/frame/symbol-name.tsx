"use client";

import { useEffect, useState } from "react";

import { useTrading } from "@/components/frame/trading";
import { useI18n } from "@/design-system/i18n";
import type { SignalLoomApiClient } from "@/lib/api";
import type { SymbolId } from "@/lib/schemas";
import { sameSymbol, symbolCode, symbolKey } from "@/lib/symbols";

interface SymbolNames { ko: string; en: string }

const caches = new WeakMap<SignalLoomApiClient, Map<string, Promise<SymbolNames | null>>>();

function lookup(client: SignalLoomApiClient, symbol: SymbolId): Promise<SymbolNames | null> {
  const cache = caches.get(client) ?? new Map<string, Promise<SymbolNames | null>>();
  caches.set(client, cache);
  const key = symbolKey(symbol);
  const known = cache.get(key);
  if (known) return known;
  const request = client.searchSymbols(symbol.ticker, { limit: 10 }).then(
    ({ items }) => {
      const match = items.find((item) => sameSymbol(item.symbol, symbol));
      return match ? { ko: match.name_ko, en: match.name_en } : null;
    },
    () => {
      cache.delete(key);
      return null;
    },
  );
  cache.set(key, request);
  return request;
}

/** Company name from the server's catalog, or null while unknown. Never guesses. */
export function useSymbolName(symbol: SymbolId): string | null {
  const { client } = useTrading();
  const { locale } = useI18n();
  const key = symbolKey(symbol);
  const [found, setFound] = useState<{ key: string; names: SymbolNames } | null>(null);
  const { exchange, ticker } = symbol;
  useEffect(() => {
    let active = true;
    void lookup(client, { exchange, ticker }).then((names) => {
      if (active && names) setFound({ key: symbolKey({ exchange, ticker }), names });
    });
    return () => { active = false; };
  }, [client, exchange, ticker]);
  return found?.key === key ? found.names[locale] : null;
}

/** Name and code on one line. Falls back to the code alone. */
export function SymbolLabel({ symbol }: { symbol: SymbolId }) {
  const name = useSymbolName(symbol);
  const { locale } = useI18n();
  return (
    <span className="inline-flex max-w-52 items-baseline gap-1.5" title={name ? `${name} ${symbolCode(symbol, locale)}` : symbolCode(symbol, locale)}>
      <span className="truncate font-medium text-foreground">{name ?? symbol.ticker}</span>
      {name && <span className="sl-tabular shrink-0 text-xs text-muted-foreground">{symbol.ticker}</span>}
    </span>
  );
}
