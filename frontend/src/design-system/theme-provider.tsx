"use client";

import { LinkProvider } from "@astryxdesign/core/Link";
import { Theme } from "@astryxdesign/core/theme";
import { neutralTheme } from "@astryxdesign/theme-neutral/built";
import Link from "next/link";
import {
  createContext,
  useCallback,
  useContext,
  useLayoutEffect,
  useMemo,
  useState,
  useSyncExternalStore,
  type ReactNode,
} from "react";

import { STORAGE_PALETTE_KEY, STORAGE_THEME_KEY } from "@/design-system/theme-script";

export type ThemeMode = "dark" | "light";
/** `system` follows the operating system until the viewer picks one. */
export type ThemeChoice = ThemeMode | "system";
export type MarketPalette = "kr" | "global";

interface ThemeContextValue {
  /** What is on screen now. */
  theme: ThemeMode;
  choice: ThemeChoice;
  marketPalette: MarketPalette;
  setTheme: (next: ThemeChoice) => void;
  setMarketPalette: (next: MarketPalette) => void;
}

const ThemeContext = createContext<ThemeContextValue | null>(null);

function readStored(key: string): string | null {
  try {
    return window.localStorage.getItem(key);
  } catch {
    return null;
  }
}

function store(key: string, value: string): void {
  try {
    window.localStorage.setItem(key, value);
  } catch {
    // Storage unavailable: the choice lasts until the page closes.
  }
}

const DARK = "(prefers-color-scheme: dark)";

function subscribeSystem(notify: () => void): () => void {
  const media = window.matchMedia?.(DARK);
  media?.addEventListener("change", notify);
  return () => media?.removeEventListener("change", notify);
}

const systemIsDark = () => window.matchMedia?.(DARK).matches ?? false;

export function ThemeProvider({ children }: { children: ReactNode }) {
  const [choice, setChoice] = useState<ThemeChoice>("system");
  const [marketPalette, setPalette] = useState<MarketPalette>("kr");
  const systemDark = useSyncExternalStore(subscribeSystem, systemIsDark, () => false);
  const theme: ThemeMode = choice === "system" ? (systemDark ? "dark" : "light") : choice;

  useLayoutEffect(() => {
    const saved = readStored(STORAGE_THEME_KEY);
    if (saved === "light" || saved === "dark") setChoice(saved);
    if (readStored(STORAGE_PALETTE_KEY) === "global") setPalette("global");
  }, []);
  useLayoutEffect(() => {
    document.documentElement.dataset.theme = theme;
    document.documentElement.dataset.marketPalette = marketPalette;
  }, [marketPalette, theme]);

  const setTheme = useCallback((next: ThemeChoice) => {
    setChoice(next);
    store(STORAGE_THEME_KEY, next);
  }, []);
  const setMarketPalette = useCallback((next: MarketPalette) => {
    setPalette(next);
    store(STORAGE_PALETTE_KEY, next);
  }, []);

  const value = useMemo<ThemeContextValue>(
    () => ({ theme, choice, marketPalette, setTheme, setMarketPalette }),
    [choice, marketPalette, setMarketPalette, setTheme, theme],
  );

  return (
    <ThemeContext.Provider value={value}>
      <Theme theme={neutralTheme} mode={theme}>
        <LinkProvider component={Link}>{children}</LinkProvider>
      </Theme>
    </ThemeContext.Provider>
  );
}

export function useSignalLoomTheme(): ThemeContextValue {
  const ctx = useContext(ThemeContext);
  if (ctx === null) {
    throw new Error("useSignalLoomTheme must be used inside ThemeProvider");
  }
  return ctx;
}
