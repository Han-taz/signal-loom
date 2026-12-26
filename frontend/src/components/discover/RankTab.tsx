"use client";

import { X } from "lucide-react";
import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";
import { z } from "zod";

import { byDecimal, SymbolCell } from "@/components/dock/cells";
import { RowActions } from "@/components/discover/RowActions";
import { SymbolLabel } from "@/components/frame/symbol-name";
import { SymbolSearch } from "@/components/frame/SymbolSearch";
import { useTrading } from "@/components/frame/trading";
import { Alert, Button, DataTable, EmptyState, ErrorState, LoadingState, Select, type DataColumn } from "@/components/ui";
import { useWatchlist } from "@/components/watch/use-watchlist";
import { useCopy } from "@/design-system/i18n";
import { ApiRequestError } from "@/lib/api";
import { percent, signedPercent } from "@/lib/format";
import { describeFailure, describeStoredError, pageLocale } from "@/lib/plain-error";
import { equalWeights, previewRank, RANK_FACTORS, RANK_SIZE, type RankConfig, type RankedSymbol, type RankFactorKind, type RankPreview } from "@/lib/rank-preview";
import { SymbolSchema, type SymbolId } from "@/lib/schemas";
import { isKoreanSymbol, sameSymbol, symbolKey } from "@/lib/symbols";
import { resourceData } from "@/lib/trading/resource";
import { readPref, writePref } from "@/lib/viewer-prefs";
import { WorkflowGraphSchema, type BackfillJob } from "@/lib/workflow-schemas";

type Market = "kr" | "us";
const LOOKBACKS = [60, 120, 200, 252] as const;
const STARTER = 30;

type State =
  | { kind: "idle" | "running" }
  | { kind: "ready"; config: RankConfig; result: RankPreview }
  | { kind: "failed"; message: string; unsupported: boolean };

const KeptFormSchema = z.object({
  market: z.enum(["kr", "us"]),
  lists: z.object({ kr: z.array(SymbolSchema), us: z.array(SymbolSchema) }),
  factors: z.record(z.enum(RANK_FACTORS), z.number().int()),
});

const messageOf = (error: unknown) => {
  if (pageLocale() === "en" && error instanceof ApiRequestError && Array.isArray(error.detail) && error.detail.length > 0) return error.detail.join(" ");
  return describeFailure(error);
};

/** 순위 매기기. Orders a list of symbols by price measures, the way a ranking strategy would today. */
export function RankTab() {
  const { client, account } = useTrading();
  const watchlist = useWatchlist();
  const t = useCopy();
  // Building a list of 30 takes a while, and loading its prices takes minutes, so both outlive the screen.
  const [market, setMarket] = useState<Market>("kr");
  const [lists, setLists] = useState<Record<Market, SymbolId[]>>({ kr: [], us: [] });
  const [factors, setFactors] = useState<Partial<Record<RankFactorKind, number>>>({ momentum: 252 });
  // Read after the first render, which must match the server's. Nothing is written before that.
  const [restored, setRestored] = useState(false);
  useEffect(() => {
    const kept = readPref("rank.form", KeptFormSchema);
    if (kept) {
      setMarket(kept.market);
      setLists(kept.lists);
      setFactors(kept.factors);
    }
    setRestored(true);
  }, []);
  useEffect(() => { if (restored) writePref("rank.form", { market, lists, factors }); }, [factors, lists, market, restored]);
  const [top, setTop] = useState(5);
  const [cadence, setCadence] = useState<RankConfig["cadence"]>("monthly");
  const [weighting, setWeighting] = useState<RankConfig["weighting"]>("equal");
  const [positiveOnly, setPositiveOnly] = useState(false);
  const [state, setState] = useState<State>({ kind: "idle" });
  const [listError, setListError] = useState<string | null>(null);
  const request = useRef<AbortController | null>(null);
  useEffect(() => () => request.current?.abort(), []);

  const symbols = lists[market];
  const chosen = RANK_FACTORS.flatMap((kind) => factors[kind] === undefined ? [] : [{ kind, lookback: factors[kind] }]);
  const inMarket = (symbol: SymbolId) => isKoreanSymbol(symbol) === (market === "kr");
  const held = (resourceData(account)?.positions ?? []).map(({ symbol }) => symbol).filter(inMarket);
  const watched = watchlist.symbols.filter(inMarket);
  const problem = symbols.length < RANK_SIZE.min ? t(`종목을 ${RANK_SIZE.min}개 이상 넣으세요`, `Add at least ${RANK_SIZE.min} symbols`)
    : chosen.length === 0 ? t("기준을 하나 이상 고르세요", "Choose at least one measure")
      : top > symbols.length ? t("고를 종목 수가 목록보다 많습니다", "More to pick than there are symbols") : null;

  function add(found: readonly SymbolId[]) {
    setLists((current) => {
      const fresh = found.filter((symbol) => !current[market].some((item) => sameSymbol(item, symbol)));
      return { ...current, [market]: [...current[market], ...fresh].slice(0, RANK_SIZE.max) };
    });
  }
  async function addStarter() {
    setListError(null);
    try {
      const { items } = await client.searchSymbols("", { market, assetType: "stock", limit: STARTER });
      add(items.map(({ symbol }) => symbol));
    } catch (error) {
      setListError(messageOf(error));
    }
  }

  async function run() {
    if (problem) return;
    request.current?.abort();
    const controller = new AbortController();
    request.current = controller;
    const weights = equalWeights(chosen.length);
    const config: RankConfig = {
      symbols,
      // The last month is left out of momentum, because sharp recent moves tend to reverse.
      factors: chosen.map(({ kind, lookback }, index) => ({ kind, lookback, skip_recent: kind === "momentum" ? 21 : 0, weight: weights[index] ?? "0" })),
      top_n: top, keep_rank: Math.min(symbols.length, top + Math.ceil(top / 2)), cadence, weighting,
      require_positive_momentum: positiveOnly && factors.momentum !== undefined,
      order_kind: "market",
    };
    setState({ kind: "running" });
    try {
      const result = await previewRank(config, controller.signal);
      if (!controller.signal.aborted) setState({ kind: "ready", config, result });
    } catch (error) {
      if (!controller.signal.aborted) setState({ kind: "failed", message: messageOf(error), unsupported: error instanceof ApiRequestError && (error.status === 404 || error.status === 405) });
    }
  }

  const names: Record<RankFactorKind, [string, string]> = {
    momentum: [t("오른 폭", "Gain"), t("기간 동안 많이 오른 순서입니다. 최근 한 달은 뺍니다.", "Largest gain over the period, without the last month.")],
    low_volatility: [t("덜 흔들림", "Calm"), t("하루 변동이 작은 순서입니다.", "Smallest daily moves first.")],
    drawdown: [t("고점에 가까움", "Near its high"), t("기간 최고가에서 덜 내려온 순서입니다.", "Closest to the highest price of the period.")],
    trend_distance: [t("평균보다 위", "Above average"), t("이동평균보다 높이 있는 순서입니다.", "Furthest above the moving average.")],
  };

  return (
    <div className="sl-screen">
      <section aria-label={t("순위 매기기", "Rank")} className="rounded-lg border border-border bg-surface">
        <form onSubmit={(event) => { event.preventDefault(); void run(); }}>
          <div className="space-y-2 border-b border-border p-3">
            <div className="flex flex-wrap items-center gap-2">
              <Select className="w-auto" aria-label={t("시장", "Market")} value={market} onChange={({ target }) => { setMarket(target.value === "us" ? "us" : "kr"); setState({ kind: "idle" }); }}>
                <option value="kr">{t("국내", "Korea")}</option><option value="us">{t("미국", "US")}</option>
              </Select>
              <div className="w-60"><SymbolSearch label={t("순위에 넣을 종목", "Symbol to rank")} placeholder={t("종목 추가", "Add a symbol")} onSelect={(symbol) => {
                if (inMarket(symbol)) { setListError(null); add([symbol]); }
                else setListError(t("국내와 미국 종목은 함께 순위를 매길 수 없습니다. 통화가 달라 수익률을 비교할 수 없습니다.", "Korean and US symbols cannot share a ranking, because their currencies differ."));
              }} /></div>
              <Button size="sm" variant="outline" onClick={() => void addStarter()} type="button">{t(`많이 찾는 종목 ${STARTER}개`, `${STARTER} popular symbols`)}</Button>
              {held.length > 0 && <Button size="sm" variant="outline" type="button" onClick={() => add(held)}>{t(`보유 종목 ${held.length}개`, `${held.length} held`)}</Button>}
              {watched.length > 0 && <Button size="sm" variant="outline" type="button" onClick={() => add(watched)}>{t(`관심 종목 ${watched.length}개`, `${watched.length} watched`)}</Button>}
              <span className="sl-tabular ml-auto text-xs text-muted-foreground">{t(`${symbols.length} / ${RANK_SIZE.max}개`, `${symbols.length} / ${RANK_SIZE.max}`)}</span>
              {symbols.length > 0 && <Button size="sm" variant="ghost" type="button" onClick={() => setLists((current) => ({ ...current, [market]: [] }))}>{t("비우기", "Clear")}</Button>}
            </div>
            {listError && <p role="alert" className="text-xs text-warning-text">{listError}</p>}
            {symbols.length > 0 && (
              <ul aria-label={t("순위에 넣은 종목", "Symbols to rank")} className="flex max-h-24 flex-wrap gap-1 overflow-y-auto">
                {symbols.map((symbol) => (
                  <li key={symbolKey(symbol)} className="inline-flex items-center gap-1 rounded-sm border border-border px-1.5 text-xs">
                    <SymbolLabel symbol={symbol} />
                    <button type="button" aria-label={t(`${symbol.ticker} 빼기`, `Remove ${symbol.ticker}`)} className="p-1 text-muted-foreground hover:text-foreground"
                      onClick={() => setLists((current) => ({ ...current, [market]: current[market].filter((item) => !sameSymbol(item, symbol)) }))}><X size={12} aria-hidden /></button>
                  </li>
                ))}
              </ul>
            )}
          </div>
          <fieldset className="grid gap-x-6 gap-y-1.5 border-b border-border p-3 @3xl:grid-cols-2">
            <legend className="sr-only">{t("순위 기준", "Measures")}</legend>
            {RANK_FACTORS.map((kind) => (
              <div key={kind} className="flex items-center gap-2 text-sm">
                <label className="flex min-w-0 flex-1 items-baseline gap-2">
                  <input type="checkbox" checked={factors[kind] !== undefined} onChange={({ target }) => setFactors((current) => ({ ...current, [kind]: target.checked ? 120 : undefined }))} />
                  <span className="shrink-0 font-medium">{names[kind][0]}</span><span className="text-xs text-muted-foreground">{names[kind][1]}</span>
                </label>
                <Select className="h-7 w-auto" aria-label={t(`${names[kind][0]} 기간`, `${names[kind][0]} period`)} disabled={factors[kind] === undefined} value={factors[kind] ?? 120}
                  onChange={({ target }) => setFactors((current) => ({ ...current, [kind]: Number(target.value) }))}>
                  {LOOKBACKS.map((days) => <option key={days} value={days}>{days === 252 ? t("1년", "1 year") : t(`${days}일`, `${days} days`)}</option>)}
                </Select>
              </div>
            ))}
          </fieldset>
          <div className="flex flex-wrap items-center gap-2 p-3 text-sm">
            <Select className="w-auto" aria-label={t("고를 종목 수", "How many to pick")} value={top} onChange={({ target }) => setTop(Number(target.value))}>
              {[1, 2, 3, 5, 10, 15, 20].map((count) => <option key={count} value={count}>{t(`위에서 ${count}개 고르기`, `Pick the top ${count}`)}</option>)}
            </Select>
            <Select className="w-auto" aria-label={t("바꾸는 주기", "Rebalance")} value={cadence} onChange={({ target }) => setCadence(target.value === "weekly" || target.value === "quarterly" ? target.value : "monthly")}>
              <option value="weekly">{t("매주 바꾸기", "Weekly")}</option><option value="monthly">{t("매달 바꾸기", "Monthly")}</option><option value="quarterly">{t("분기마다 바꾸기", "Quarterly")}</option>
            </Select>
            <Select className="w-auto" aria-label={t("비중", "Weights")} value={weighting} onChange={({ target }) => setWeighting(target.value === "inverse_volatility" ? "inverse_volatility" : "equal")}>
              <option value="equal">{t("같은 비중", "Equal weights")}</option><option value="inverse_volatility">{t("덜 흔들릴수록 크게", "More in calmer symbols")}</option>
            </Select>
            <label className={`flex items-center gap-1.5 text-xs ${factors.momentum === undefined ? "text-muted-foreground" : ""}`}>
              <input type="checkbox" checked={positiveOnly && factors.momentum !== undefined} disabled={factors.momentum === undefined} onChange={({ target }) => setPositiveOnly(target.checked)} />{t("오른 종목만 고르기", "Only symbols that rose")}
            </label>
            <span className="ml-auto text-xs text-muted-foreground">{problem}</span>
            <Button type="submit" disabled={problem !== null || state.kind === "running"} data-testid="run-rank">{state.kind === "running" ? t("계산 중", "Working") : t("순위 보기", "Rank")}</Button>
          </div>
        </form>
        <div className="border-t-2 border-border-strong">
          {state.kind === "idle" && <EmptyState title={t("아직 계산하지 않았습니다", "Nothing ranked yet")} detail={t("종목과 기준을 정하고 '순위 보기'를 누르세요. 서버에 저장된 일봉만 씁니다.", "Choose symbols and measures, then press Rank. Only daily prices stored on the server are used.")} />}
          {state.kind === "running" && <LoadingState title={t("순위를 계산하는 중", "Ranking")} />}
          {state.kind === "failed" && <ErrorState title={state.unsupported ? t("이 서버는 순위 계산을 지원하지 않습니다", "This server cannot rank yet") : t("순위를 계산하지 못했습니다", "The ranking failed")} detail={state.message} onRetry={() => void run()} />}
          {state.kind === "ready" && <Ranking config={state.config} result={state.result} names={names} onLoaded={() => void run()} />}
        </div>
      </section>
    </div>
  );
}

/** Below this share of scored symbols the order says more about the stored prices than about the symbols. */
const USABLE_SHARE = 0.7;

interface RankingProps { config: RankConfig; result: RankPreview; names: Record<RankFactorKind, [string, string]>; onLoaded: () => void }

function Ranking({ config, result, names, onLoaded }: RankingProps) {
  const t = useCopy();
  const unscored = result.symbols.filter(({ excluded }) => excluded === "no_bars" || excluded === "short_history");
  const scored = result.symbols.length - unscored.length;
  // Few scored symbols win by being the only ones that could be read.
  const usable = scored >= Math.max(config.top_n + 1, Math.ceil(result.symbols.length * USABLE_SHARE));
  const [shownAnyway, setShownAnyway] = useState(false);
  const gain = config.factors.findIndex(({ kind }) => kind === "momentum");
  const fallen = gain < 0 ? 0 : result.symbols.filter(({ target_weight, values }) => target_weight !== null && values[gain]?.startsWith("-") && /[1-9]/.test(values[gain])).length;
  const reasons = { no_bars: t("저장된 일봉 없음", "no stored prices"), short_history: t("일봉이 모자람", "too few prices"), negative_momentum: t("오르지 않아 제외", "left out, did not rise") };
  const columns: DataColumn<RankedSymbol>[] = [
    { id: "rank", header: t("순위", "Rank"), align: "end", cell: ({ rank }) => rank ?? "—", compare: (a, b) => (b.rank ?? 999) - (a.rank ?? 999) },
    { id: "symbol", title: true, grow: true, header: t("종목", "Symbol"), cell: ({ symbol, excluded }) => <><SymbolCell symbol={symbol} />{excluded && <span className="ml-2 text-xs text-warning-text">{reasons[excluded]}</span>}</> },
    ...config.factors.map(({ kind, lookback }, index): DataColumn<RankedSymbol> => ({
      id: kind, header: `${names[kind][0]} (${lookback === 252 ? t("1년", "1y") : t(`${lookback}일`, `${lookback}d`)})`, align: "end",
      // The server negates volatility so that higher is always better.
      cell: ({ values }) => { const value = values[index]; return value === undefined ? "—" : kind === "low_volatility" ? percent(value.replace(/^-/, ""), 1) : signedPercent(value, 1); },
      compare: byDecimal(({ values }) => values[index] ?? null),
    })),
    { id: "weight", header: t("비중", "Weight"), align: "end", cell: ({ target_weight }) => target_weight === null ? <span className="text-muted-foreground">{t("안 고름", "not picked")}</span> : <strong className="font-semibold">{percent(target_weight, 1)}</strong>, compare: byDecimal(({ target_weight }) => target_weight) },
    { id: "actions", header: t("동작", "Actions"), align: "end", actions: true, cell: ({ symbol, rank }) => <RowActions ticket={{ symbol, side: "buy", rationale: rank ? t(`순위 매기기 ${rank}위`, `Ranked ${rank}`) : "" }} /> },
  ];
  const table = <div className="overflow-x-auto"><DataTable label={t("순위", "Ranking")} rows={result.symbols} columns={columns} rowKey={({ symbol }) => symbolKey(symbol)} /></div>;
  if (!usable) {
    return (
      <>
        <div className="space-y-1 px-3 pt-4 text-center" data-testid="rank-unusable">
          <p className="text-sm font-medium">{t(`${result.symbols.length}종목 중 ${scored}종목만 시세가 있어 순위로 쓸 수 없습니다`, `Only ${scored} of ${result.symbols.length} symbols have prices, so this is no ranking`)}</p>
          <p className="text-xs text-muted-foreground">{t("남은 종목이 좋아서가 아니라 시세가 있어서 뽑히게 됩니다. 일봉을 먼저 불러오면 저절로 다시 계산합니다.", "The rest would win only because their prices are stored. Load the daily prices first, and it ranks again by itself.")}</p>
        </div>
        <LoadPrices symbols={unscored.map(({ symbol }) => symbol)} config={config} onLoaded={onLoaded} />
        <p className="px-3 pb-3 text-center"><button type="button" className="text-xs text-muted-foreground underline underline-offset-2" aria-expanded={shownAnyway} onClick={() => setShownAnyway(!shownAnyway)}>{shownAnyway ? t("숨기기", "Hide") : t("그래도 계산된 값 보기", "Show the values anyway")}</button></p>
        {shownAnyway && table}
      </>
    );
  }
  return (
    <>
      <div className="flex flex-wrap items-center gap-x-3 gap-y-2 border-b border-border px-3 py-2">
        <p className="sl-tabular min-w-0 flex-1 basis-72 text-xs text-muted-foreground">
          {result.ranked_on ? t(`${result.ranked_on} 종가로 매긴 순위입니다. 전략은 ${result.period_start}에 시작한 기간 동안 이 순위를 씁니다.`, `Ranked at the close of ${result.ranked_on}. A strategy uses it for the period that began on ${result.period_start}.`)
            : t("저장된 일봉이 없어 순위를 매길 수 없습니다.", "No stored prices to rank.")}{" "}
          {t("지금 상장된 종목만 들어 있어 과거 성과를 좋게 보이게 합니다.", "Only symbols listed today are included, which flatters past results.")}
        </p>
        <SaveRanking key={JSON.stringify(config)} config={config} names={names} disabled={result.symbols.every(({ target_weight }) => target_weight === null)} />
      </div>
      {unscored.length > 0 && <LoadPrices symbols={unscored.map(({ symbol }) => symbol)} config={config} onLoaded={onLoaded} />}
      {fallen > 0 && <p className="border-b border-border px-3 py-1.5 text-xs text-warning-text">{t(`고른 종목 중 ${fallen}종목은 그 기간에 내렸습니다. 나머지보다 덜 내렸을 뿐입니다. ‘오른 종목만 고르기’를 켜면 빠집니다.`, `${fallen} of the picks fell over the period, only less than the others. “Only symbols that rose” leaves them out.`)}</p>}
      {table}
    </>
  );
}

const POLL_MS = 1500;
/** The download that is under way, so that the screen finds it again. */
const LOADING_JOB = "rank.loading";
/** Calendar days that hold the longest lookback plus the current quarter. */
const historyStart = (config: RankConfig, now: Date): string => {
  const sessions = Math.max(60, ...config.factors.map(({ lookback, skip_recent }) => lookback + skip_recent)) + 66;
  return new Date(now.getTime() - Math.ceil(sessions * 1.5) * 86_400_000).toISOString().slice(0, 10);
};

function LoadPrices({ symbols, config, onLoaded }: { symbols: SymbolId[]; config: RankConfig; onLoaded: () => void }) {
  const { client } = useTrading();
  const t = useCopy();
  const [job, setJob] = useState<BackfillJob | null>(null);
  const [error, setError] = useState<string | null>(null);
  const controller = useRef<AbortController | null>(null);
  useEffect(() => () => controller.current?.abort(), []);
  const done = useRef(onLoaded);
  done.current = onLoaded;
  const running = job?.state === "queued" || job?.state === "running";
  const minutes = job?.eta_seconds ? Math.ceil(job.eta_seconds / 60) : null;

  const follow = useCallback(async (read: (signal: AbortSignal) => Promise<BackfillJob>) => {
    controller.current?.abort();
    const abort = new AbortController();
    controller.current = abort;
    setError(null);
    try {
      let next = await read(abort.signal);
      if (abort.signal.aborted) return;
      setJob(next);
      writePref(LOADING_JOB, next.job_id);
      while (next.state === "queued" || next.state === "running") {
        await new Promise((resolve) => window.setTimeout(resolve, POLL_MS));
        if (abort.signal.aborted) return;
        next = await client.getHistoryBackfill(next.job_id, abort.signal);
        setJob(next);
      }
      writePref(LOADING_JOB, null);
      if (next.state === "succeeded") done.current();
      else if (next.state === "failed") setError(describeStoredError(next.symbols.find(({ error: cause }) => cause)?.error));
    } catch (failure) {
      if (!abort.signal.aborted) {
        setJob(null);
        writePref(LOADING_JOB, null);
        setError(messageOf(failure));
      }
    }
  }, [client]);
  // The server goes on loading while this screen is closed.
  useEffect(() => {
    const known = readPref(LOADING_JOB, z.string());
    if (known) void follow((signal) => client.getHistoryBackfill(known, signal));
  }, [client, follow]);
  const start = () => follow((signal) => client.startHistoryBackfill(symbols, historyStart(config, new Date()), signal));
  async function cancel() {
    if (!job) return;
    controller.current?.abort();
    setJob(null);
    writePref(LOADING_JOB, null);
    try {
      await client.cancelHistoryBackfill(job.job_id);
    } catch (failure) {
      setError(messageOf(failure));
    }
  }
  return (
    <Alert tone="warning" className="m-2 flex flex-wrap items-center gap-2 text-xs">
      <span className="flex-1 basis-60" role="status">
        {running && job ? job.paused ? t("장중이라 기다리는 중입니다. 장이 끝나면 이어서 불러옵니다.", "Waiting for the market to close before loading.") : t(`일봉을 불러오는 중 ${job.done_requests} / ${job.total_requests}${minutes ? `, 약 ${minutes}분 남음` : ""}`, `Loading prices ${job.done_requests} / ${job.total_requests}${minutes ? `, about ${minutes} min left` : ""}`)
          : error ? `${t("일봉을 불러오지 못했습니다", "Prices could not be loaded")}: ${error}`
            : t(`${symbols.length}개 종목은 저장된 일봉이 없거나 모자라 순위에서 빠졌습니다.`, `${symbols.length} symbols have no or too few stored prices and were left out.`)}
      </span>
      {running ? <Button size="sm" variant="outline" onClick={() => void cancel()}>{t("그만두기", "Cancel")}</Button> : <Button size="sm" variant="outline" onClick={() => void start()}>{t(`${symbols.length}종목 일봉 불러오기`, `Load prices of ${symbols.length}`)}</Button>}
    </Alert>
  );
}

/** Saves the ranking as a new strategy. Every save is a new one, so nothing is ever replaced. */
function SaveRanking({ config, names, disabled }: { config: RankConfig; names: RankingProps["names"]; disabled: boolean }) {
  const { client } = useTrading();
  const t = useCopy();
  const [state, setState] = useState<{ kind: "idle" | "saving" } | { kind: "saved"; id: string } | { kind: "failed"; message: string }>({ kind: "idle" });
  async function save() {
    setState({ kind: "saving" });
    try {
      const saved = await client.saveWorkflow(WorkflowGraphSchema.parse({
        schema_version: 1, id: `rank-${crypto.randomUUID().slice(0, 8)}`,
        name: t(`${config.symbols.length}종목 중 ${config.factors.map(({ kind }) => names[kind][0]).join("·")} 상위 ${config.top_n}`, `Top ${config.top_n} of ${config.symbols.length} by ${config.factors.map(({ kind }) => names[kind][0]).join(", ")}`),
        execution_policy: "APPROVAL_REQUIRED",
        nodes: [{ id: "rank", type: "universe_rank", config, ui_position: { x: 320, y: 120 } }], edges: [],
      }), undefined, 0);
      setState({ kind: "saved", id: saved.id });
    } catch (error) {
      setState({ kind: "failed", message: messageOf(error) });
    }
  }
  if (state.kind === "saved") {
    return <p role="status" className="text-xs text-success-text">{t("전략을 저장했습니다. 주문 전에 항상 승인을 받습니다.", "Saved. It always asks before ordering.")} <Link className="underline" href={`/strategies/${encodeURIComponent(state.id)}`}>{t("전략 열기", "Open strategy")}</Link></p>;
  }
  return (
    <>
      {state.kind === "failed" && <p role="alert" className="text-xs text-warning-text">{t("저장하지 못했습니다", "Not saved")}: {state.message}</p>}
      <Button size="sm" disabled={disabled || state.kind === "saving"} onClick={() => void save()}>{state.kind === "saving" ? t("저장 중", "Saving") : t("이 순위로 전략 만들기", "Make this a strategy")}</Button>
    </>
  );
}
