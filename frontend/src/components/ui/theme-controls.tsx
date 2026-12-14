"use client";

import { Moon, Sun } from "lucide-react";

import { Button } from "@/components/ui/button";
import { useSignalLoomTheme } from "@/design-system/theme-provider";

export function ThemeControls() {
  const { theme, marketPalette, toggleTheme, toggleMarketPalette } =
    useSignalLoomTheme();

  return (
    <div className="flex items-center gap-2">
      <Button
        type="button"
        variant="outline"
        size="sm"
        onClick={toggleMarketPalette}
        aria-label="Toggle market profit/loss color palette"
        data-testid="market-palette-toggle"
      >
        <span className="inline-flex items-center gap-1">
          <span className="h-2 w-2 rounded-full bg-profit" />
          <span className="h-2 w-2 rounded-full bg-loss" />
        </span>
        <span>{marketPalette === "kr" ? "KR (빨강/파랑)" : "Global (초록/빨강)"}</span>
      </Button>

      <Button
        type="button"
        variant="outline"
        size="sm"
        onClick={toggleTheme}
        aria-label="Toggle dark or light theme"
        data-testid="theme-toggle"
      >
        {theme === "dark" ? (
          <>
            <Sun className="h-3.5 w-3.5" />
            <span>Light</span>
          </>
        ) : (
          <>
            <Moon className="h-3.5 w-3.5" />
            <span>Dark</span>
          </>
        )}
      </Button>
    </div>
  );
}
