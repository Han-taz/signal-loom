"use client";

import { Languages, Moon, Sun } from "lucide-react";

import { Button } from "@/components/ui/button";
import { useI18n } from "@/design-system/i18n";
import { useSignalLoomTheme } from "@/design-system/theme-provider";

export function ThemeControls() {
  const { theme, marketPalette, toggleTheme, toggleMarketPalette } =
    useSignalLoomTheme();
  const { messages, toggleLocale } = useI18n();

  return (
    <div className="flex flex-wrap items-center gap-2">
      <Button
        type="button"
        variant="outline"
        size="sm"
        onClick={toggleLocale}
        aria-label={messages.controls.localeToggleAria}
        data-testid="locale-toggle"
      >
        <Languages className="h-3.5 w-3.5" />
        <span>{messages.controls.localeToggleLabel}</span>
      </Button>

      <Button
        type="button"
        variant="outline"
        size="sm"
        onClick={toggleMarketPalette}
        aria-label={messages.controls.paletteToggleAria}
        data-testid="market-palette-toggle"
      >
        <span className="inline-flex items-center gap-1">
          <span className="h-2 w-2 rounded-full bg-profit" />
          <span className="h-2 w-2 rounded-full bg-loss" />
        </span>
        <span>
          {marketPalette === "kr"
            ? messages.controls.paletteKr
            : messages.controls.paletteGlobal}
        </span>
      </Button>

      <Button
        type="button"
        variant="outline"
        size="sm"
        onClick={toggleTheme}
        aria-label={messages.controls.themeToggleAria}
        data-testid="theme-toggle"
      >
        {theme === "dark" ? (
          <>
            <Sun className="h-3.5 w-3.5" />
            <span>{messages.controls.themeLight}</span>
          </>
        ) : (
          <>
            <Moon className="h-3.5 w-3.5" />
            <span>{messages.controls.themeDark}</span>
          </>
        )}
      </Button>
    </div>
  );
}
