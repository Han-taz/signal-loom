"use client";

import { X } from "lucide-react";
import { useCallback, useMemo, useState } from "react";

import { EquityDrawdownChart, type EquityLine } from "@/components/chart/EquityDrawdownChart";
import { RowActions } from "@/components/discover/RowActions";
import { useRevealPanel } from "@/components/discover/use-reveal-panel";
import type { TicketRequest } from "@/components/frame/workbench";
import { Alert, Button, ResourceView, SectionHeader, Select, Stat, type StatValue } from "@/components/ui";
import { useCopy, useI18n } from "@/design-system/i18n";
import { compactDecimal, decimalSign, formatAmount } from "@/lib/format";
import { runDisclosureTimeMachine } from "@/lib/smart-money-api";
import type { DisclosureTimeMachineResult, SmartMoneyEvent } from "@/lib/smart-money-schemas";
import { tradingDate } from "@/lib/trading/market-session";
import { usePolledResource } from "@/lib/trading/resource";

const PERIODS = [30, 90, 365] as const;

/** The server sends whole percentages here: "3.20" is 3.2%. */
const signed = (raw: string) => `${decimalSign(raw) > 0 ? "+" : ""}${compactDecimal(raw)}%`;

interface FilingReplayProps { event: SmartMoneyEvent; ticket: TicketRequest; onClose: () => void }

/** What following one filing would have returned: bought at the open of the first day after it became public. */
export function FilingReplay({ event, ticket, onClose }: FilingReplayProps) {
  const { locale } = useI18n();
  const t = useCopy();
  const [days, setDays] = useState<(typeof PERIODS)[number]>(90);
  const panel = useRevealPanel(event);
  const load = useCallback((signal: AbortSignal) => runDisclosureTimeMachine(event, days, signal), [days, event]);
  const { resource, refresh } = usePolledResource(load, 0);
  const name = locale === "ko" ? event.name_ko : event.name_en;
  return (
    <section ref={panel} tabIndex={-1} aria-label={t("공시를 따라 샀다면", "Had you followed the filing")} data-testid="filing-replay" className="scroll-mt-12 border-t-2 border-border-strong outline-none">
      <div className="border-b border-border px-3 py-1">
        <SectionHeader title={t(`${name}: 공시 다음 거래일에 샀다면`, `${name}: bought the day after the filing`)}
          actions={<>
            <Select className="w-auto" aria-label={t("보유 기간", "Holding period")} value={days} onChange={({ target: { value } }) => setDays(PERIODS.find((option) => String(option) === value) ?? 90)}>
              <option value={30}>{t("30일 보유", "Hold 30 days")}</option><option value={90}>{t("90일 보유", "Hold 90 days")}</option><option value={365}>{t("1년 보유", "Hold 1 year")}</option>
            </Select>
            <RowActions ticket={ticket} chart />
            <Button size="sm" variant="ghost" aria-label={t("닫기", "Close")} onClick={onClose}><X size={15} aria-hidden /></Button>
          </>} />
      </div>
      <div className="space-y-3 p-3">
        <ResourceView resource={resource} label={t("계산 결과", "result")} onRetry={() => void refresh()}>
          {(result) => <ReplayResult event={event} result={result} />}
        </ResourceView>
      </div>
    </section>
  );
}

function ReplayResult({ event, result }: { event: SmartMoneyEvent; result: DisclosureTimeMachineResult }) {
  const { locale } = useI18n();
  const t = useCopy();
  const audit = result.audits.find(({ event_id }) => event_id === event.event_id);
  const filled = audit?.status === "filled";
  const benchmark = result.benchmark_symbol.ticker === "069500" ? "KODEX 200" : result.benchmark_symbol.ticker;
  const region = result.currency === "KRW" ? "kr" : "us";
  const lines = useMemo((): [EquityLine] => {
    // One value per exchange day. The chart refuses two points on one date.
    const byDate = new Map(result.equity_curve.map((point) => [tradingDate(region, new Date(point.timestamp_utc)), region === "kr" ? point.equity_krw : point.equity_usd]));
    return [{ id: "follow", kind: "strategy", label: t("따라 산 계좌", "Following"), points: [...byDate].map(([date, value]) => ({ date, value })) }];
  }, [region, result.equity_curve, t]);
  const value = (raw: string | null): StatValue => raw === null ? { kind: "missing", reason: t("계산할 수 없음", "Not available") }
    : { kind: "value", text: signed(raw), tone: decimalSign(raw) > 0 ? "up" : decimalSign(raw) < 0 ? "down" : "neutral" };

  return (
    <>
      <ol className="sl-tabular grid gap-x-6 gap-y-1 text-sm @3xl:grid-cols-3">
        <li><span className="text-xs text-muted-foreground">{t("실제로 산 날", "Bought by them")}</span><br />{event.trade_date}</li>
        <li><span className="text-xs text-muted-foreground">{t("공시로 알려진 날", "Made public")}</span><br />{event.filed_at_utc.slice(0, 10)}{" "}
          <span className="text-muted-foreground">{t(`${event.disclosure_lag_days}일 뒤`, `${event.disclosure_lag_days} days later`)}{result.pre_filing_drift_pct !== null && t(`, 그사이 가격 ${signed(result.pre_filing_drift_pct)}`, `, price moved ${signed(result.pre_filing_drift_pct)}`)}</span></li>
        <li><span className="text-xs text-muted-foreground">{t("내가 살 수 있던 날", "First day you could buy")}</span><br />
          {filled && audit.entry_date ? <>{audit.entry_date}{audit.entry_price && <> {t("시가", "open")} {formatAmount(audit.entry_price, result.currency, locale)}</>}</> : <span className="text-warning-text">{t("살 수 없었음", "Not possible")}</span>}</li>
      </ol>
      {!filled ? (
        <Alert tone="warning" className="text-xs">
          {audit?.status === "skipped_no_bars" ? t("공시 뒤의 일봉이 아직 없어 계산할 수 없습니다.", "There are no daily prices after the filing yet.")
            : audit?.status === "skipped_insufficient_cash" ? t("가정한 자금으로 한 주를 살 수 없었습니다.", "The assumed cash could not buy one share.")
              : t("이 거래를 재현하지 못했습니다.", "This trade could not be replayed.")}{audit?.reason && ` (${audit.reason})`}
        </Alert>
      ) : (
        <>
          {result.lag_erased_alpha && <Alert role="alert" tone="warning" className="text-xs">{t("공시가 나오기 전에 이미 오른 뒤라, 따라 산 사람에게는 이익이 남지 않았습니다.", "The price had already moved before the filing, so nothing was left for a follower.")}</Alert>}
          <div className="grid grid-cols-2 gap-3 @3xl:grid-cols-4">
            <Stat testId="replay-return" label={t("수익률", "Return")} value={value(result.strategy_return_pct)} sample={t("거래 1회", "1 trade")} />
            <Stat label={t(`같은 기간 ${benchmark}`, `${benchmark}, same period`)} value={value(result.benchmark_return_pct)} />
            <Stat label={t("차이", "Difference")} value={value(result.alpha_pct)} />
            <Stat label={t("최대 하락", "Largest fall")} value={{ kind: "value", text: `-${compactDecimal(result.max_drawdown_pct)}%` }} />
          </div>
          {lines[0].points.length > 1 && <EquityDrawdownChart label={t(`따라 산 계좌의 가치, 수익률 ${signed(result.strategy_return_pct)}`, `Value when following, return ${signed(result.strategy_return_pct)}`)} lines={lines} currency={result.currency} log={false} height={220} />}
        </>
      )}
      <p className="text-xs text-muted-foreground">{t("한 번의 거래 결과라 우연일 수 있습니다. 공시 다음 거래일 시가에 사서 정한 기간 뒤에 판 것으로 계산합니다.", "One trade can be luck. It assumes buying at the open after the filing and selling when the period ends.")}</p>
    </>
  );
}
