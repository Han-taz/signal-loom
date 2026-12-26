"use client";

import Link from "next/link";
import { useCallback, useState, type FormEvent } from "react";

import { useSymbolName } from "@/components/frame/symbol-name";
import { useTrading } from "@/components/frame/trading";
import { MAX_RACERS } from "@/components/race/RaceTable";
import { Alert, Button, Input, ResourceView, SectionHeader, Select } from "@/components/ui";
import { useCopy, useI18n } from "@/design-system/i18n";
import { compareDecimal, shiftDecimal } from "@/lib/format";
import { describeFailure } from "@/lib/plain-error";
import { symbolsOf } from "@/lib/rule-outline";
import { orderCurrency } from "@/lib/risk-reason";
import { DecimalStringSchema, type Currency, type SymbolId } from "@/lib/schemas";
import type { CreateShadowArenaPayload } from "@/lib/shadow-api";
import { parseSymbolKey, symbolCode, symbolKey } from "@/lib/symbols";
import { usePolledResource } from "@/lib/trading/resource";
import { docFromGraph } from "@/lib/workflow-editor";
import type { WorkflowGraph } from "@/lib/workflow-schemas";

const MARKET: Record<Currency, { key: string; ko: string; en: string }> = {
  KRW: { key: "KRX:069500", ko: "코스피 200 (KODEX 200)", en: "KOSPI 200 (KODEX 200)" },
  USD: { key: "AMEX:SPY", ko: "S&P 500 (SPY)", en: "S&P 500 (SPY)" },
};

interface CreateRaceProps {
  onCreate: (payload: CreateShadowArenaPayload) => Promise<void>;
  onCancel?: () => void;
}

/** Any saved strategies of one currency, each with the same virtual cash and the same conditions. */
export function CreateRace({ onCreate, onCancel }: CreateRaceProps) {
  const { client } = useTrading();
  const t = useCopy();
  const load = useCallback((signal: AbortSignal) => client.listWorkflows(signal), [client]);
  const { resource, refresh } = usePolledResource(load, 0);
  return (
    <section className="space-y-3 rounded-lg border border-border bg-surface p-4">
      <SectionHeader title={t("새 경주", "New race")} hint={t("저장한 전략을 가상 돈으로 겨루게 합니다. 과거 시험과 달리 앞으로 나올 시세만 씁니다.", "Saved strategies compete with virtual money. Unlike a test on the past, only prices still to come count.")} />
      <ResourceView resource={resource} label={t("전략", "strategies")} onRetry={() => void refresh()}>
        {(graphs) => <RaceForm graphs={graphs} onCreate={onCreate} onCancel={onCancel} />}
      </ResourceView>
    </section>
  );
}

/** Inside an option only text can stand, so the code follows the name. */
function StockOption({ symbol }: { symbol: SymbolId }) {
  const { locale } = useI18n();
  const name = useSymbolName(symbol);
  return <>{name ? `${name} (${symbolCode(symbol, locale)})` : symbolCode(symbol, locale)}</>;
}

function RaceForm({ graphs, onCreate, onCancel }: CreateRaceProps & { graphs: readonly WorkflowGraph[] }) {
  const t = useCopy();
  const [currency, setCurrency] = useState<Currency>("KRW");
  const [ids, setIds] = useState<readonly string[]>([]);
  const [name, setName] = useState("");
  const [cash, setCash] = useState("");
  const [benchmark, setBenchmark] = useState("");
  const [days, setDays] = useState("45");
  const [fall, setFall] = useState("10");
  const [trades, setTrades] = useState("5");
  const [gain, setGain] = useState("0");
  const [beat, setBeat] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const traded = (graph: WorkflowGraph) => symbolsOf(docFromGraph(graph).nodes);
  const eligible = graphs.filter((graph) => traded(graph).length > 0 && traded(graph).every((symbol) => orderCurrency(symbol) === currency));
  const symbols = [...new Set(eligible.filter(({ id }) => ids.includes(id)).flatMap(traded).map(symbolKey))].filter((key) => key !== MARKET[currency].key);
  const start = cash || (currency === "KRW" ? "10,000,000" : "10,000");

  async function send(payload: CreateShadowArenaPayload) {
    setBusy(true);
    setError(null);
    try {
      await onCreate(payload);
    } catch (failure) {
      setError(describeFailure(failure));
      setBusy(false);
    }
  }
  function submit(event: FormEvent) {
    event.preventDefault();
    const money = DecimalStringSchema.safeParse(start.replaceAll(",", "").trim()).data;
    if (ids.length === 0) return setError(t("전략을 하나 이상 고르세요.", "Choose at least one strategy."));
    if (!money || compareDecimal(money, "0") <= 0) return setError(t("시작 금액은 0보다 큰 숫자여야 합니다.", "Starting cash must be a number above zero."));
    if (!/^\d+$/.test(days) || Number(days) < 1 || !/^\d+$/.test(trades)) return setError(t("거래일과 거래 수는 정수로 적으세요.", "Days and trades are whole numbers."));
    if (![fall, gain].every((raw) => DecimalStringSchema.safeParse(raw.trim()).success) || compareDecimal(fall, "0") <= 0 || compareDecimal(fall, "100") > 0) return setError(t("낙폭과 수익은 숫자(%)로 적으세요.", "The fall and the return are percentages."));
    void send({
      name: name.trim() || t("내 전략 경주", "My race"), currency, workflow_ids: [...ids], benchmark_symbol: parseSymbolKey(benchmark || MARKET[currency].key),
      ...(currency === "KRW" ? { initial_cash_krw: money } : { initial_cash_usd: money }),
      policy: { min_trading_days: Number(days), max_drawdown_pct: shiftDecimal(fall.trim(), -2), min_closed_trades: Number(trades), min_net_return_pct: shiftDecimal(gain.trim(), -2), require_beat_benchmark: beat },
    });
  }
  const label = "space-y-1 text-xs text-muted-foreground";
  return (
    <form onSubmit={submit} className="space-y-4">
      <div className="grid gap-3 [grid-template-columns:repeat(auto-fill,minmax(180px,1fr))]">
        <label className={label}>{t("이름", "Name")}<Input value={name} maxLength={128} placeholder={t("내 전략 경주", "My race")} onChange={({ target }) => setName(target.value)} /></label>
        <label className={label}>{t("시장", "Market")}<Select value={currency} onChange={({ target }) => { setCurrency(target.value === "USD" ? "USD" : "KRW"); setIds([]); setCash(""); setBenchmark(""); }}><option value="KRW">{t("국내 (원)", "Korea (KRW)")}</option><option value="USD">{t("미국 (달러)", "US (USD)")}</option></Select></label>
        <label className={label}>{t("각자 시작 금액", "Starting cash for each")}<Input inputMode="decimal" value={start} onChange={({ target }) => setCash(target.value)} /></label>
        <label className={label}>{t("비교할 보유 종목", "Baseline to hold")}<Select value={benchmark || MARKET[currency].key} onChange={({ target }) => setBenchmark(target.value)}><option value={MARKET[currency].key}>{t(MARKET[currency].ko, MARKET[currency].en)}</option>{symbols.map((key) => <option key={key} value={key}>{parseSymbolKey(key) && <StockOption symbol={parseSymbolKey(key)!} />}</option>)}</Select></label>
      </div>
      <fieldset>
        <legend className="mb-1.5 text-xs text-muted-foreground">{t(`참가할 전략 (${ids.length}/${MAX_RACERS})`, `Strategies (${ids.length}/${MAX_RACERS})`)}</legend>
        {eligible.length === 0 ? <p className="text-sm">{t("이 시장의 저장한 전략이 없습니다.", "No saved strategy for this market.")} <Link href="/strategies/new" className="underline">{t("새 전략 만들기", "Make one")}</Link></p> : (
          <div className="flex max-h-44 flex-wrap gap-x-5 gap-y-1.5 overflow-y-auto">
            {eligible.map((graph) => <label key={graph.id} className="inline-flex items-center gap-1.5 text-sm"><input type="checkbox" checked={ids.includes(graph.id)} disabled={!ids.includes(graph.id) && ids.length >= MAX_RACERS} onChange={() => setIds((current) => current.includes(graph.id) ? current.filter((id) => id !== graph.id) : [...current, graph.id])} />{graph.name}</label>)}
          </div>
        )}
      </fieldset>
      <details>
        <summary className="text-sm">{t("운용으로 넘기는 조건", "Conditions for promotion")} <span className="text-xs text-muted-foreground">{t(`거래일 ${days}일, 낙폭 ${fall}% 이하, 거래 ${trades}회, 수익 ${gain}% 초과`, `${days} days, fall up to ${fall}%, ${trades} trades, above ${gain}%`)}</span></summary>
        <div className="mt-2 grid gap-3 [grid-template-columns:repeat(auto-fill,minmax(150px,1fr))]">
          <label className={label}>{t("관찰할 거래일", "Trading days")}<Input inputMode="numeric" value={days} onChange={({ target }) => setDays(target.value)} /></label>
          <label className={label}>{t("최대 낙폭 한도 (%)", "Largest fall (%)")}<Input inputMode="decimal" value={fall} onChange={({ target }) => setFall(target.value)} /></label>
          <label className={label}>{t("끝난 거래 수", "Closed trades")}<Input inputMode="numeric" value={trades} onChange={({ target }) => setTrades(target.value)} /></label>
          <label className={label}>{t("넘어야 할 수익 (%)", "Return to exceed (%)")}<Input inputMode="decimal" value={gain} onChange={({ target }) => setGain(target.value)} /></label>
          <label className="flex items-center gap-1.5 self-end pb-2 text-sm"><input type="checkbox" checked={beat} onChange={({ target }) => setBeat(target.checked)} />{t("보유보다 나아야 함", "Must beat holding")}</label>
        </div>
      </details>
      {error && <Alert role="alert" tone="error">{t("경주를 만들지 못했습니다", "Could not create the race")}: {error}</Alert>}
      <div className="flex flex-wrap gap-2">
        <Button type="submit" disabled={busy}>{busy ? t("만드는 중", "Creating") : t("경주 시작", "Start the race")}</Button>
        {onCancel ? <Button type="button" variant="outline" onClick={onCancel}>{t("취소", "Cancel")}</Button>
          : <Button type="button" variant="outline" disabled={busy} onClick={() => void send({ starter_preset: "kr_samsung_race" })}>{t("예시로 시작 (삼성전자 전략 3개)", "Start the example (three Samsung strategies)")}</Button>}
      </div>
    </form>
  );
}
