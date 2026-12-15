"use client";

import { LinkProvider } from "@astryxdesign/core/Link";
import { Theme } from "@astryxdesign/core/theme";
import { neutralTheme } from "@astryxdesign/theme-neutral/built";
import Link from "next/link";
import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from "react";

export type ThemeMode = "dark" | "light";
export type MarketPalette = "kr" | "global";

const STORAGE_THEME_KEY = "signalloom.theme";
const STORAGE_PALETTE_KEY = "signalloom.market_palette";

interface ThemeContextValue {
  theme: ThemeMode;
  marketPalette: MarketPalette;
  setTheme: (next: ThemeMode) => void;
  toggleTheme: () => void;
  setMarketPalette: (next: MarketPalette) => void;
  toggleMarketPalette: () => void;
}

const ThemeContext = createContext<ThemeContextValue | null>(null);

function applyDomAttributes(theme: ThemeMode, palette: MarketPalette): void {
  if (typeof document === "undefined") {
    return;
  }
  document.documentElement.dataset.theme = theme;
  document.documentElement.dataset.marketPalette = palette;
}

interface ThemeProviderProps {
  children: ReactNode;
  defaultTheme?: ThemeMode;
  defaultMarketPalette?: MarketPalette;
}

export function ThemeProvider({
  children,
  defaultTheme = "dark",
  defaultMarketPalette = "kr",
}: ThemeProviderProps) {
  const [theme, setThemeState] = useState<ThemeMode>(defaultTheme);
  const [marketPalette, setMarketPaletteState] =
    useState<MarketPalette>(defaultMarketPalette);

  useEffect(() => {
    try {
      const savedTheme = window.localStorage.getItem(STORAGE_THEME_KEY);
      const savedPalette = window.localStorage.getItem(STORAGE_PALETTE_KEY);
      const nextTheme: ThemeMode =
        savedTheme === "light" || savedTheme === "dark"
          ? savedTheme
          : defaultTheme;
      const nextPalette: MarketPalette =
        savedPalette === "global" || savedPalette === "kr"
          ? savedPalette
          : defaultMarketPalette;
      setThemeState(nextTheme);
      setMarketPaletteState(nextPalette);
      applyDomAttributes(nextTheme, nextPalette);
    } catch {
      applyDomAttributes(defaultTheme, defaultMarketPalette);
    }
  }, [defaultTheme, defaultMarketPalette]);

  const setTheme = useCallback((next: ThemeMode) => {
    setThemeState(next);
    if (typeof document !== "undefined") {
      document.documentElement.dataset.theme = next;
    }
    try {
      window.localStorage.setItem(STORAGE_THEME_KEY, next);
    } catch {
      // Storage unavailable (private browsing / test sandbox)
    }
  }, []);

  const toggleTheme = useCallback(() => {
    setTheme(theme === "dark" ? "light" : "dark");
  }, [theme, setTheme]);

  const setMarketPalette = useCallback((next: MarketPalette) => {
    setMarketPaletteState(next);
    if (typeof document !== "undefined") {
      document.documentElement.dataset.marketPalette = next;
    }
    try {
      window.localStorage.setItem(STORAGE_PALETTE_KEY, next);
    } catch {
      // Storage unavailable
    }
  }, []);

  const toggleMarketPalette = useCallback(() => {
    setMarketPalette(marketPalette === "kr" ? "global" : "kr");
  }, [marketPalette, setMarketPalette]);

  const value = useMemo<ThemeContextValue>(
    () => ({
      theme,
      marketPalette,
      setTheme,
      toggleTheme,
      setMarketPalette,
      toggleMarketPalette,
    }),
    [
      theme,
      marketPalette,
      setTheme,
      toggleTheme,
      setMarketPalette,
      toggleMarketPalette,
    ],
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
