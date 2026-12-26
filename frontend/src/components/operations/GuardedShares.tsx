"use client";

import { useState } from "react";

import { SymbolLabel } from "@/components/frame/symbol-name";
import { OwnSharesDialog } from "@/components/ownership/OwnSharesDialog";
import { Button, SectionHeader, StateBadge } from "@/components/ui";
import { useCopy } from "@/design-system/i18n";
import { decimalSign } from "@/lib/format";
import { guardedByOthers, sharesOf, type StockShares } from "@/lib/ownership";
import type { AccountSnapshot, SymbolId } from "@/lib/schemas";
import { symbolKey } from "@/lib/symbols";
import type { ExecutionPolicy, StrategySchedule } from "@/lib/workflow-schemas";

interface GuardedSharesProps {
  schedule: StrategySchedule;
  /** Of every strategy, to know which shares belong to another one. */
  schedules: readonly StrategySchedule[];
  /** The stocks of the saved rule. */
  traded: readonly SymbolId[];
  policy: ExecutionPolicy;
  hasStop: boolean;
  account: AccountSnapshot | null;
  accountLoading: boolean;
  onChanged: () => Promise<void>;
}

/** Per stock: what the strategy may sell, what is in doubt, and what it leaves alone. */
export function GuardedShares({ schedule, schedules, traded, policy, hasStop, account, accountLoading, onChanged }: GuardedSharesProps) {
  const t = useCopy();
  const [askedKey, setAskedKey] = useState<string | null>(null);
  const [done, setDone] = useState<string | null>(null);
  const stocks = sharesOf(schedule, traded, account);
  const asked = stocks.find(({ symbol }) => symbolKey(symbol) === askedKey);
  const sells = schedule.enabled && policy !== "DRY_RUN";
  // Shares that count as guarded are still not sold in these states.
  const limits = !schedule.enabled ? t("전략이 멈춰 있어 지금은 아무것도 지키지 않습니다.", "It is paused, so it guards nothing now.")
    : policy === "DRY_RUN" ? t("알림만 하는 전략이라 실제로 팔지 않습니다.", "It only reports, so it sells nothing.")
      : [policy === "APPROVAL_REQUIRED" && t("팔 때마다 30분 안에 승인해야 합니다.", "Each sale needs your approval within 30 minutes."),
        !hasStop && t("손절이 없는 규칙이라, 가격이 떨어진 것만으로는 팔지 않습니다.", "The rule has no stop, so a falling price alone sells nothing.")].filter(Boolean).join(" ");
  return (
    <section className="space-y-2" data-testid="guarded-shares">
      <SectionHeader title={t("지키는 주식", "Guarded shares")} hint={t("전략이 확인할 때 조건에 닿아 있으면 파는 수입니다. 파는 가격과 체결은 보장하지 않습니다.", "What a check sells when a condition is met. Neither the price nor the fill is guaranteed.")} />
      {limits && <p className="text-xs text-warning-text">{limits}</p>}
      {done && <p role="status" className="text-xs">{done}</p>}
      {!account && !accountLoading && <p className="text-xs text-warning-text">{t("계좌를 읽지 못해 계좌에 몇 주가 있는지는 모릅니다. 아래는 전략의 기록입니다.", "The account could not be read. Below is what the strategy recorded.")}</p>}
      {stocks.length === 0 ? (
        <p className="rounded-lg border border-border bg-surface px-3 py-3 text-sm text-muted-foreground">{accountLoading ? t("계좌를 읽는 중입니다.", "Reading the account.") : t("이 전략이 산 주식이 아직 없습니다. 사면 몇 주를 지키는지 여기에 나옵니다.", "This strategy has bought nothing yet. What it guards appears here once it has.")}</p>
      ) : (
        <ul className="divide-y divide-border rounded-lg border border-border bg-surface">
          {stocks.map((stock) => <StockRow key={symbolKey(stock.symbol)} stock={stock} onState={() => { setDone(null); setAskedKey(symbolKey(stock.symbol)); }} />)}
        </ul>
      )}
      {asked && <OwnSharesDialog workflowId={schedule.workflow_id} strategyName={schedule.name} stock={asked} others={guardedByOthers(schedules, schedule.workflow_id, asked.symbol)} sells={sells} onClose={() => setAskedKey(null)} onRefresh={onChanged}
        onDone={(shares) => { setDone(t(`${shares}주로 기록했습니다. 이제 이 수까지 팔 수 있습니다.`, `Recorded ${shares} shares. The strategy may now sell up to that.`)); }} />}
    </section>
  );
}

function StockRow({ stock, onState }: { stock: StockShares; onState: () => void }) {
  const t = useCopy();
  const { symbol, scope, held, bought, guarded, disputed, rest, reason, block } = stock;
  const sh = (value: string) => t(`${value}주`, `${value} sh`);
  const some = (value: string | null): value is string => value !== null && decimalSign(value) > 0;
  const none = decimalSign(guarded) === 0;
  const badge = block === "sale_given_up" || block === "sale_withheld" ? <StateBadge tone="problem">{t("지금은 안 팖", "Not selling now")}</StateBadge>
    : scope === "all" ? <StateBadge tone="ok">{t("계좌 전부", "Whole position")}</StateBadge>
    : reason === "account_changed" ? <StateBadge tone="problem">{t("확인하는 중", "Being checked")}</StateBadge>
      : decimalSign(bought) === 0 ? <StateBadge tone="off">{t("산 주식 없음", "Bought none")}</StateBadge>
        : some(disputed) ? <StateBadge tone="problem">{none ? t("못 지킴", "Not guarded") : t("일부만 지킴", "Partly guarded")}</StateBadge>
          : <StateBadge tone="ok">{t("산 만큼 지킴", "All it bought")}</StateBadge>;
  const facts: [string, string | null, string][] = [
    [t("지킴", "Guarded"), guarded, "bg-accent"],
    ...(some(disputed) ? [[t("알 수 없음", "In doubt"), disputed, "bg-warning-border"] as [string, string, string]] : []),
    ...(some(rest) ? [[t("안 지킴", "Not guarded"), rest, "bg-border-strong"] as [string, string, string]] : []),
  ];
  return (
    <li className="space-y-1.5 px-3 py-2.5 text-sm" data-testid={`shares-${symbol.ticker}`}>
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
        <SymbolLabel symbol={symbol} />{badge}
        <span className="sl-tabular text-xs text-muted-foreground">{held === null ? t("계좌 수량 확인 안 됨", "account unknown") : t(`계좌에 ${sh(held)}`, `${sh(held)} in the account`)}{scope === "own" && decimalSign(bought) > 0 && ` · ${t(`전략이 산 것 ${sh(bought)}`, `${sh(bought)} bought by it`)}`}</span>
        {scope === "own" && decimalSign(bought) > 0 && reason !== "account_changed" && <Button size="sm" variant={some(disputed) ? "outline" : "ghost"} className="ml-auto" onClick={onState}>{t("내 주식 수 알려주기", "State my shares")}</Button>}
      </div>
      {facts.some(([, value]) => some(value)) && (
        <div className="flex h-2 gap-0.5 overflow-hidden rounded-full" aria-hidden>
          {facts.map(([label, value, color]) => some(value) && <span key={label} className={color} style={{ flexGrow: value }} />)}
        </div>
      )}
      <p className="flex flex-wrap gap-x-4 gap-y-0.5 text-xs">
        {facts.map(([label, value, color]) => <span key={label} className="inline-flex items-center gap-1.5"><span aria-hidden className={`size-2 rounded-full ${color}`} />{label} <strong className="sl-tabular font-semibold">{sh(value ?? "?")}</strong></span>)}
      </p>
      <p className="text-xs text-muted-foreground">
        {scope === "all" ? t("‘이 전략이 산 주식만 판다’가 꺼져 있어, 직접 산 주식까지 모두 팔 수 있습니다.", "“Sell only shares this strategy bought” is off, so it can sell every share, also those you bought.")
          : reason === "account_changed" ? <span className="text-warning-text">{t("계좌의 주식 수가 바뀌었는데 증권사 주문 목록에 아직 이유가 없습니다. 이유를 알 때까지 팔지 않습니다. 보통 몇 초, 길면 30분 남짓 걸립니다.", "The account changed and the broker's order list does not say why yet. Nothing is sold until it does, normally within seconds, at most a little over 30 minutes.")}</span>
            : some(disputed) ? <span className="text-warning-text">{t(`앱 밖에서 팔린 주식이 있거나 기록이 계좌와 맞지 않아, 이 전략의 것인지 알 수 없는 ${disputed}주는 팔지 않습니다. 몇 주가 남았는지 알려 주면 풀립니다.`, `It does not sell ${disputed} shares, because a sale outside the app may have taken them, or the records do not match the account. State how many are left to settle it.`)}</span>
              : decimalSign(bought) === 0 ? t("이 주식은 이 전략이 사지 않았으므로 팔지도 지키지도 않습니다.", "This strategy did not buy these shares, so it neither sells nor protects them.")
                : some(rest) ? t("직접 샀거나 다른 전략이나 프로그램이 산 주식은 이 전략이 팔지도 지키지도 않습니다.", "It neither sells nor protects shares that you, another strategy or another program bought.")
                  : t("계좌에 있는 이 종목은 모두 이 전략이 산 주식입니다.", "Every share of this stock in the account was bought by this strategy.")}
        {block && <span className="block font-medium text-warning-text">{{
          sale_waits: t("지금 팔려고 하지만 기다리는 중입니다. 30초마다 다시 시도합니다.", "It wants to sell now and waits. It tries again every 30 seconds."),
          sale_given_up: t("오늘 매도가 여러 번 거절되거나 앱 밖에서 취소되어 내일까지 다시 내지 않습니다. 직접 팔거나 위의 ‘지금 한 번 실행’을 누르세요.", "Its sales were refused or cancelled elsewhere too often today, so none is sent until tomorrow. Sell by hand or press “Run once now” above."),
          sale_withheld: t("앱에서 직접 취소한 매도라 그 장이 끝날 때까지 다시 내지 않습니다. 지금 팔려면 위의 ‘지금 한 번 실행’을 누르세요.", "You cancelled this sale, so it is not sent again in that session. To sell now, press “Run once now” above."),
        }[block]}</span>}
      </p>
    </li>
  );
}
