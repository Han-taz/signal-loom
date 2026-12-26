"use client";

import { useCallback, useEffect, useState } from "react";
import { z } from "zod";

import { SymbolSchema, type SymbolId } from "@/lib/schemas";
import { sameSymbol } from "@/lib/symbols";
import { readPref, writePref } from "@/lib/viewer-prefs";

const KEY = "watchlist";
const CHANGED = "signalloom:watchlist";

/** Symbols this viewer follows, kept in this browser. The server has no watchlist. */
export function useWatchlist() {
  const [symbols, setSymbols] = useState<SymbolId[]>([]);
  useEffect(() => {
    const read = () => setSymbols(readPref(KEY, z.array(SymbolSchema)) ?? []);
    read();
    window.addEventListener(CHANGED, read);
    return () => window.removeEventListener(CHANGED, read);
  }, []);
  const has = useCallback((symbol: SymbolId) => symbols.some((item) => sameSymbol(item, symbol)), [symbols]);
  const toggle = useCallback((symbol: SymbolId) => {
    const current = readPref(KEY, z.array(SymbolSchema)) ?? [];
    const without = current.filter((item) => !sameSymbol(item, symbol));
    writePref(KEY, without.length === current.length ? [...current, symbol] : without);
    window.dispatchEvent(new Event(CHANGED));
  }, []);
  return { symbols, has, toggle };
}
