import type { Locale } from "@/design-system/i18n";

const NAMES: Record<string, readonly [ko: string, en: string]> = {
  FOMC: ["미국 기준금리 결정 (FOMC)", "US rate decision (FOMC)"],
  CPI: ["미국 소비자물가 발표 (CPI)", "US consumer prices (CPI)"],
  NFP: ["미국 고용 발표 (비농업 고용)", "US jobs report (NFP)"],
  CUSTOM: ["직접 넣은 일정", "Your own event"],
};

/** What an economic release is called. `kind` is the server's code, in any case. */
export const macroEventName = (kind: string, locale: Locale): string => (NAMES[kind.toUpperCase()] ?? NAMES.CUSTOM!)[locale === "ko" ? 0 : 1];

/** An event of the owner's keeps its own title. The built-in ones have English titles on the server. */
export const macroEventTitle = (event: { kind: string; title: string; source: string }, locale: Locale): string =>
  event.source === "custom" ? event.title : macroEventName(event.kind, locale);
