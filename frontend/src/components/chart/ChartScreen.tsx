"use client";

import { Minus, Star, Trash2, TrendingUp, X } from "lucide-react";
import { useCallback, useEffect, useMemo, useState, type ReactNode } from "react";
import { z } from "zod";

import {
  fillMarkers, loadStart, rangeAvailability, rangeStart, RANGES, roundToTick, type ChartBar, type ChartMarker, type ChartRange,
} from "@/components/chart/chart-data";
import { newLineId, serverDrawingStore, type Drawing, type DrawingStore } from "@/components/chart/drawing-store";
import { PriceChart } from "@/components/chart/PriceChart";
import type { Comparison, DrawingTool, OwnPrice } from "@/components/chart/price-chart-engine";
import { computeStudies, INITIAL_STUDIES, StudySettingsSchema, warmupPeriod, type ChartStudies, type StudySettings } from "@/components/chart/studies";
import { StudyMenu } from "@/components/chart/StudyMenu";
import { useBarHistory, type BarHistory, type HistoryStatus } from "@/components/chart/use-bar-history";
import { SymbolSearch } from "@/components/frame/SymbolSearch";
import { useSymbolName } from "@/components/frame/symbol-name";
import { useTrading } from "@/components/frame/trading";
import { useWorkbench } from "@/components/frame/workbench";
import { Button, EmptyState, ErrorState, LoadingState, Menu, StateBadge, Toolbar } from "@/components/ui";
import { useWatchlist } from "@/components/watch/use-watchlist";
import { useCopy, useI18n } from "@/design-system/i18n";
import { useSignalLoomTheme } from "@/design-system/theme-provider";
import { changeFraction, directionClass, formatPrice, signedPercent, subtractDecimal } from "@/lib/format";
import type { Series } from "@/lib/indicators";
import { orderCurrency } from "@/lib/risk-reason";
import type { Currency, SymbolId } from "@/lib/schemas";
import { isKoreanSymbol, parseSymbolKey, sameSymbol, symbolCode, symbolKey } from "@/lib/symbols";
import { describeMarket, marketState } from "@/lib/trading/market-calendar";
import { tradingDate } from "@/lib/trading/market-session";
import { resourceData, usePolledResource } from "@/lib/trading/resource";
import { readPref, writePref } from "@/lib/viewer-prefs";

const QUOTE_MS = 30_000;
const NO_BARS: ChartBar[] = [];

interface ChartScreenProps {
  /** From `?symbol=`. Without it the chart shows the symbol the rest of the app is on. */
  requested: SymbolId | null;
  /** Tests pass their own. The app keeps lines on the server. */
  drawingStore?: DrawingStore;
}

export function ChartScreen({ requested, drawingStore: ownStore }: ChartScreenProps) {
  const { client, orders, account } = useTrading();
  const drawingStore = useMemo(() => ownStore ?? serverDrawingStore(client), [client, ownStore]);
  const { symbol, setSymbol, showDock, focusOrder, openTicket } = useWorkbench();
  const { messages } = useI18n();
  const { theme, marketPalette } = useSignalLoomTheme();
  const t = useCopy();
  const watch = useWatchlist();

  const requestedKey = requested && symbolKey(requested);
  useEffect(() => {
    // Only a new link moves the chart. Later picks come from the workbench.
    const linked = parseSymbolKey(requestedKey);
    if (linked) setSymbol(linked);
  }, [requestedKey, setSymbol]);
  const key = symbolKey(symbol);
  useEffect(() => {
    window.history.replaceState(null, "", `/chart?symbol=${encodeURIComponent(key)}`);
  }, [key]);

  const [range, setRangeState] = useState<ChartRange>("1y");
  /** The range the viewer just pressed, so its missing prices are fetched without a second press. */
  const [asked, setAsked] = useState<ChartRange | null>(null);
  const [settings, setSettings] = useState<StudySettings>(INITIAL_STUDIES);
  useEffect(() => {
    const saved = readPref("chart.studies", StudySettingsSchema);
    if (saved) setSettings(saved);
    const savedRange = readPref("chart.range", z.enum(RANGES));
    if (savedRange) setRangeState(savedRange);
  }, []);
  const setRange = useCallback((next: ChartRange) => {
    setRangeState(next);
    setAsked(next);
    writePref("chart.range", next);
  }, []);
  const changeSettings = useCallback((next: StudySettings) => {
    setSettings(next);
    writePref("chart.studies", next);
  }, []);

  const [today] = useState(() => new Date());
  const start = loadStart(range, today, warmupPeriod(settings));
  const { history, status, reload, fetchHistory, cancelFetch } = useBarHistory(client, symbol, start);
  useEffect(() => {
    if (status.kind !== "not_loaded" || asked !== range) return;
    setAsked(null);
    void fetchHistory();
  }, [asked, fetchHistory, range, status.kind]);
  const bars = history?.bars ?? NO_BARS;
  // Longer than what is on the chart, so the button must not look finished.
  const partial = status.kind !== "idle" && bars.length > 0;
  const visibleFrom = rangeStart(range, today);
  const studies = useMemo(() => computeStudies(bars, settings), [bars, settings]);

  const [compareSymbol, setCompareSymbol] = useState<SymbolId | null>(null);
  const compared = useBarHistory(client, compareSymbol, start);
  const comparison = useMemo<Comparison | null>(() => compareSymbol && compared.history
    ? { label: compareSymbol.ticker, currency: orderCurrency(compareSymbol), closes: new Map(compared.history.bars.map(({ date, close }) => [date, close])) } : null,
  [compareSymbol, compared.history]);

  const orderRows = resourceData(orders);
  const markers = useMemo(() => fillMarkers(symbol, orderRows ?? [], bars), [bars, orderRows, symbol]);
  const markerText = useCallback((marker: ChartMarker) => `${messages.orderSide[marker.side]} ${marker.quantity}`, [messages]);
  const averageCost = resourceData(account)?.positions.find((item) => sameSymbol(item.symbol, symbol))?.avg_cost ?? null;
  const ownPrices = useMemo((): OwnPrice[] => [
    ...(averageCost === null ? [] : [{ id: "cost", kind: "cost" as const, price: averageCost, label: t("내 평균", "My cost") }]),
    ...(orderRows ?? []).filter((order) => sameSymbol(order.symbol, symbol) && order.limit_price !== null && (order.status === "submitted" || order.status === "partially_filled"))
      .map((order) => ({ id: order.idempotency_key, kind: "order" as const, price: order.limit_price!, label: `${messages.orderSide[order.side]} ${subtractDecimal(order.quantity, order.filled_qty)}` })),
  // `t` is new on every render. `messages` changes with the language, so it stands for both.
  ], [averageCost, messages, orderRows, symbol]);

  const [lines, setLines] = useState<{ key: string; drawings: Drawing[] }>({ key: "", drawings: [] });
  const [lineError, setLineError] = useState<"load" | "save" | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const [tool, setTool] = useState<DrawingTool>("none");
  const [menu, setMenu] = useState<{ price: string; x: number; y: number } | null>(null);
  const [hovered, setHovered] = useState<number | null>(null);
  const drawings = lines.key === key ? lines.drawings : NO_DRAWINGS;
  useEffect(() => {
    let active = true;
    setSelected(null);
    setMenu(null);
    setHovered(null);
    setTool("none");
    setLineError(null);
    drawingStore.load(symbol).then((found) => {
      // Keeps a line that was drawn while the stored ones were still on their way.
      if (active) setLines((current) => ({ key, drawings: current.key === key ? [...found, ...current.drawings.filter(({ id }) => !found.some((line) => line.id === id))] : found }));
    }, () => { if (active) setLineError("load"); });
    return () => { active = false; };
  }, [drawingStore, key, symbol]);
  const changeDrawings = useCallback((next: Drawing[]) => {
    setLines({ key, drawings: next });
    drawingStore.save(symbol, next).then(() => setLineError(null), () => setLineError("save"));
  }, [drawingStore, key, symbol]);
  const removeSelected = useCallback(() => {
    changeDrawings(drawings.filter(({ id }) => id !== selected));
    setSelected(null);
  }, [changeDrawings, drawings, selected]);

  useEffect(() => {
    function onKey(event: KeyboardEvent) {
      const typing = event.target instanceof HTMLElement && /^(INPUT|TEXTAREA|SELECT)$/.test(event.target.tagName);
      if (event.key === "Escape") {
        setTool("none");
        setMenu(null);
        setSelected(null);
      } else if ((event.key === "Delete" || event.key === "Backspace") && selected && !typing) {
        event.preventDefault();
        removeSelected();
      }
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [removeSelected, selected]);

  const currency = orderCurrency(symbol);
  const facts = { listedSince: history?.listedSince ?? null, serverOldest: history?.serverOldest ?? null };
  const tick = useCallback((price: number) => roundToTick(price, symbol), [symbol]);
  const shownIndex = hovered !== null && hovered < bars.length ? hovered : bars.length - 1;

  const rangeName: Record<ChartRange, string> = {
    "3m": t("3개월", "3M"), "6m": t("6개월", "6M"), "1y": t("1년", "1Y"), "3y": t("3년", "3Y"), "5y": t("5년", "5Y"), "10y": t("10년", "10Y"),
  };

  const lineName = (line: Drawing) => line.kind === "horizontal" ? `${t("수평선", "Level")} ${formatPrice(line.price, currency)}`
    : `${t("추세선", "Trendline")} ${line.from.date} ~ ${line.to.date}`;

  return (
    <div className="flex h-full min-h-0 flex-col bg-surface">
      <PriceHeader symbol={symbol} history={history} />
      <Toolbar className="flex min-h-9 shrink-0 flex-wrap items-center gap-x-1 gap-y-1 border-b border-border px-2 py-1" label={t("차트 도구", "Chart tools")}>
        <div role="radiogroup" aria-label={t("기간", "Range")} className="flex">
          {RANGES.map((id) => {
            const state = rangeAvailability(id, today, facts);
            const why = state.available ? undefined : state.reason === "listed_later"
              ? t(`${state.since} 상장이라 더 긴 기록이 없습니다`, `Listed ${state.since}, so there is nothing older`)
              : t(`서버가 ${state.since}부터만 가지고 있습니다`, `The server only has prices from ${state.since}`);
            return (
              <button key={id} type="button" role="radio" aria-checked={range === id} aria-disabled={!state.available} data-partial={(range === id && partial) || undefined} title={why}
                onClick={() => { if (state.available) setRange(id); }}
                className="h-7 rounded-md px-2 text-xs text-muted-foreground hover:text-foreground aria-checked:bg-surface-muted aria-checked:font-medium aria-checked:text-foreground data-partial:bg-transparent data-partial:outline-1 data-partial:outline-dashed data-partial:outline-border-strong aria-disabled:cursor-not-allowed aria-disabled:opacity-40">
                {rangeName[id]}{range === id && partial && <span className="ml-1 text-warning-text">{status.kind === "loading" || status.kind === "fetching" ? t("받는 중", "loading") : t("일부만", "partial")}</span>}{why && <span className="sr-only"> ({why})</span>}
              </button>
            );
          })}
        </div>
        <span aria-hidden className="mx-1 h-4 w-px bg-border" />
        <StudyMenu settings={settings} onChange={changeSettings} />
        <Toggle on={settings.log && !compareSymbol} disabled={compareSymbol !== null} title={compareSymbol ? t("비교 중에는 % 축을 씁니다", "Comparing uses a % axis") : undefined}
          onChange={(log) => changeSettings({ ...settings, log })}>{t("로그", "Log")}</Toggle>
        {compareSymbol ? (
          <span className="inline-flex h-7 items-center gap-1 rounded-md bg-surface-muted pl-2 text-xs">
            <span aria-hidden className="h-0.5 w-3 bg-foreground" />
            {t("비교", "vs")} {compareSymbol.ticker}
            <span className={compared.status.kind === "error" || compared.status.kind === "not_loaded" ? "text-warning-text" : "text-muted-foreground"}>
              {compared.status.kind === "loading" ? t("불러오는 중", "loading")
                : compared.status.kind === "error" ? t("시세 없음", "no prices")
                  : compared.status.kind === "not_loaded" ? t("이 기간은 아직 없음", "range not stored") : ""}
            </span>
            <button type="button" className="grid size-7 place-items-center" aria-label={t("비교 끝내기", "Stop comparing")} onClick={() => setCompareSymbol(null)}><X size={13} aria-hidden /></button>
          </span>
        ) : (
          <Menu label={t("비교", "Compare")} className="w-72 max-w-[calc(100vw-2rem)]">
            {(close) => (
              <SymbolSearch autoFocus label={t("비교할 종목", "Symbol to compare")} placeholder={t("비교할 종목", "Symbol to compare")}
                onSelect={(next) => { if (!sameSymbol(next, symbol)) setCompareSymbol(next); close(); }} />
            )}
          </Menu>
        )}
        <span aria-hidden className="mx-1 h-4 w-px bg-border" />
        <Toggle on={tool === "horizontal"} onChange={(on) => setTool(on ? "horizontal" : "none")}><Minus size={13} aria-hidden />{t("수평선", "Level")}</Toggle>
        <Toggle on={tool === "trend"} onChange={(on) => setTool(on ? "trend" : "none")}><TrendingUp size={13} aria-hidden />{t("추세선", "Trendline")}</Toggle>
        {drawings.length > 0 && !selected && (
          <Menu label={t(`그은 선 ${drawings.length}`, `Lines ${drawings.length}`)} className="w-80 max-w-[calc(100vw-2rem)]">
            {(close) => (
              <>
                <ul className="space-y-1">
                  {drawings.map((line) => (
                    <li key={line.id} className="flex items-center justify-between gap-2 text-sm">
                      <button type="button" className="sl-tabular truncate text-left hover:underline" onClick={() => { setSelected(line.id); close(); }}>{lineName(line)}</button>
                      <Button size="sm" variant="ghost" aria-label={t(`${lineName(line)} 지우기`, `Delete ${lineName(line)}`)} onClick={() => changeDrawings(drawings.filter(({ id }) => id !== line.id))}><Trash2 size={13} aria-hidden />{t("지우기", "Delete")}</Button>
                    </li>
                  ))}
                </ul>
                <p className="mt-2 border-t border-border pt-2 text-xs text-muted-foreground">{t("차트에서 선을 클릭한 뒤 Delete 키로도 지울 수 있습니다. 끌면 옮겨집니다.", "You can also click a line on the chart and press Delete, or drag it.")}</p>
              </>
            )}
          </Menu>
        )}
        {selected && <Button size="sm" variant="ghost" onClick={removeSelected}><Trash2 size={13} aria-hidden />{t("선 지우기", "Delete line")}</Button>}
        {tool !== "none" && (
          <span role="status" className="text-xs text-muted-foreground">
            {tool === "horizontal" ? t("가격을 클릭하세요. Esc로 취소", "Click a price. Esc cancels") : t("시작과 끝을 차례로 클릭하세요. Esc로 취소", "Click the start, then the end. Esc cancels")}
          </span>
        )}
        {lineError && (
          <span role="alert" className="text-xs text-warning-text">
            {lineError === "load" ? t("저장된 선을 읽지 못했습니다", "Saved lines could not be read") : t("선을 저장하지 못했습니다", "Lines were not saved")}
            {lineError === "save" && <button type="button" className="ml-1.5 font-medium underline underline-offset-2" onClick={() => changeDrawings(drawings)}>{t("다시 저장", "Save again")}</button>}
          </span>
        )}
        <Button size="sm" variant="ghost" className="ml-auto" aria-pressed={watch.has(symbol)} onClick={() => watch.toggle(symbol)}>
          <Star size={13} aria-hidden fill={watch.has(symbol) ? "currentColor" : "none"} />{t("관심", "Watch")}
        </Button>
      </Toolbar>
      <HistoryNotice status={status} asked={rangeName[range]} shownFrom={bars[0]?.date ?? null} onRetry={() => void reload()} onFetch={() => void fetchHistory()} onCancel={(job) => void cancelFetch(job)} />
      <div className="sl-chart relative min-h-0 flex-1">
        {bars.length > 0 ? (
          <>
            <Readout bars={bars} index={shownIndex} studies={studies} comparison={comparison} currency={currency} averageCost={averageCost} />
            <PriceChart
              label={t(`${symbolCode(symbol, "ko")} 일봉 ${bars.length}개, ${bars[0]?.date}부터 ${bars.at(-1)?.date}까지`, `${symbolCode(symbol, "en")}, ${bars.length} daily bars from ${bars[0]?.date} to ${bars.at(-1)?.date}`)}
              bars={bars} studies={studies} decimals={currency === "KRW" ? 0 : 2} visibleFrom={visibleFrom} log={settings.log} comparison={comparison}
              markers={markers} markerText={markerText} ownPrices={ownPrices}
              drawings={drawings} selectedDrawing={selected} tool={tool} themeKey={`${theme}:${marketPalette}`}
              onHover={setHovered} onDrawings={changeDrawings} onSelectDrawing={setSelected} onToolDone={() => setTool("none")} tick={tick}
              onMarker={(id) => {
                const marker = markers.find((item) => item.id === id);
                if (!marker) return;
                showDock("fills");
                focusOrder(marker.orderKey);
              }}
              onPriceMenu={({ price, x, y }) => setMenu({ price: tick(price), x, y })} />
            {menu && (
              <PriceMenu {...menu} currency={currency} onClose={() => setMenu(null)}
                onUse={() => openTicket({ symbol, limitPrice: menu.price })}
                onLine={() => changeDrawings([...drawings, { kind: "horizontal", id: newLineId(), price: menu.price }])} />
            )}
          </>
        ) : status.kind === "loading" || status.kind === "fetching" ? (
          <LoadingState title={t("일봉을 불러오는 중", "Loading daily prices")} />
        ) : status.kind === "error" ? (
          <ErrorState title={t("일봉을 읽지 못했습니다", "Could not load daily prices")} detail={status.message} onRetry={() => void reload()} />
        ) : status.kind === "idle" ? (
          <EmptyState title={t("이 종목의 일봉이 없습니다", "No daily prices for this symbol")} detail={t("종목 코드와 거래소를 확인하세요.", "Check the ticker and the exchange.")} />
        ) : null}
      </div>
    </div>
  );
}

const NO_DRAWINGS: Drawing[] = [];

function Toggle({ on, onChange, disabled, title, children }: { on: boolean; onChange: (on: boolean) => void; disabled?: boolean; title?: string; children: ReactNode }) {
  return (
    <Button size="sm" variant="ghost" aria-pressed={on} disabled={disabled} title={title} onClick={() => onChange(!on)} className="aria-pressed:bg-surface-muted aria-pressed:text-foreground">
      {children}
    </Button>
  );
}

function PriceHeader({ symbol, history }: { symbol: SymbolId; history: BarHistory | null }) {
  const { getQuote, priceOf, calendar } = useTrading();
  const { openTicket } = useWorkbench();
  const { locale } = useI18n();
  const t = useCopy();
  const name = useSymbolName(symbol);
  const currency = orderCurrency(symbol);
  const { ticker } = symbol;
  const load = useCallback((signal: AbortSignal) => getQuote(symbol, signal), [getQuote, symbol]);
  const { resource } = usePolledResource(load, QUOTE_MS);
  const quote = priceOf(symbol);

  const region = isKoreanSymbol(symbol) ? "kr" : "us";
  const lastBar = history?.bars.at(-1);
  // Without a quote the last close is still true, as long as it says which day it is.
  const price = quote?.price ?? lastBar?.close ?? null;
  const market = describeMarket(marketState(calendar, region, new Date()), locale);
  // Outside regular hours, or on a holiday, the quote repeats the last session, so its change is
  // that session's change. Only a new price in regular hours is measured from the last close.
  const quoteDate = quote && tradingDate(region, new Date(quote.asOf));
  const newSession = market.open && quote !== null && lastBar !== undefined && quoteDate !== null
    && quoteDate > lastBar.date && quote.price !== lastBar.close;
  const before = newSession ? lastBar : history?.bars.at(-2);
  const change = price && before ? changeFraction(price, before.close) : null;
  // Between sessions a fresh quote still repeats the last close, and the time of reading would look like a live price.
  const atClose = !market.open && quote !== null && quote.price === lastBar?.close;
  const age = quote ? (Date.now() - Date.parse(quote.asOf)) / 60_000 : null;

  return (
    <header className="flex min-h-12 shrink-0 flex-wrap items-center gap-x-3 gap-y-1 px-3 py-1.5">
      <div className="flex min-w-0 items-baseline gap-2">
        <h1 className="truncate text-base font-semibold">{name ?? ticker}</h1>
        <span className="sl-tabular text-xs text-muted-foreground">{symbolCode(symbol, locale)}</span>
      </div>
      {price ? (
        <p className="sl-tabular flex items-baseline gap-2">
          <span className="text-xl font-semibold" data-testid="chart-price">{formatPrice(price, currency)}</span>
          {change && before && (
            <span className={`text-sm font-medium ${directionClass(change)}`}>
              {signedPercent(change)} <span className="text-xs font-normal">({formatPrice(subtractDecimal(price, before.close), currency)})</span>
            </span>
          )}
        </p>
      ) : <p className="text-sm text-muted-foreground">{resource.kind === "loading" ? t("가격 확인 중", "Checking price") : t("가격 없음", "No price")}</p>}
      <div className="flex flex-wrap items-center gap-1.5">
        <StateBadge tone={market.open ? "ok" : "off"} title={market.detail || t("휴장일을 읽지 못해 요일과 시각만으로 판단합니다.", "Holidays could not be read, so this is based on weekday and time only.")}>{market.text}</StateBadge>
        {atClose && lastBar ? (
          <StateBadge tone="off" title={quote ? `${t("시세를 읽은 시각", "Quote read at")} ${new Date(quote.asOf).toLocaleString(locale)}` : undefined}>{t(`${lastBar.date} 종가`, `Close of ${lastBar.date}`)}</StateBadge>
        ) : quote && (resource.kind === "ready" || age !== null && age < 2) ? (
          <StateBadge tone={age !== null && age > 20 ? "waiting" : "off"} title={new Date(quote.asOf).toLocaleString(locale)}>
            {t("시세", "Quote")} {new Date(quote.asOf).toLocaleTimeString(locale, { hour: "2-digit", minute: "2-digit" })}
          </StateBadge>
        ) : resource.kind === "error" || resource.kind === "stale" ? (
          <StateBadge tone="problem" title={resource.error}>{quote ? t("시세 갱신 안 됨", "Quote not updating") : lastBar ? t(`시세 없음, ${lastBar.date} 종가`, `No quote, close of ${lastBar.date}`) : t("시세 없음", "No quote")}</StateBadge>
        ) : null}
        {history?.basis === "split_adjusted" && <StateBadge tone="off" title={t("액면분할만 반영한 가격입니다. 배당은 빠져 있습니다.", "Adjusted for splits only. Dividends are left out.")}>{t("배당 미반영", "Excl. dividends")}</StateBadge>}
        {history?.basis === "split_and_dividend_adjusted" && <StateBadge tone="off" title={t("액면분할과 배당을 반영한 가격입니다.", "Adjusted for splits and dividends.")}>{t("배당 반영", "Incl. dividends")}</StateBadge>}
      </div>
      <div className="ml-auto flex gap-1.5 max-[759px]:hidden">
        <Button size="sm" variant="outline" onClick={() => openTicket({ symbol, side: "buy" })}>{t("매수", "Buy")}</Button>
        <Button size="sm" variant="outline" onClick={() => openTicket({ symbol, side: "sell" })}>{t("매도", "Sell")}</Button>
      </div>
    </header>
  );
}

interface HistoryNoticeProps {
  status: HistoryStatus;
  /** Name of the chosen range. */
  asked: string;
  /** First day on the chart now, or null while it is empty. */
  shownFrom: string | null;
  onRetry: () => void;
  onFetch: () => void;
  onCancel: (job: Extract<HistoryStatus, { kind: "fetching" }>["job"]) => void;
}

function HistoryNotice({ status, asked, shownFrom, onRetry, onFetch, onCancel }: HistoryNoticeProps) {
  const t = useCopy();
  const hasBars = shownFrom !== null;
  const now = hasBars ? t(`${asked}을 골랐지만 지금은 ${shownFrom}부터만 보입니다. `, `You chose ${asked}, but the chart starts at ${shownFrom} for now. `) : "";
  const line = (text: string, action: ReactNode, problem = false) => (
    <div role="status" className={`flex min-h-8 shrink-0 flex-wrap items-center gap-2 border-b px-3 py-1 text-xs ${problem ? "border-warning-border bg-warning-surface text-warning-text" : "border-border bg-surface-elevated text-foreground"}`}>
      <span>{text}</span>{action}
    </div>
  );
  switch (status.kind) {
    case "idle":
      return null;
    case "loading":
      return hasBars ? line(`${now}${t("불러오는 중입니다.", "Loading.")}`, null) : null;
    case "error":
      return hasBars ? line(t(`새 기간을 읽지 못했습니다: ${status.message}`, `Could not load this range: ${status.message}`),
        <Button size="sm" variant="outline" onClick={onRetry}>{t("다시 시도", "Retry")}</Button>, true) : null;
    case "not_loaded":
      return line(`${now}${t("나머지 일봉은 증권사에서 받아야 합니다.", "The rest must be fetched from the broker.")}`,
        <Button size="sm" variant="outline" onClick={onFetch}>{t("받아오기", "Fetch")}</Button>);
    case "fetching": {
      const { job } = status;
      const eta = job.eta_seconds === null ? "" : t(` · 약 ${Math.ceil(job.eta_seconds / 60)}분 남음`, ` · about ${Math.ceil(job.eta_seconds / 60)} min left`);
      return line(
        job.paused ? t(`정규장 시간에는 주문이 먼저라 멈춰 있습니다 (${job.done_requests}/${job.total_requests})`, `Paused in regular hours so orders come first (${job.done_requests}/${job.total_requests})`)
          : `${now}${t(`일봉 받는 중 ${job.done_requests}/${job.total_requests}${eta}`, `Fetching prices ${job.done_requests}/${job.total_requests}${eta}`)}`,
        <Button size="sm" variant="outline" onClick={() => onCancel(job)}>{t("그만 받기", "Stop")}</Button>);
    }
    case "fetch_failed":
      return line(t(`일봉을 받지 못했습니다: ${status.message}`, `Fetching failed: ${status.message}`),
        <Button size="sm" variant="outline" onClick={onFetch}>{t("다시 받기", "Try again")}</Button>, true);
    default: {
      const _exhaustive: never = status;
      return _exhaustive;
    }
  }
}

const compactVolume = new Intl.NumberFormat("en-US", { notation: "compact", maximumFractionDigits: 2 });

interface ReadoutProps {
  bars: readonly ChartBar[];
  index: number;
  studies: ChartStudies;
  comparison: Comparison | null;
  currency: Currency;
  /** Written out, because the line itself may be far outside the visible prices. */
  averageCost: string | null;
}

/** Values of the bar under the crosshair, or of the last bar. Prices are the server's own text. */
function Readout({ bars, index, studies, comparison, currency, averageCost }: ReadoutProps) {
  const t = useCopy();
  const bar = bars[index];
  if (!bar) return null;
  const before = bars[index - 1];
  const change = before ? changeFraction(bar.close, before.close) : null;
  const price = (raw: string) => formatPrice(raw, currency);
  const study = (values: Series) => {
    const value = values[index];
    return value === null || value === undefined ? "—" : value.toLocaleString("en-US", { minimumFractionDigits: currency === "KRW" ? 0 : 2, maximumFractionDigits: currency === "KRW" ? 0 : 2 });
  };
  const plain = (values: Series) => values[index]?.toFixed(2) ?? "—";
  const other = comparison?.closes.get(bar.date);
  return (
    <dl data-testid="chart-readout" className="sl-readout sl-tabular text-xs">
      <Item name={bar.date} />
      <Item name={t("시", "O")} value={price(bar.open)} />
      <Item name={t("고", "H")} value={price(bar.high)} />
      <Item name={t("저", "L")} value={price(bar.low)} />
      <Item name={t("종", "C")} value={price(bar.close)} />
      {change && <Item name={t("등락", "Chg")} value={signedPercent(change)} className={directionClass(change)} />}
      <Item name={t("거래량", "Vol")} value={compactVolume.format(bar.volume)} />
      {studies.averages.map(({ period, values }, position) => (
        <Item key={period} name={`MA${period}`} value={study(values)} swatch={(["bg-chart-1", "bg-chart-2", "bg-chart-3"] as const)[position % 3]} />
      ))}
      {studies.bollinger && <Item name={`BB${studies.bollinger.period}`} value={`${study(studies.bollinger.lower)} ~ ${study(studies.bollinger.upper)}`} swatch="bg-chart-4" />}
      {studies.rsi && <Item name={`RSI${studies.rsi.period}`} value={plain(studies.rsi.values)} swatch="bg-chart-1" />}
      {studies.macd && <Item name={`MACD${studies.macd.fast}`} value={`${plain(studies.macd.line)} / ${plain(studies.macd.signal)} / ${plain(studies.macd.histogram)}`} swatch="bg-chart-2" />}
      {averageCost !== null && <Item name={t("내 평균", "My cost")} value={price(averageCost)} />}
      {comparison && <Item name={comparison.label} value={other ? formatPrice(other, comparison.currency) : "—"} swatch="bg-foreground" />}
    </dl>
  );
}

function Item({ name, value, swatch, className }: { name: string; value?: string; swatch?: string; className?: string }) {
  return (
    <div className="flex items-center gap-1 whitespace-nowrap">
      <dt className="flex items-center gap-1 text-muted-foreground">{swatch && <span aria-hidden className={`h-0.5 w-2.5 ${swatch}`} />}{name}</dt>
      {value !== undefined && <dd className={className ?? "text-foreground"}>{value}</dd>}
    </div>
  );
}

interface PriceMenuProps {
  price: string;
  x: number;
  y: number;
  currency: Currency;
  onUse: () => void;
  onLine: () => void;
  onClose: () => void;
}

/** Acts on the price under the pointer. It fills the ticket and never sends an order. */
function PriceMenu({ price, x, y, currency, onUse, onLine, onClose }: PriceMenuProps) {
  const t = useCopy();
  const items = [
    { label: t("주문서에 이 가격 넣기", "Use in the order ticket"), run: onUse },
    { label: t("이 가격에 수평선 긋기", "Draw a level here"), run: onLine },
    { label: t("가격 복사", "Copy price"), run: () => void navigator.clipboard?.writeText(price).catch(() => undefined) },
  ];
  return (
    <>
      <button type="button" aria-label={t("메뉴 닫기", "Close menu")} tabIndex={-1} className="absolute inset-0 z-20 cursor-default" onClick={onClose} onContextMenu={(event) => { event.preventDefault(); onClose(); }} />
      <div role="menu" aria-label={t("가격 메뉴", "Price menu")} data-testid="price-menu"
        className="absolute z-20 w-52 rounded-md border border-border-strong bg-surface py-1 shadow-lg"
        style={{ left: `min(${x}px, calc(100% - 13.5rem))`, top: `min(${y}px, calc(100% - 9rem))` }}>
        <p className="sl-tabular px-3 py-1 text-xs text-muted-foreground">{formatPrice(price, currency)} {currency}</p>
        {items.map(({ label, run }, index) => (
          <button key={label} type="button" role="menuitem" autoFocus={index === 0} className="block h-8 w-full px-3 text-left text-sm hover:bg-surface-muted focus-visible:bg-surface-muted"
            onClick={() => { run(); onClose(); }}>{label}</button>
        ))}
      </div>
    </>
  );
}
