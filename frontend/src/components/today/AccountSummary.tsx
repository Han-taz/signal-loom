"use client";

import { useState } from "react";

import { TabStrip } from "@/components/frame/TabStrip";
import { useTrading } from "@/components/frame/trading";
import { drawdown } from "@/components/today/attention";
import { EquityHistory } from "@/components/today/EquityHistory";
import { ResourceView, Stat, type StatValue } from "@/components/ui";
import { useCopy, useI18n } from "@/design-system/i18n";
import { getAccountHistory, type AccountHistory } from "@/lib/account-history";
import { changeFraction, decimalSign, formatAmount, percent, signedAmount, signedPercent, subtractDecimal } from "@/lib/format";
import type { AccountSnapshot, Balance, Currency } from "@/lib/schemas";
import { resourceData, usePolledResource, type Resource } from "@/lib/trading/resource";

const loadHistory = {
  KRW: (signal: AbortSignal) => getAccountHistory("KRW", signal),
  USD: (signal: AbortSignal) => getAccountHistory("USD", signal),
};

/** `drawdownCap` is null while the limits are unknown. */
export function AccountSummary({ drawdownCap }: { drawdownCap: string | null }) {
  const { account, refreshBook } = useTrading();
  const t = useCopy();
  const [currency, setCurrency] = useState<Currency>("KRW");
  const histories = { KRW: usePolledResource(loadHistory.KRW, 300_000), USD: usePolledResource(loadHistory.USD, 300_000) };
  const history = histories[currency];

  return (
    <section aria-label={t("계좌", "Account")} className="grid rounded-lg border border-border bg-surface @4xl:grid-cols-[minmax(0,5fr)_minmax(0,4fr)]">
      <div className="min-w-0 divide-y divide-border">
        <ResourceView resource={account} label={t("계좌", "account")} onRetry={() => void refreshBook()}>
          {(data) => <>
            <CurrencyRow currency="KRW" account={data} history={histories.KRW.resource} drawdownCap={drawdownCap} />
            <CurrencyRow currency="USD" account={data} history={histories.USD.resource} drawdownCap={drawdownCap} />
          </>}
        </ResourceView>
      </div>
      <div className="min-w-0 border-border p-3 pt-0 max-@4xl:border-t @4xl:border-l">
        <div className="mb-2 flex h-8 items-stretch justify-between">
          <h2 className="self-center text-sm font-semibold">{t("자산 기록", "Equity history")}</h2>
          <TabStrip idPrefix="history" label={t("통화", "Currency")} active={currency} onSelect={setCurrency}
            tabs={[{ id: "KRW", label: t("원화", "KRW") }, { id: "USD", label: t("달러", "USD") }]} />
        </div>
        <div role="tabpanel" id={`history-panel-${currency}`} aria-labelledby={`history-tab-${currency}`}>
          <ResourceView resource={history.resource} label={t("자산 기록", "equity history")} onRetry={() => void history.refresh()}>
            {(data) => <EquityHistory key={currency} history={data} />}
          </ResourceView>
        </div>
      </div>
    </section>
  );
}

/**
 * Today's result while there is one. On a holiday, at a weekend and before the open the balance still
 * moves with prices from outside a session, so the last session is shown instead, with its date.
 */
function DayResult({ balance, history }: { balance: Balance; history: Resource<AccountHistory> }) {
  const { locale } = useI18n();
  const t = useCopy();
  const { currency } = balance;
  const session = resourceData(history)?.last_session;
  const shown = (amount: string): StatValue => {
    const sign = decimalSign(amount);
    return { kind: "value", text: signedAmount(amount, currency, locale), tone: sign > 0 ? "up" : sign < 0 ? "down" : "neutral" };
  };
  const testId = `${currency.toLowerCase()}-day`;
  if (!session) {
    return <Stat testId={testId} label={t("하루 손익", "Day result")} value={{ kind: "missing", reason: history.kind === "loading" ? t("확인 중", "loading") : t("거래일 기록을 읽지 못함", "trading days not read") }} />;
  }
  // The date belongs to the exchange, so it must not pass through the browser's time zone.
  const date = new Date(`${session.date}T00:00:00Z`).toLocaleDateString(locale, { month: "numeric", day: "numeric", weekday: "short", timeZone: "UTC" });
  if (session.is_today) {
    const rate = changeFraction(balance.total_equity, subtractDecimal(balance.total_equity, balance.daily_pnl));
    // A New York session runs past midnight in Seoul, and its day is then not the owner's today.
    const here = session.date === new Date().toLocaleDateString("sv-SE");
    return <Stat testId={testId} label={here ? t("오늘 손익", "Today") : t("이번 거래일 손익", "This session")} value={shown(balance.daily_pnl)}
      note={[here ? "" : date, rate === null ? "" : signedPercent(rate)].filter(Boolean).join(" · ")} />;
  }
  return (
    <Stat testId={testId} label={t("지난 거래일 손익", "Last session")}
      value={session.change === null ? { kind: "missing", reason: t("기록 없음", "not recorded") } : shown(session.change)}
      note={<>{date}{session.change_pct !== null && ` · ${signedPercent(session.change_pct)}`}</>} />
  );
}

function CurrencyRow({ currency, account, history, drawdownCap }: { currency: Currency; account: AccountSnapshot; history: Resource<AccountHistory>; drawdownCap: string | null }) {
  const { locale } = useI18n();
  const t = useCopy();
  const balance = account.balances[currency];
  const testId = currency.toLowerCase();
  const label = currency === "KRW" ? t("원화 자산", "KRW equity") : t("달러 자산", "USD equity");
  if (!balance) {
    return (
      <div className="p-3">
        <Stat size="lg" testId={`${testId}-equity`} label={label} value={{ kind: "missing", reason: t("계좌 정보 없음", "No account data") }} />
      </div>
    );
  }
  const money = (raw: string): StatValue => ({ kind: "value", text: formatAmount(raw, currency, locale) });
  const fall = decimalSign(balance.peak_equity) > 0 ? drawdown(balance) : null;
  return (
    <div className="grid grid-cols-2 gap-x-4 gap-y-2 p-3 @xl:grid-cols-4">
      <Stat testId={`${testId}-equity`} label={label} value={money(balance.total_equity)}
        note={<>{t("", "as of ")}<time dateTime={balance.as_of_utc}>{new Date(balance.as_of_utc).toLocaleString(locale, { month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit", hourCycle: "h23" })}</time>{t(" 기준", "")}</>} />
      <DayResult balance={balance} history={history} />
      <Stat label={t("주문 가능 현금", "Cash available")} value={money(balance.cash_available)} />
      <Stat testId={`${testId}-drawdown`} label={t("최고점 대비 하락", "Fall from peak")}
        value={fall === null ? { kind: "missing", reason: t("최고점 기록 없음", "No peak recorded") } : { kind: "value", text: percent(fall, 2) }}
        note={drawdownCap ? `${t("한도", "limit")} ${percent(drawdownCap, 2)}` : t("한도 확인 안 됨", "limit unknown")} />
    </div>
  );
}
