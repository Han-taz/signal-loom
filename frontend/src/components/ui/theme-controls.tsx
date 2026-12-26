"use client";

import { Select } from "@/components/ui/select";
import { useCopy, useI18n } from "@/design-system/i18n";
import { useSignalLoomTheme } from "@/design-system/theme-provider";

/** 설정 > 화면. Each choice applies at once and stays in this browser. */
export function ThemeControls() {
  const { choice, setTheme, marketPalette, setMarketPalette } = useSignalLoomTheme();
  const { locale, setLocale } = useI18n();
  const t = useCopy();
  return (
    <div className="grid max-w-lg grid-cols-[8rem_1fr] items-center gap-x-4 gap-y-3 text-sm">
      <label htmlFor="display-theme">{t("테마", "Theme")}</label>
      <Select id="display-theme" value={choice} onChange={({ target: { value } }) => setTheme(value === "light" || value === "dark" ? value : "system")}>
        <option value="system">{t("시스템 설정 따르기", "Follow the system")}</option>
        <option value="light">{t("밝게", "Light")}</option>
        <option value="dark">{t("어둡게", "Dark")}</option>
      </Select>
      <label htmlFor="display-palette">{t("등락 색", "Up and down colors")}</label>
      <div className="flex items-center gap-3">
        <Select id="display-palette" value={marketPalette} onChange={({ target: { value } }) => setMarketPalette(value === "global" ? "global" : "kr")}>
          <option value="kr">{t("상승 빨강, 하락 파랑 (한국)", "Up red, down blue (Korea)")}</option>
          <option value="global">{t("상승 초록, 하락 빨강 (해외)", "Up green, down red (global)")}</option>
        </Select>
        <span className="sl-tabular shrink-0 text-xs"><span className="text-profit">+1.20%</span> <span className="text-loss">-0.80%</span></span>
      </div>
      <label htmlFor="display-language">{t("언어", "Language")}</label>
      <Select id="display-language" value={locale} onChange={({ target: { value } }) => setLocale(value === "en" ? "en" : "ko")}>
        <option value="ko">한국어</option>
        <option value="en">English</option>
      </Select>
    </div>
  );
}
