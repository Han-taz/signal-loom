"use client";

import { useEffect, useMemo, useState } from "react";

import { useTrading } from "@/components/frame/trading";
import { useI18n } from "@/design-system/i18n";
import type { SymbolId } from "@/lib/schemas";
import { symbolKey } from "@/lib/symbols";

/** Names already looked up in this visit. Null means the catalog does not know the code. */
const known = new Map<string, { ko: string; en: string } | null>();

export function rememberSymbolName(symbol: SymbolId, name: { ko: string; en: string }): void {
  known.set(symbolKey(symbol), name);
}

/** Names for the stocks of a strategy. A code that is not listed keeps showing as its code. */
export function useSymbolNames(symbols: readonly SymbolId[]): ReadonlyMap<string, string> {
  const { client } = useTrading();
  const { locale } = useI18n();
  const [version, setVersion] = useState(0);
  const wanted = symbols.map(symbolKey).sort().join(",");

  useEffect(() => {
    const missing = wanted.split(",").filter((key) => key && !known.has(key));
    if (!missing.length) return;
    const controller = new AbortController();
    void Promise.all(missing.map(async (key) => {
      const [, ticker = ""] = key.split(":");
      try {
        const { items } = await client.searchSymbols(ticker, { limit: 5, signal: controller.signal });
        const item = items.find(({ symbol }) => symbolKey(symbol) === key);
        known.set(key, item ? { ko: item.name_ko, en: item.name_en } : null);
      } catch {
        // The code stays on screen, and the next visit asks again.
      }
    })).then(() => { if (!controller.signal.aborted) setVersion((count) => count + 1); });
    return () => controller.abort();
  }, [client, wanted]);

  return useMemo(() => {
    const names = new Map<string, string>();
    // `version` changes when `known`, which React cannot see, has new names.
    if (version < 0) return names;
    for (const key of wanted.split(",")) {
      const name = known.get(key);
      if (name) names.set(key, name[locale]);
    }
    return names;
  }, [locale, version, wanted]);
}
