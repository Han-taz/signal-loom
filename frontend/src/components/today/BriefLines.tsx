"use client";

import { ChevronDown, Moon, Radar } from "lucide-react";
import Link from "next/link";
import { useState, type ReactNode } from "react";

import { byText, SymbolCell, TimeCell } from "@/components/dock/cells";
import { SIGNAL_NAMES } from "@/components/discover/signal-kinds";
import { Button, DataTable, type DataColumn } from "@/components/ui";
import { useCopy, useI18n } from "@/design-system/i18n";
import { decimalSign, formatAmount, formatPrice } from "@/lib/format";
import { formatOutcomeLabel } from "@/lib/plain-receipt";
import type { RadarBriefingResponse } from "@/lib/radar-schemas";
import { DecisionOutcomeSchema } from "@/lib/receipt-schemas";
import type { Currency } from "@/lib/schemas";
import type { SleepDigestReceiptRow, SleepMorningDigest } from "@/lib/sleep-schemas";
import type { Resource } from "@/lib/trading/resource";

function Line({ icon, children, action }: { icon: ReactNode; children: ReactNode; action?: ReactNode }) {
  return (
    <div className="flex min-h-10 flex-wrap items-center gap-x-2.5 gap-y-1 px-3 py-1.5 text-sm">
      <span className="text-muted-foreground">{icon}</span>
      <p className="min-w-0 flex-1">{children}</p>
      {action}
    </div>
  );
}

const unread = "text-warning-text";

export function NightDigestLine({ digest }: { digest: Resource<SleepMorningDigest | null> }) {
  const { locale } = useI18n();
  const t = useCopy();
  const [open, setOpen] = useState(false);
  const icon = <Moon size={15} aria-hidden />;
  if (digest.kind === "loading") return null;
  if (digest.kind === "error") return <Line icon={icon}><span className={unread}>{t("간밤 야간 보호 요약을 읽지 못했습니다.", "Last night's guard summary could not be read.")}</span></Line>;
  const { data } = digest;
  if (!data) return <Line icon={icon}><span className="text-muted-foreground">{t("야간 보호 아침 요약이 아직 없습니다.", "No night guard summary yet.")}</span></Line>;

  const blocked = data.blocked_buy_count + data.macro_blackout_block_count;
  const estimates = ([["USD", data.estimated_delta_usd], ["KRW", data.estimated_delta_krw]] as const)
    .flatMap(([currency, value]) => value === null || decimalSign(value) === 0 ? [] : [estimate(value, currency)]);
  function estimate(value: string, currency: Currency): string {
    const amount = formatAmount(value.replace(/^-/, ""), currency, locale);
    return decimalSign(value) > 0 ? t(`${amount} 덜 잃음`, `${amount} less lost`) : t(`${amount} 덜 벎`, `${amount} less gained`);
  }
  const waiting = data.valuation_status === "pending_quote" || data.valuation_status === "partial";
  const columns: DataColumn<SleepDigestReceiptRow>[] = [
    { id: "time", header: t("시각", "Time"), cell: (row) => <TimeCell iso={row.decided_at_utc} />, compare: byText(({ decided_at_utc }) => decided_at_utc) },
    { id: "symbol", title: true, header: t("종목", "Symbol"), cell: ({ symbol }) => <SymbolCell symbol={symbol} /> },
    { id: "outcome", header: t("처리", "Outcome"), cell: ({ outcome }) => {
      const known = DecisionOutcomeSchema.safeParse(outcome).data;
      return known ? formatOutcomeLabel(known, locale).label : t("알 수 없음", "Unknown");
    } },
    { id: "quantity", header: t("원래 / 실행 수량", "Asked / done"), align: "end", cell: (row) => `${row.original_quantity} / ${row.executed_quantity}` },
    { id: "price", header: t("당시 / 아침 가격", "Then / morning"), align: "end", cell: (row) => row.reference_price && row.morning_price
      ? `${formatPrice(row.reference_price, row.currency)} / ${formatPrice(row.morning_price, row.currency)}` : t("시세 대기 중", "waiting for a quote") },
    { id: "estimate", header: t("막은 결과", "Effect"), align: "end", grow: true, cell: (row) => row.estimated_delta === null ? "—" : estimate(row.estimated_delta, row.currency) },
  ];
  return (
    <div data-testid="night-digest">
      <Line icon={icon} action={data.rows.length > 0 && (
        <Button size="sm" variant="ghost" aria-expanded={open} onClick={() => setOpen(!open)}>
          {t("자세히", "Details")}<ChevronDown size={14} aria-hidden className={open ? "rotate-180" : ""} />
        </Button>
      )}>
        <span className="font-medium">{t("간밤 야간 보호", "Night guard")}</span>{" "}
        <span className="text-xs text-muted-foreground">{data.kst_date}</span>{" "}
        {blocked + data.capped_buy_count === 0 ? t("막거나 줄인 매수가 없습니다.", "No buy was blocked or reduced.")
          : t(`매수 ${blocked}건을 막고 ${data.capped_buy_count}건을 줄였습니다.`, `${blocked} buys blocked, ${data.capped_buy_count} reduced.`)}
        {data.macro_blackout_block_count > 0 && t(` 그중 ${data.macro_blackout_block_count}건은 경제 발표 때문입니다.`, ` ${data.macro_blackout_block_count} of them around economic releases.`)}
        {data.protective_sell_count > 0 && t(` 매도 ${data.protective_sell_count}건은 그대로 나갔습니다.`, ` ${data.protective_sell_count} sells went through.`)}
        {estimates.length > 0 && t(` 아침 시세로 보면 ${estimates.join(", ")} (추정).`, ` By morning prices: ${estimates.join(", ")} (estimate).`)}
        {waiting && t(" 일부는 아침 시세를 기다립니다.", " Some wait for morning prices.")}
      </Line>
      {open && <div className="overflow-x-auto border-t border-border"><DataTable label={t("야간 보호가 막거나 줄인 매수", "Buys blocked or reduced")} rows={data.rows} columns={columns} rowKey={({ receipt_id }) => receipt_id} /></div>}
    </div>
  );
}

export function RadarLine({ briefing }: { briefing: Resource<RadarBriefingResponse> }) {
  const { locale } = useI18n();
  const t = useCopy();
  const icon = <Radar size={15} aria-hidden />;
  const link = <Button asChild size="sm" variant="ghost"><Link href="/discover">{t("발굴에서 보기", "Open Discover")}</Link></Button>;
  if (briefing.kind === "loading") return null;
  if (briefing.kind === "error") return <Line icon={icon} action={link}><span className={unread}>{t("시장 신호를 읽지 못했습니다.", "Market signals could not be read.")}</span></Line>;
  const { data } = briefing;
  const top = data.signals[0];
  return (
    <Line icon={icon} action={link}>
      <span className="font-medium">{t("시장 신호", "Market signals")}</span>{" "}
      {!data.scan ? <span className="text-muted-foreground">{t("아직 검색하지 않았습니다.", "Not scanned yet.")}</span> : <>
        <TimeCell iso={data.scan.completed_at_utc ?? data.scan.started_at_utc} />{" "}
        {top ? <>{t(`${data.total_signals}개. 가장 강한 신호는 `, `${data.total_signals}. Strongest: `)}{locale === "ko" ? top.name_ko : top.name_en}, {SIGNAL_NAMES[top.signal_kind][locale]}</>
          : t("조건에 맞는 종목이 없었습니다.", "No symbol met a condition.")}
      </>}
    </Line>
  );
}
