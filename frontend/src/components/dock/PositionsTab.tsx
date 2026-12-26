"use client";

import Link from "next/link";

import { byDecimal, byText, SymbolCell } from "@/components/dock/cells";
import { useTrading } from "@/components/frame/trading";
import { useWorkbench } from "@/components/frame/workbench";
import { Button, DataTable, EmptyState, ResourceView, type DataColumn } from "@/components/ui";
import { useCopy, useI18n } from "@/design-system/i18n";
import {
  changeFraction, directionClass, formatAmount, formatPrice, multiplyDecimal, signedAmount, signedPercent, subtractDecimal,
} from "@/lib/format";
import { isPartly, saleBlock } from "@/lib/ownership";
import type { Position, SymbolId } from "@/lib/schemas";
import { symbolKey } from "@/lib/symbols";
import { resourceData, type Resource } from "@/lib/trading/resource";
import type { StrategySchedule } from "@/lib/workflow-schemas";

const value = (position: Position) => multiplyDecimal(position.quantity, position.last_price);
const profit = (position: Position) => subtractDecimal(value(position), multiplyDecimal(position.quantity, position.avg_cost));
const profitRate = (position: Position) => changeFraction(position.last_price, position.avg_cost);

/** Which strategy bought how many of these shares, and how many of them it can protect. */
function Owners({ symbol, schedules }: { symbol: SymbolId; schedules: Resource<StrategySchedule[]> }) {
  const t = useCopy();
  const list = resourceData(schedules);
  if (!list) return <span className="text-muted-foreground">{schedules.kind === "error" ? t("확인 안 됨", "unknown") : "…"}</span>;
  const key = symbolKey(symbol);
  // Two schedules of one strategy share its shares.
  const owners = [...new Map(list.map((schedule) => [schedule.workflow_id, schedule])).values()].flatMap((schedule) => {
    const holding = schedule.holdings?.find((item) => item.symbol === key);
    return holding || schedule.whole_positions?.includes(key) ? [{ schedule, holding }] : [];
  });
  if (owners.length === 0) return <span className="text-muted-foreground" title={t("전략이 사지 않은 주식입니다. 어떤 전략의 손절도 지키지 않습니다.", "No strategy bought these shares, and no strategy's stop protects them.")}>{t("없음", "none")}</span>;
  return (
    <span className="inline-flex flex-col items-start leading-tight max-[759px]:items-end">
      {owners.map(({ schedule, holding }) => {
        const paused = schedule.enabled ? "" : t(" (멈춤)", " (paused)");
        const block = saleBlock(schedule, key);
        const problem = (holding !== undefined && (isPartly(holding) || holding.reason !== null)) || (block !== null && block !== "sale_waits");
        const text = !holding ? t("전부 팔 수 있음", "can sell all") : isPartly(holding) || holding.reason ? t(`${holding.bought}주 중 ${holding.guarded}주 지킴`, `${holding.guarded} of ${holding.bought} guarded`) : problem ? t(`${holding.bought}주, 지금은 안 팖`, `${holding.bought} sh, not selling now`) : t(`${holding.bought}주`, `${holding.bought} sh`);
        return (
          <Link key={schedule.schedule_id} href={`/strategies/${encodeURIComponent(schedule.workflow_id)}?tab=run`} title={`${schedule.name}${paused}`} className={`flex max-w-56 items-baseline gap-1 hover:underline @max-6xl:max-w-28 @max-6xl:flex-col @max-6xl:gap-0 max-[759px]:items-end ${problem ? "text-warning-text" : ""}`}>
            <span className="shrink-0 whitespace-nowrap">{text}</span><span className="max-w-full truncate text-xs text-muted-foreground">{schedule.name}{paused}</span>
          </Link>
        );
      })}
    </span>
  );
}

export function PositionsTab() {
  const { account, schedules, refreshBook } = useTrading();
  const { openTicket } = useWorkbench();
  const { locale } = useI18n();
  const t = useCopy();
  const columns: DataColumn<Position>[] = [
    { id: "symbol", title: true, header: t("종목", "Symbol"), cell: ({ symbol }) => <SymbolCell symbol={symbol} />, compare: byText(({ symbol }) => symbolKey(symbol)) },
    { id: "quantity", header: t("수량", "Qty"), align: "end", cell: ({ quantity }) => quantity, compare: byDecimal(({ quantity }) => quantity) },
    { id: "strategy", header: t("전략이 산 것", "Bought by"), cell: ({ symbol }) => <Owners symbol={symbol} schedules={schedules} /> },
    // Won and dollar prices have no common order without an exchange rate, so prices do not sort.
    { id: "cost", header: t("평균단가", "Avg cost"), align: "end", cell: (row) => formatPrice(row.avg_cost, row.currency) },
    { id: "last", header: t("현재가", "Last"), align: "end", cell: (row) => formatPrice(row.last_price, row.currency) },
    { id: "value", header: t("평가금액", "Value"), align: "end", cell: (row) => formatAmount(value(row), row.currency, locale) },
    { id: "profit", header: t("평가손익", "P&L"), align: "end", cell: (row) => (
      <span className={directionClass(profit(row))}>{signedAmount(profit(row), row.currency, locale)}</span>
    ) },
    { id: "rate", header: t("수익률", "Return"), align: "end", compare: byDecimal(profitRate), cell: (row) => {
      const rate = profitRate(row);
      return <span className={directionClass(rate)}>{rate === null ? "—" : signedPercent(rate)}</span>;
    } },
    { id: "actions", header: t("동작", "Actions"), align: "end", actions: true, cell: (row) => (
      <Button size="sm" variant="outline" onClick={() => openTicket({ symbol: row.symbol, side: "sell" })}>{t("매도", "Sell")}</Button>
    ) },
  ];
  return (
    <div className="@container"><ResourceView resource={account} label={t("보유 종목", "positions")} onRetry={() => void refreshBook()}>
      {({ positions }) => (
        <DataTable label={t("보유 종목", "Positions")} rows={positions} columns={columns} rowKey={({ symbol }) => symbolKey(symbol)}
          empty={<EmptyState title={t("보유한 종목이 없습니다", "No positions")} detail={t("주문이 체결되면 여기에 나옵니다.", "Filled orders appear here.")} />} />
      )}
    </ResourceView></div>
  );
}
