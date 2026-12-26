"use client";

import { ChevronDown, ChevronUp, TriangleAlert } from "lucide-react";
import { useMemo, useState, type ReactNode } from "react";
import { z } from "zod";

import type { ChartBar } from "@/components/chart/chart-data";
import { useBarHistory } from "@/components/chart/use-bar-history";
import type { RulePreviewState } from "@/components/strategy/use-rule-preview";
import { useTrading } from "@/components/frame/trading";
import { Button } from "@/components/ui";
import { useCopy, useI18n, type Locale } from "@/design-system/i18n";
import { formatAmount } from "@/lib/format";
import { humanizeRiskReasons, orderCurrency } from "@/lib/risk-reason";
import type { StrategyPreview } from "@/lib/quant-preview";
import { isKoreanSymbol, sameSymbol } from "@/lib/symbols";
import type { SymbolId } from "@/lib/schemas";
import { readPref, writePref } from "@/lib/viewer-prefs";
import { cn } from "@/lib/utils";

interface PriceStripProps {
  /** The stock whose price is drawn, or null when the strategy trades several or none. */
  symbol: SymbolId | null;
  name: string | null;
  preview: RulePreviewState;
  onRetry: () => void;
  onFetchPrices: (symbols: readonly SymbolId[]) => void;
}

const WIDTH = 1000;
const HEIGHT = 100;
const twoYearsAgo = () => { const day = new Date(); day.setUTCFullYear(day.getUTCFullYear() - 2); return day.toISOString().slice(0, 10); };

const missedLimit = (side: "buy" | "sell") => ({ reason }: { reason: string }) => reason.startsWith(`limit_${side}_not_touched`);
/** A limit order that the price never reached was sent. No limit and no cash refused it. */
const isRefused = (item: { reason: string }) => !missedLimit("buy")(item) && !missedLimit("sell")(item);

/** Why orders of the preview were refused, in words, the most common reason first. */
export function refusalTexts(data: StrategyPreview | null, locale: Locale): string[] {
  const counts = new Map<string, number>();
  for (const { reason, symbol } of (data?.rejections ?? []).filter(isRefused)) {
    for (const text of humanizeRiskReasons(reason, { locale, currency: orderCurrency(symbol) })) counts.set(text, (counts.get(text) ?? 0) + 1);
  }
  return [...counts].sort((a, b) => b[1] - a[1]).map(([text]) => text);
}

/** Where the rule would have traded in the last two years. Real prices or a reason, never an example. */
export function PriceStrip({ symbol, name, preview, onRetry, onFetchPrices }: PriceStripProps) {
  const t = useCopy();
  const { locale } = useI18n();
  const [open, setOpen] = useState(() => typeof window === "undefined" || (readPref("rule.strip", z.boolean()) ?? window.innerWidth >= 760));
  const data = preview.kind === "ready" ? preview.data : preview.kind === "loading" ? preview.last : null;
  const buys = data?.trades.filter(({ side }) => side === "buy").length ?? 0;
  const sells = data?.trades.filter(({ side }) => side === "sell").length ?? 0;
  const rejections = data?.rejections ?? [];
  const rejected = rejections.filter(isRefused).length;
  const missedBuys = rejections.filter(missedLimit("buy")).length;
  const missedSells = rejections.filter(missedLimit("sell")).length;
  const refusals = useMemo(() => refusalTexts(data, locale), [data, locale]);
  const Arrow = open ? ChevronDown : ChevronUp;

  return (
    <section aria-label={t("규칙대로였다면", "Where it would have traded")} data-testid="price-strip" className={cn("flex shrink-0 flex-col border-t border-border bg-surface", open ? "h-40" : "h-8")}>
      <div className="flex h-8 shrink-0 items-center gap-2 px-3 text-xs">
        <button type="button" aria-expanded={open} onClick={() => { setOpen(!open); writePref("rule.strip", !open); }} className="flex items-center gap-1 font-medium hover:underline">
          <Arrow size={14} aria-hidden />{t("규칙대로였다면", "If it had run")}
        </button>
        {data && (
          <span className={cn("sl-tabular truncate text-muted-foreground", open && "min-[760px]:max-w-[calc(100%-27rem)]", preview.kind === "loading" && "opacity-50")} data-testid="strip-summary">
            {data.first_day} ~ {data.last_day} · {t(`매수 ${buys}번 · 매도 ${sells}번`, `${buys} buys · ${sells} sells`)}
            {missedBuys > 0 && ` · ${t(`지정가에 닿지 않아 못 산 ${missedBuys}번`, `${missedBuys} buys missed their limit`)}`}
            {missedSells > 0 && ` · ${t(`지정가에 닿지 않아 못 판 ${missedSells}번`, `${missedSells} sells missed their limit`)}`}
            {rejected > 0 && <span title={refusals.join("\n")}> · {t(`한도나 현금에 걸려 못 낸 주문 ${rejected}번`, `${rejected} orders refused`)}{refusals[0] && `: ${refusals[0]}`}</span>}
          </span>
        )}
        {preview.kind === "loading" && <span role="status" className="text-muted-foreground">{t("다시 계산하는 중", "Recalculating")}</span>}
      </div>
      {open && <StripBody symbol={symbol} name={name} preview={preview} data={data} onRetry={onRetry} onFetchPrices={onFetchPrices} />}
    </section>
  );
}

function Note({ children, action, tone }: { children: ReactNode; action?: ReactNode; tone?: "warning" }) {
  return (
    <div className={cn("flex flex-1 items-center justify-center gap-2 px-4 pb-3 text-center text-xs", tone === "warning" ? "text-warning-text" : "text-muted-foreground")}>
      {tone === "warning" && <TriangleAlert size={14} className="shrink-0" aria-hidden />}<span>{children}</span>{action}
    </div>
  );
}

function StripBody({ symbol, name, preview, data, onRetry, onFetchPrices }: PriceStripProps & { data: StrategyPreview | null }) {
  const t = useCopy();
  const { client } = useTrading();
  const [start] = useState(twoYearsAgo);
  const { history, status } = useBarHistory(client, symbol, start);
  const retry = <Button size="sm" variant="outline" onClick={onRetry}>{t("다시 시도", "Retry")}</Button>;

  if (preview.kind === "blocked") return <Note>{t("규칙이 완성되면 거래했을 자리를 여기에 보여 줍니다.", "Shows where the rule would have traded once it is complete.")}</Note>;
  if (preview.kind === "no_history") {
    const { missing } = preview;
    return <Note tone="warning" action={missing.length > 0 ? <Button size="sm" variant="outline" onClick={() => onFetchPrices(missing)}>{t("과거 시세 불러오기", "Load past prices")}</Button> : retry}>
      {t(`${missing.length || ""}종목의 과거 시세가 아직 저장되지 않았습니다.`, `Past prices of ${missing.length || "some"} stocks are not stored yet.`)}</Note>;
  }
  if (preview.kind === "fetching") return <Note>{t(`과거 시세를 불러오는 중입니다 (${preview.done}/${preview.total})`, `Loading past prices (${preview.done}/${preview.total})`)}</Note>;
  if (preview.kind === "unavailable") {
    const text = {
      no_endpoint: t("이 서버에는 미리 보기가 없어서 맞은 날과 거래 위치를 계산할 수 없습니다. 규칙 편집과 저장은 그대로 됩니다.", "This server has no preview, so matched days and trades cannot be counted. Editing and saving still work."),
      too_many: t("종목이 5개를 넘으면 여기서는 계산하지 않습니다. 검증 탭에서 확인하세요.", "Not calculated here for more than 5 stocks. Use the Test tab."),
      failed: t(`계산하지 못했습니다: ${preview.message}`, `Could not calculate: ${preview.message}`),
    }[preview.reason];
    return <Note tone="warning" action={preview.reason === "failed" ? retry : undefined}>{text}</Note>;
  }
  if (!symbol) return <Note>{t("여러 종목을 거래하는 전략이라 가격선은 그리지 않습니다. 거래 횟수만 위에 보입니다.", "This strategy trades several stocks, so no price line is drawn. The counts are above.")}</Note>;
  if (!data) return <Note>{t("최근 2년 시세로 계산하는 중입니다. 처음 보는 종목은 15초쯤 걸립니다.", "Calculating on two years of prices. A new stock takes about 15 seconds.")}</Note>;
  if (!history) return status.kind === "error" ? <Note tone="warning" action={retry}>{t(`시세를 읽지 못했습니다: ${status.message}`, `Could not load prices: ${status.message}`)}</Note> : <Note>{t("시세를 불러오는 중입니다.", "Loading prices.")}</Note>;
  return <StripChart bars={history.bars} data={data} symbol={symbol} name={name ?? symbol.ticker} />;
}

function StripChart({ bars, data, symbol, name }: { bars: readonly ChartBar[]; data: StrategyPreview; symbol: SymbolId; name: string }) {
  const t = useCopy();
  const { locale } = useI18n();
  const [hover, setHover] = useState<number | null>(null);
  const shown = useMemo(() => bars.filter(({ date }) => date >= data.first_day && date <= data.last_day), [bars, data]);
  const picture = useMemo(() => {
    // Pixels only. The readout keeps the server's text.
    const closes = shown.map(({ close }) => Number(close));
    const low = Math.min(...closes);
    const high = Math.max(...closes);
    const x = (index: number) => (index / Math.max(1, closes.length - 1)) * WIDTH;
    const y = (close: number) => 14 + (1 - (close - low) / (high - low || 1)) * (HEIGHT - 28);
    const at = new Map(shown.map(({ date }, index) => [date, index]));
    const trades = data.trades.filter((trade) => sameSymbol(trade.symbol, symbol)).flatMap((trade) => {
      const index = at.get(trade.day);
      return index === undefined ? [] : [{ ...trade, index, x: x(index), y: y(closes[index]!) }];
    });
    const held: { from: number; to: number }[] = [];
    let since: number | null = null;
    for (const trade of trades) {
      if (trade.side === "buy") since ??= trade.x;
      else if (since !== null) { held.push({ from: since, to: trade.x }); since = null; }
    }
    if (since !== null) held.push({ from: since, to: WIDTH });
    return { path: closes.map((close, index) => `${index ? "L" : "M"}${x(index).toFixed(1)} ${y(close).toFixed(1)}`).join(""), trades, held, x };
  }, [data, shown, symbol]);
  if (shown.length < 2) return <Note tone="warning">{t("이 기간의 시세가 부족해 그릴 수 없습니다.", "Too few prices in this period to draw.")}</Note>;

  const currency = isKoreanSymbol(symbol) ? "KRW" : "USD";
  const bar = hover === null ? null : shown[hover];
  const trade = bar && data.trades.find((item) => item.day === bar.date && sameSymbol(item.symbol, symbol));
  return (
    <div className="relative min-h-0 flex-1 px-3 pb-2" onPointerLeave={() => setHover(null)} onPointerMove={(event) => {
      const box = event.currentTarget.getBoundingClientRect();
      const share = (event.clientX - box.left - 12) / Math.max(1, box.width - 24);
      setHover(Math.max(0, Math.min(shown.length - 1, Math.round(share * (shown.length - 1)))));
    }}>
      <svg role="img" aria-label={t(`${name} 가격과 규칙대로 거래한 위치`, `${name} price with the trades of the rule`)} viewBox={`0 0 ${WIDTH} ${HEIGHT}`} preserveAspectRatio="none" className="h-full w-full">
        {picture.held.map(({ from, to }, index) => <rect key={index} x={from} width={Math.max(1, to - from)} y={0} height={HEIGHT} className="fill-signal-surface" />)}
        <path d={picture.path} fill="none" vectorEffect="non-scaling-stroke" className="stroke-foreground [stroke-width:1.25px]" />
        {hover !== null && <line x1={picture.x(hover)} x2={picture.x(hover)} y1={0} y2={HEIGHT} vectorEffect="non-scaling-stroke" className="stroke-border-strong" />}
      </svg>
      {picture.trades.map((item, index) => (
        <span key={index} aria-hidden data-side={item.side} className="pointer-events-none absolute text-[10px] leading-none text-foreground"
          style={{ left: `calc(12px + (100% - 24px) * ${item.x / WIDTH})`, top: `calc((100% - 8px) * ${item.y / HEIGHT})`, transform: `translate(-50%, ${item.side === "buy" ? "3px" : "-13px"})` }}>
          {item.side === "buy" ? "▲" : "▽"}
        </span>
      ))}
      <p className="sl-tabular pointer-events-none absolute -top-6 right-3 text-xs max-[759px]:hidden text-muted-foreground">
        {bar ? `${bar.date} ${formatAmount(bar.close, currency, locale)}${trade ? ` · ${trade.side === "buy" ? t("매수", "Buy") : t("매도", "Sell")} ${trade.quantity}${t("주", "")}` : ""}` : `${name} · ${t("▲ 매수 ▽ 매도, 색칠한 곳은 보유 기간", "▲ buy ▽ sell, shaded while held")}`}
      </p>
    </div>
  );
}
