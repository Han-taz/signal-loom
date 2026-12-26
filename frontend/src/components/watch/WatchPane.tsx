"use client";

import { ChartCandlestick, Sparkles, Star, X } from "lucide-react";
import Link from "next/link";
import { useCallback, useEffect, useState, type ReactNode } from "react";

import { SymbolSearch } from "@/components/frame/SymbolSearch";
import { SymbolLabel, useSymbolName } from "@/components/frame/symbol-name";
import { useTrading } from "@/components/frame/trading";
import { useWorkbench } from "@/components/frame/workbench";
import { Button, EmptyState, ResourceView, SectionHeader } from "@/components/ui";
import { useWatchlist } from "@/components/watch/use-watchlist";
import { useCopy, useI18n } from "@/design-system/i18n";
import {
  changeFraction, directionClass, formatAmount, formatPrice, multiplyDecimal, signedPercent,
} from "@/lib/format";
import { orderCurrency } from "@/lib/risk-reason";
import type { SymbolId } from "@/lib/schemas";
import { sameSymbol, symbolCode, symbolKey } from "@/lib/symbols";
import { resourceData, usePolledResource } from "@/lib/trading/resource";
import type { WorkflowGraph } from "@/lib/workflow-schemas";

/** The broker allows about one call a second, so watched symbols share one slow, serial queue. */
const QUOTE_ROUND_MS = 60_000;
const NO_SYMBOLS: readonly SymbolId[] = [];

/** Keeps the quotes of these symbols fresh. Returns those whose newest read failed. */
function useQuotes(symbols: readonly SymbolId[]): ReadonlySet<string> {
  const { getQuote } = useTrading();
  const [failed, setFailed] = useState<ReadonlySet<string>>(new Set());
  useEffect(() => {
    const controller = new AbortController();
    let timer: number | undefined;
    async function round() {
      for (const symbol of symbols) {
        if (controller.signal.aborted || document.hidden) break;
        const ok = await getQuote(symbol, controller.signal).then(() => true, () => false);
        if (controller.signal.aborted) return;
        setFailed((current) => {
          const next = new Set(current);
          if (ok) next.delete(symbolKey(symbol)); else next.add(symbolKey(symbol));
          return next;
        });
      }
      timer = window.setTimeout(() => void round(), QUOTE_ROUND_MS);
    }
    void round();
    return () => {
      controller.abort();
      window.clearTimeout(timer);
    };
  }, [getQuote, symbols]);
  return failed;
}

function usesSymbol(graph: WorkflowGraph, symbol: SymbolId): boolean {
  const text = JSON.stringify(graph.nodes.map(({ config }) => config));
  return text.includes(`"${symbolKey(symbol)}"`)
    || (text.includes(`"ticker":"${symbol.ticker}"`) && text.includes(`"exchange":"${symbol.exchange}"`));
}

/** `active` stops quote calls while another pane tab is in front. */
export function WatchPane({ active }: { active: boolean }) {
  const { account, client, priceOf } = useTrading();
  const { askAgent, symbol, setSymbol, openChart, openTicket } = useWorkbench();
  const { locale } = useI18n();
  const t = useCopy();
  const watch = useWatchlist();
  const failed = useQuotes(active ? watch.symbols : NO_SYMBOLS);
  const positions = resourceData(account)?.positions ?? [];
  const held = positions.find((position) => sameSymbol(position.symbol, symbol));
  const name = useSymbolName(symbol);

  const loadWorkflows = useCallback((signal: AbortSignal) => client.listWorkflows(signal), [client]);
  const workflows = usePolledResource(loadWorkflows, 0);

  const row = (item: SymbolId, price: ReactNode, removable: boolean) => (
    <li key={symbolKey(item)} className={`flex h-8 items-center gap-1 pl-3 ${removable ? "pr-1" : "pr-3"} aria-selected:bg-surface-muted hover:bg-surface-elevated max-[759px]:h-11`}
      aria-selected={sameSymbol(item, symbol)}>
      <button type="button" className="flex min-w-0 flex-1 items-center justify-between gap-2 text-left text-sm" onClick={() => setSymbol(item)}>
        <SymbolLabel symbol={item} />
        <span className="sl-tabular shrink-0 text-[13px]">{price}</span>
      </button>
      {removable && (
        <button type="button" onClick={() => watch.toggle(item)} aria-label={t(`${item.ticker} 관심 해제`, `Stop watching ${item.ticker}`)}
          className="grid size-6 place-items-center rounded-sm text-muted-foreground hover:text-foreground">
          <X size={13} aria-hidden />
        </button>
      )}
    </li>
  );

  return (
    <div className="flex h-full min-h-0 flex-col">
      <div className="min-h-0 flex-1 overflow-y-auto">
        <div className="p-3 pb-2">
          <SymbolSearch label={t("관심 종목 추가", "Add to watchlist")} placeholder={t("관심 종목 추가", "Add a symbol")}
            onSelect={(item) => { if (!watch.has(item)) watch.toggle(item); setSymbol(item); }} />
        </div>
        <div className="px-3"><SectionHeader level={3} title={t("관심", "Watching")} count={watch.symbols.length} /></div>
        {watch.symbols.length === 0 ? (
          <EmptyState title={t("관심 종목이 없습니다", "Nothing on the list")} detail={t("위에서 찾아 추가하세요. 이 브라우저에만 저장됩니다.", "Search above to add one. Kept in this browser only.")} />
        ) : (
          <ul role="listbox" aria-label={t("관심 종목", "Watched symbols")}>
            {watch.symbols.map((item) => {
              const quote = priceOf(item);
              const old = failed.has(symbolKey(item));
              return row(item, quote ? (
                <span className={old ? "text-warning-text" : undefined} title={`${old ? t("새로 읽지 못했습니다. ", "Could not refresh. ") : ""}${t("시세를 읽은 시각", "Price read at")} ${new Date(quote.asOf).toLocaleString(locale)}`}>{formatPrice(quote.price, orderCurrency(item))}</span>
              ) : old ? <span className="text-warning-text">{t("시세 없음", "No quote")}</span> : <span className="text-muted-foreground">{t("조회 중", "Loading")}</span>, true);
            })}
          </ul>
        )}
        {positions.length > 0 && (
          <>
            <div className="mt-2 px-3"><SectionHeader level={3} title={t("보유 (산 값 대비)", "Holding (against cost)")} count={positions.length} /></div>
            <ul role="listbox" aria-label={t("보유 종목", "Held symbols")}>
              {positions.map((position) => {
                const change = changeFraction(position.last_price, position.avg_cost);
                return row(position.symbol, (
                  <>
                    {formatPrice(position.last_price, position.currency)}
                    <span className={`ml-2 inline-block w-16 text-right ${directionClass(change)}`}>{change ? signedPercent(change) : "—"}</span>
                  </>
                ), false);
              })}
            </ul>
          </>
        )}
      </div>

      <section aria-label={t("선택한 종목", "Selected symbol")} className="shrink-0 space-y-2 border-t border-border p-3">
        <div className="flex items-start justify-between gap-2">
          <div className="min-w-0">
            <h3 className="truncate text-sm font-semibold">{name ?? symbol.ticker}</h3>
            <p className="sl-tabular text-xs text-muted-foreground">{symbolCode(symbol, locale)}</p>
          </div>
          <Button type="button" size="sm" variant="ghost" aria-pressed={watch.has(symbol)} onClick={() => watch.toggle(symbol)}>
            <Star size={13} aria-hidden fill={watch.has(symbol) ? "currentColor" : "none"} />{watch.has(symbol) ? t("관심 해제", "Unwatch") : t("관심 추가", "Watch")}
          </Button>
        </div>
        <dl className="sl-tabular grid grid-cols-[auto_1fr] gap-x-3 gap-y-1 text-xs">
          <dt className="text-muted-foreground">{t("내 보유", "Position")}</dt>
          <dd className="text-right">
            {account.kind === "loading" || account.kind === "error" ? t("확인 안 됨", "Unknown") : held
              ? <>{held.quantity}{t("주", " sh")} · {formatAmount(multiplyDecimal(held.quantity, held.last_price), held.currency, locale)}</>
              : t("없음", "None")}
          </dd>
          <dt className="text-muted-foreground">{t("거래 통화", "Currency")}</dt>
          <dd className="text-right">{orderCurrency(symbol) === "KRW" ? t("원", "KRW") : t("달러", "USD")}</dd>
        </dl>
        <div className="text-xs">
          <p className="text-muted-foreground">{t("이 종목을 쓰는 전략", "Strategies using it")}</p>
          {workflows.resource.kind === "ready" ? (
            <StrategyLinks graphs={workflows.resource.data.filter((graph) => usesSymbol(graph, symbol))} />
          ) : (
            <ResourceView resource={workflows.resource} label={t("전략", "strategies")} onRetry={() => void workflows.refresh()}>{() => null}</ResourceView>
          )}
        </div>
        <div className="grid grid-cols-3 gap-2">
          <Button type="button" size="sm" variant="outline" onClick={() => openChart(symbol)}><ChartCandlestick size={13} aria-hidden />{t("차트", "Chart")}</Button>
          <Button type="button" size="sm" variant="outline" onClick={() => askAgent({ selection: { kind: "symbol", id: symbolKey(symbol), label: name ? `${name} ${symbol.ticker}` : symbolCode(symbol, locale) } })}><Sparkles size={13} aria-hidden />{t("AI에 묻기", "Ask AI")}</Button>
          <Button type="button" size="sm" onClick={() => openTicket({ symbol })}>{t("주문서", "Ticket")}</Button>
        </div>
      </section>
    </div>
  );
}

function StrategyLinks({ graphs }: { graphs: readonly WorkflowGraph[] }) {
  const t = useCopy();
  if (graphs.length === 0) return <p>{t("없음", "None")}</p>;
  return (
    <ul className="mt-0.5 space-y-0.5">
      {graphs.slice(0, 4).map(({ id, name }) => (
        <li key={id}><Link href={`/strategies/${encodeURIComponent(id)}`} className="block truncate underline underline-offset-2">{name}</Link></li>
      ))}
      {graphs.length > 4 && <li>{t(`외 ${graphs.length - 4}개`, `and ${graphs.length - 4} more`)}</li>}
    </ul>
  );
}
