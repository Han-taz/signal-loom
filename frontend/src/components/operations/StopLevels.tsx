"use client";

import { SymbolLabel } from "@/components/frame/symbol-name";
import { SectionHeader } from "@/components/ui";
import { useCopy, useI18n } from "@/design-system/i18n";
import { formatAmount, percent } from "@/lib/format";
import { orderCurrency } from "@/lib/risk-reason";
import { unknownHighText, type StopRow } from "@/lib/schedule-state";

/** The price at which each stop of the rule sells, or the reason it is not known. */
export function StopLevels({ rows }: { rows: readonly StopRow[] }) {
  const t = useCopy();
  const { locale } = useI18n();
  if (rows.length === 0) return null;
  function text({ level, symbol, fraction, rule }: StopRow): { main: string; note: string; problem: boolean } {
    const money = (raw: string) => formatAmount(raw, orderCurrency(symbol), locale);
    const pct = percent(fraction, 1);
    switch (level.kind) {
      case "price": return { main: money(level.price), problem: level.reached, note: level.reached ? t("이미 닿았습니다. 다음 확인 때 팝니다.", "Already reached. It sells at the next check.") : rule === "stop_loss" ? t(`이 전략이 산 평균 가격에서 ${pct} 내린 값`, `${pct} below what this strategy paid on average`) : t(`산 뒤 고점에서 ${pct} 내린 값`, `${pct} below the high since the purchase`) };
      case "at_check": return { main: t(`${money(level.price)} 이상`, `${money(level.price)} or higher`), problem: level.reached, note: t(`확인할 때마다 산 뒤 고점을 찾아 거기서 ${pct} 내린 값과 비교합니다. 이 값은 고점이 오를수록 올라갑니다.`, `Each check finds the high since the purchase and compares with ${pct} below it, so the price rises with new highs.`) };
      case "unknown_high": return { main: t("알 수 없음", "Unknown"), problem: true, note: t(`${unknownHighText(level.reason, t)}. 산 뒤 고점을 몰라 이 손절은 쉬고, ${money(level.price)} 아래로 내려가야만 팝니다. 필요하면 직접 파세요.`, `${unknownHighText(level.reason, t)}. Without the high since the purchase this stop rests, and only sells below ${money(level.price)}. Sell it yourself if needed.`) };
      case "cannot_sell": return { main: money(level.price), problem: true, note: t("지금은 닿아도 팔지 못합니다. 이유는 위의 ‘지키는 주식’에 있습니다.", "It cannot sell now even if this is reached. “Guarded shares” above says why.") };
      case "not_held": return { main: t("보유 전", "Not held"), problem: false, note: rule === "stop_loss" ? t(`이 전략이 사면 산 평균 가격에서 ${pct} 내린 값으로 정해집니다.`, `Once this strategy buys, it is ${pct} below what it paid on average.`) : t(`이 전략이 사면 그 뒤 고점에서 ${pct} 내린 값으로 정해집니다.`, `Once bought it is ${pct} below the high after that.`) };
      case "unknown_cost": return { main: t("알 수 없음", "Unknown"), problem: true, note: t("증권사가 평균 매수가를 주지 않았습니다. 알 수 없는 동안에는 이 손절이 작동하지 않으니 직접 지켜보세요.", "The broker did not report the average cost. This stop does not work until it does, so watch the position yourself.") };
      case "unknown_account": return { main: t("알 수 없음", "Unknown"), problem: true, note: t("계좌를 읽지 못해 보유 여부를 모릅니다. 계좌가 읽히면 값이 나옵니다.", "The account could not be read, so holdings are unknown. The price appears once it is.") };
    }
  }
  return (
    <section className="space-y-2">
      <SectionHeader title={t("손절 가격", "Stop prices")} hint={t("일정이 확인할 때 비교합니다. 증권사에 미리 걸어 둔 주문이 아닙니다.", "Compared at each check. These are not orders waiting at the broker.")} />
      <ul className="divide-y divide-border rounded-lg border border-border bg-surface" data-testid="stop-levels">
        {rows.map((row) => {
          const { main, note, problem } = text(row);
          return (
            <li key={`${row.nodeId}-${row.rule}`} className="flex flex-wrap items-baseline gap-x-4 gap-y-0.5 px-3 py-2 text-sm">
              <SymbolLabel symbol={row.symbol} />
              <span className="text-muted-foreground">{row.rule === "stop_loss" ? t("손절", "Stop loss") : t("고점 대비 손절", "Trailing stop")}</span>
              <span className={`sl-tabular font-semibold ${problem ? "text-warning-text" : ""}`}>{main}</span>
              {row.last && <span className="sl-tabular text-xs text-muted-foreground">{t("현재", "now")} {formatAmount(row.last, orderCurrency(row.symbol), locale)}</span>}
              <span className={`text-xs ${problem ? "text-warning-text" : "text-muted-foreground"}`}>{note}</span>
            </li>
          );
        })}
      </ul>
    </section>
  );
}
