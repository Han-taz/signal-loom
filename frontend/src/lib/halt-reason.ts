import type { Locale } from "@/design-system/i18n";

/** What the app stores when the owner gives no reason. Older records hold these too. */
const WITHOUT_REASON = new Set(["operator-halt", "operator-resume"]);

/** The stored reason, or null when the owner gave none. */
export function haltReasonText(reason: string, locale: Locale): string | null {
  const text = reason.trim();
  if (text === "backtest-kill-switch") return locale === "ko" ? "모의 계산에서 정지" : "Halted by a test";
  return text === "" || WITHOUT_REASON.has(text) ? null : text;
}
