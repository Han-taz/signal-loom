import { humanizeRiskReasons } from "@/lib/risk-reason";
import type { Currency } from "@/lib/schemas";

type Locale = "ko" | "en";

const CAUSES: readonly { test: RegExp; ko: string; en: string }[] = [
  { test: /^kill_switch_active/, ko: "전체 정지 중이라 실행하지 않았습니다.", en: "Trading is halted, so it did not run." },
  { test: /^workflow_not_found/, ko: "일정에 연결된 전략이 지워졌습니다.", en: "The strategy of this schedule was deleted." },
  { test: /EGW00215|EGW00201/, ko: "증권사의 초당 호출 한도를 넘었습니다. 다음 실행 때 다시 시도합니다.", en: "The broker's rate limit was exceeded. The next run tries again." },
  { test: /node_timeout/, ko: "시세나 잔고 조회가 늦어 중단했습니다. 다음 실행 때 다시 시도합니다.", en: "A price or balance request took too long. The next run tries again." },
  { test: /node_error/, ko: "규칙을 계산하다가 오류가 나서 중단했습니다. 대개 시세를 읽지 못한 경우입니다.", en: "A rule step failed, usually because prices could not be read." },
];

/** A sentence for `last_error` of a schedule. Unknown text passes through, because it may be the only clue. */
export function explainScheduleError(raw: string, locale: Locale, currency: Currency): string {
  const known = CAUSES.find(({ test }) => test.test(raw));
  if (known) return known[locale];
  // "Rejected NASDAQ:NVDA: code:1>2; code:3>4" carries risk codes after the symbol.
  const rejected = /^Rejected [A-Z]+:[A-Z0-9.-]+: (.+)$/s.exec(raw);
  return humanizeRiskReasons(rejected?.[1] ?? raw, { locale, currency }).join(" ");
}
