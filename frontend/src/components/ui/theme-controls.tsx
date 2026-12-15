"use client";

import { Button } from "@astryxdesign/core/Button";
import { Moon, Sun } from "lucide-react";

import { useI18n } from "@/design-system/i18n";
import { useSignalLoomTheme } from "@/design-system/theme-provider";

export function ThemeControls() {
  const { theme, marketPalette, toggleTheme, toggleMarketPalette } = useSignalLoomTheme();
  const { locale, messages: { controls, workspace }, toggleLocale } = useI18n();
  return (
    <div role="group" aria-label={workspace.appearance} className="flex items-center gap-0.5">
      <Button variant="ghost" size="sm" label={controls.localeToggleAria}
        onClick={toggleLocale} data-testid="locale-toggle">
        {locale.toUpperCase()}
      </Button>
      <Button variant="ghost" size="sm" label={controls.paletteToggleAria}
        icon={<span className="flex gap-0.5"><span className="size-2 rounded-full bg-profit" /><span className="size-2 rounded-full bg-loss" /></span>}
        onClick={toggleMarketPalette} data-testid="market-palette-toggle">
        {marketPalette === "kr" ? "KR" : "Global"}
      </Button>
      <Button variant="ghost" size="sm" isIconOnly label={controls.themeToggleAria}
        icon={theme === "dark" ? <Sun size={17} /> : <Moon size={17} />}
        onClick={toggleTheme} data-testid="theme-toggle" />
    </div>
  );
}
