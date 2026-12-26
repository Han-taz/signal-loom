"use client";

import { RefreshCw, X } from "lucide-react";
import { useCallback, useState } from "react";

import { byDecimal, byText, SymbolCell, TimeCell } from "@/components/dock/cells";
import { RowActions } from "@/components/discover/RowActions";
import { SIGNAL_NAMES } from "@/components/discover/signal-kinds";
import { useRadar } from "@/components/discover/use-radar";
import { useRevealPanel } from "@/components/discover/use-reveal-panel";
import type { TicketRequest } from "@/components/frame/workbench";
import { Alert, Button, DataTable, EmptyState, ResourceView, SectionHeader, Select, StateBadge, type DataColumn } from "@/components/ui";
import { useCopy, useI18n } from "@/design-system/i18n";
import { directionClass, formatAmount, formatPrice, percent, roundDecimal, signedPercent } from "@/lib/format";
import { getEvidenceSnapshot } from "@/lib/radar-api";
import {
  RadarSignalKindSchema, type ConditionEvaluation, type EvidenceSnapshot, type RadarBriefingResponse, type RadarScanScope, type RadarSignal, type RadarSignalKind,
} from "@/lib/radar-schemas";
import { symbolKey } from "@/lib/symbols";
import { usePolledResource } from "@/lib/trading/resource";

/** The server refuses this strategy ID in LIVE mode, so an order from a signal stays practice. */
const PRACTICE_STRATEGY = "radar-practice-1share";

type MarketFilter = "all" | "kr" | "us";
const signalKey = (signal: RadarSignal) => `${symbolKey(signal.symbol)}:${signal.signal_kind}`;
const currencyOf = ({ market }: RadarSignal) => market === "kr" ? "KRW" as const : "USD" as const;

function useSignalTicket(): (signal: RadarSignal) => TicketRequest {
  const { locale } = useI18n();
  const t = useCopy();
  return (signal) => ({
    symbol: signal.symbol,
    name: locale === "ko" ? signal.name_ko : signal.name_en,
    side: "buy",
    quantity: "1",
    strategyId: PRACTICE_STRATEGY,
    rationale: `${t("발굴 신호", "Discover signal")}: ${SIGNAL_NAMES[signal.signal_kind][locale]}`,
  });
}

/** 조건 검색. Symbols whose daily prices met one of seven fixed conditions in the last scan. */
export function SignalsTab() {
  const { locale } = useI18n();
  const t = useCopy();
  const radar = useRadar();
  const ticketFor = useSignalTicket();
  const [market, setMarket] = useState<MarketFilter>("all");
  const [kind, setKind] = useState<RadarSignalKind | "all">("all");
  const [scope, setScope] = useState<RadarScanScope>("tier1");
  const [open, setOpen] = useState<RadarSignal | null>(null);
  const detail = useRevealPanel(open);

  const columns: DataColumn<RadarSignal>[] = [
    { id: "symbol", title: true, header: t("종목", "Symbol"), cell: ({ symbol }) => <SymbolCell symbol={symbol} />, compare: byText(({ symbol }) => symbolKey(symbol)) },
    { id: "kind", header: t("조건", "Condition"), cell: (row) => <span title={t(SIGNAL_NAMES[row.signal_kind].meaningKo, SIGNAL_NAMES[row.signal_kind].meaningEn)}>{SIGNAL_NAMES[row.signal_kind][locale]}</span>, compare: byText(({ signal_kind }) => signal_kind) },
    { id: "score", header: t("충족 정도", "Strength"), align: "end", cell: ({ score }) => roundDecimal(score, 0), compare: byDecimal(({ score }) => score) },
    { id: "price", header: t("종가", "Close"), align: "end", cell: (row) => formatPrice(row.latest_close, currencyOf(row)) },
    { id: "change", header: t("하루 변동", "1 day"), align: "end", cell: ({ change_1d_pct }) => <span className={directionClass(change_1d_pct)}>{signedPercent(change_1d_pct)}</span>, compare: byDecimal(({ change_1d_pct }) => change_1d_pct) },
    { id: "date", header: t("시세 날짜", "Price date"), cell: (row) => <span className={row.is_stale ? "text-warning-text" : "text-muted-foreground"}>{row.latest_bar_date || "—"}{row.is_stale && t(" 오래됨", " old")}</span>, compare: byText(({ latest_bar_date }) => latest_bar_date) },
    { id: "why", header: t("내용", "What happened"), grow: true, cell: ({ headline_ko, name_ko }) => <span data-original lang="ko" title={headline_ko} className="text-muted-foreground">{headline_ko.replace(`${name_ko}, `, "")}</span> },
    { id: "actions", header: t("동작", "Actions"), align: "end", actions: true, cell: (row) => <RowActions ticket={ticketFor(row)} technique={row.recommended_technique} /> },
  ];

  return (
    <div className="sl-screen">
      <section aria-label={t("조건 검색", "Signals")} className="rounded-lg border border-border bg-surface">
        <div className="flex flex-wrap items-center gap-2 border-b border-border p-2">
          <Select className="w-auto" aria-label={t("시장", "Market")} value={market} onChange={({ target: { value } }) => setMarket(value === "kr" || value === "us" ? value : "all")}>
            <option value="all">{t("모든 시장", "All markets")}</option><option value="kr">{t("국내", "Korea")}</option><option value="us">{t("미국", "US")}</option>
          </Select>
          <Select className="w-auto" aria-label={t("조건", "Condition")} value={kind} onChange={({ target: { value } }) => setKind(RadarSignalKindSchema.safeParse(value).data ?? "all")}>
            <option value="all">{t("모든 조건", "All conditions")}</option>
            {RadarSignalKindSchema.options.map((id) => <option key={id} value={id}>{SIGNAL_NAMES[id][locale]}</option>)}
          </Select>
          <span className="ml-auto flex items-center gap-2">
            <Select className="w-auto" aria-label={t("검색 범위", "Scan range")} value={scope} disabled={radar.scanning} onChange={({ target: { value } }) => setScope(value === "kr" || value === "us" || value === "full" ? value : "tier1")}>
              <option value="tier1">{t("주요 종목 (1~2분)", "Main symbols (1-2 min)")}</option>
              <option value="kr">{t("국내 전체 목록", "All listed: Korea")}</option>
              <option value="us">{t("미국 전체 목록", "All listed: US")}</option>
              <option value="full">{t("국내와 미국 모두", "Korea and US")}</option>
            </Select>
            <Button size="sm" className="h-8" data-testid="radar-scan" disabled={radar.scanning} onClick={() => void radar.startScan(scope)}>
              <RefreshCw size={14} aria-hidden className={radar.scanning ? "animate-spin" : ""} />{radar.scanning ? t("검색 중", "Scanning") : t("지금 검색", "Scan now")}
            </Button>
          </span>
        </div>
        {radar.failure && (
          <Alert role="alert" tone="warning" className="m-2 text-xs">
            {radar.failure.kind === "lost" ? t("1분 동안 서버의 답이 없어 검색이 계속되는지 알 수 없습니다. 끝나면 이 목록이 바뀝니다.", "The server has not answered for a minute, so it is unknown whether the scan goes on. This list changes when it ends.")
              : `${t("검색을 시작하지 못했습니다", "The scan did not start")}: ${radar.failure.message}`}
          </Alert>
        )}
        <ResourceView resource={radar.briefing} label={t("시장 신호", "market signals")} onRetry={() => void radar.refresh()}>
          {(data) => {
            const rows = data.signals.filter((signal) => (market === "all" || signal.market === market) && (kind === "all" || signal.signal_kind === kind));
            return (
              <>
                <ScanStatus data={data} scanning={radar.scanning} />
                {kind !== "all" && <p className="border-b border-border px-3 py-1.5 text-xs text-muted-foreground">{t(SIGNAL_NAMES[kind].meaningKo, SIGNAL_NAMES[kind].meaningEn)}</p>}
                <div className={`overflow-auto ${open ? "max-h-72" : ""}`}>
                  <DataTable label={t("찾은 종목", "Found symbols")} rows={rows} columns={columns} rowKey={signalKey} defaultSort={{ id: "score", direction: "desc" }}
                    onRowOpen={setOpen} selectedKey={open && signalKey(open)}
                    empty={data.scan === null && radar.scanning
                      ? <EmptyState title={t("처음 검색하는 중입니다", "The first scan is running")} detail={t("찾은 종목은 검색이 끝나면 한꺼번에 나옵니다. 다른 화면에 다녀와도 계속됩니다.", "Results appear together when it ends. It goes on while you are on another screen.")} />
                      : data.scan === null
                      ? <EmptyState title={t("아직 검색한 적이 없습니다", "No scan has run yet")} detail={t("'지금 검색'을 누르면 주요 종목의 일봉을 읽어 조건에 맞는 종목을 찾습니다.", "Press Scan now to read daily prices and find symbols that meet a condition.")} />
                      : data.signals.length === 0
                        ? <EmptyState title={t("조건에 맞는 종목이 없습니다", "No symbol met a condition")} detail={t("검색은 끝났고, 기준을 넘은 종목이 없었습니다.", "The scan finished and nothing passed the thresholds.")} />
                        : <EmptyState title={t("이 필터에 맞는 종목이 없습니다", "No symbol matches these filters")} detail={t(`필터를 풀면 ${data.signals.length}개가 있습니다.`, `There are ${data.signals.length} without filters.`)}
                            action={<Button size="sm" variant="outline" onClick={() => { setMarket("all"); setKind("all"); }}>{t("필터 풀기", "Clear filters")}</Button>} />} />
                </div>
                {data.total_signals > data.signals.length && <p className="px-3 py-2 text-xs text-muted-foreground">{t(`${data.total_signals}개 중 강한 순서로 ${data.signals.length}개를 보여줍니다.`, `The strongest ${data.signals.length} of ${data.total_signals}.`)}</p>}
              </>
            );
          }}
        </ResourceView>
      </section>
      {open && (
        <section ref={detail} tabIndex={-1} aria-label={t("신호 근거", "Signal evidence")} data-testid="signal-detail" className="scroll-mt-12 rounded-lg border border-border bg-surface outline-none">
          <div className="border-b border-border px-3 py-1">
            <SectionHeader title={`${locale === "ko" ? open.name_ko : open.name_en} · ${SIGNAL_NAMES[open.signal_kind][locale]}`}
              actions={<><RowActions ticket={ticketFor(open)} technique={open.recommended_technique} chart />
                <Button size="sm" variant="ghost" aria-label={t("근거 닫기", "Close evidence")} onClick={() => setOpen(null)}><X size={15} aria-hidden /></Button></>} />
          </div>
          <SignalEvidence key={open.evidence_hash} signal={open} />
        </section>
      )}
    </div>
  );
}

function ScanStatus({ data, scanning }: { data: RadarBriefingResponse; scanning: boolean }) {
  const { locale } = useI18n();
  const t = useCopy();
  const { scan, bellwethers } = data;
  const { progress } = data;
  const eta = progress?.eta_seconds ?? null;
  return (
    <div className="sl-tabular space-y-1 border-b border-border px-3 py-2 text-xs text-muted-foreground" data-testid="scan-status">
      {scanning && (
        <div className="space-y-1 pb-1 text-foreground" role="status">
          <p className="flex flex-wrap gap-x-2">
            <span className="font-medium">{progress ? t(`일봉을 읽는 중 ${progress.done} / ${progress.total}종목`, `Reading prices ${progress.done} / ${progress.total}`) : t("검색을 시작하는 중", "Starting the scan")}</span>
            {eta !== null && <span>{eta < 60 ? t("1분 안에 끝남", "under a minute left") : t(`약 ${Math.ceil(eta / 60)}분 남음`, `about ${Math.ceil(eta / 60)} min left`)}</span>}
            <span className="text-muted-foreground">{t("다른 화면에 다녀와도 서버에서 계속하고, 돌아오면 이어서 보입니다.", "It runs on the server, so you can leave and come back.")}</span>
          </p>
          <progress className="sl-progress" max={progress?.total || 1} value={progress ? progress.done : undefined} aria-label={t("검색 진행률", "Scan progress")} />
        </div>
      )}
      <p className="flex flex-wrap items-center gap-x-2 gap-y-1 text-muted-foreground">
        {scanning && scan && <span>{t("지난 검색:", "Previous scan:")}</span>}
        {scanning ? null
          : !scan ? <StateBadge tone="off">{t("검색 전", "Not scanned")}</StateBadge>
            : scan.status === "degraded_rate_limit" ? <StateBadge tone="problem">{t("증권사 호출 한도에 걸려 저장된 시세를 섞음", "Rate limited, partly stored prices")}</StateBadge>
              : scan.status === "degraded_error" ? <StateBadge tone="problem"  title={t("증권사가 답하지 않은 종목은 저장된 시세를 썼거나 건너뛰었습니다", "Stored prices were used, or the symbol was skipped")}>{t("일부 종목을 읽지 못함", "Some symbols failed")}</StateBadge>
                : <StateBadge tone="ok">{t("검색 끝남", "Scan finished")}</StateBadge>}
        {scan && <span><TimeCell iso={scan.completed_at_utc ?? scan.started_at_utc} /> · {t(`${scan.symbols_targeted}개 중 ${scan.symbols_scored}개 확인`, `${scan.symbols_scored} of ${scan.symbols_targeted} checked`)}
          {scan.symbols_skipped > 0 && t(`, ${scan.symbols_skipped}개는 시세가 없어 건너뜀`, `, ${scan.symbols_skipped} skipped for missing prices`)}</span>}
        <span>{t("자동 검색: 거래일마다 서울 08:00, 뉴욕 08:00", "Automatic: 08:00 Seoul and 08:00 New York on trading days")}</span>
      </p>
      {bellwethers.length > 0 && (
        <p className="flex flex-wrap gap-x-3 text-muted-foreground">
          <span>{t("간밤 미국 대표주", "US leaders")}</span>
          {bellwethers.map(({ symbol, name_ko, name_en, change_1d_pct }) => (
            <span key={symbolKey(symbol)}>{locale === "ko" ? name_ko : name_en} <span className={directionClass(change_1d_pct)}>{signedPercent(change_1d_pct)}</span></span>
          ))}
        </p>
      )}
      <p className="text-muted-foreground">{t("충족 정도는 조건을 얼마나 크게 넘었는지를 0에서 100으로 나타냅니다. 수익 예측이 아닙니다.", "Strength rates how far past the condition a symbol is, from 0 to 100. It does not predict a gain.")}</p>
    </div>
  );
}

const OPERATORS: Record<ConditionEvaluation["operator"], { ko: string; en: string }> = {
  gt: { ko: ">", en: ">" }, gte: { ko: "≥", en: "≥" }, lt: { ko: "<", en: "<" }, lte: { ko: "≤", en: "≤" },
  crosses_above: { ko: "위로 넘음", en: "crosses above" }, crosses_below: { ko: "아래로 넘음", en: "crosses below" },
};

/** The numbers the scan measured, as stored with the signal. */
function SignalEvidence({ signal }: { signal: RadarSignal }) {
  const { locale } = useI18n();
  const t = useCopy();
  const load = useCallback((abort: AbortSignal) => getEvidenceSnapshot(signal.evidence_hash, abort), [signal.evidence_hash]);
  const { resource, refresh } = usePolledResource(load, 0);
  return (
    <div className="space-y-3 p-3 text-sm">
      <p lang="ko">{signal.explanation_ko}</p>
      <p className="text-xs text-muted-foreground">{t(SIGNAL_NAMES[signal.signal_kind].meaningKo, SIGNAL_NAMES[signal.signal_kind].meaningEn)}</p>
      <ResourceView resource={resource} label={t("근거 값", "evidence")} onRetry={() => void refresh()}>
        {(evidence) => (
          <>
            {evidence.is_stale && <Alert tone="warning" className="text-xs">{evidence.stale_reason || t("시세가 오래됐습니다.", "These prices are old.")}</Alert>}
            <p className="sl-tabular text-xs text-muted-foreground">
              {t("시세 날짜", "Price date")} {evidence.latest_bar_date || "—"}{evidence.latest_close && <> · {t("종가", "close")} {formatAmount(evidence.latest_close, currencyOf(signal), locale)}</>}
            </p>
            <EvidenceTables evidence={evidence} />
          </>
        )}
      </ResourceView>
    </div>
  );
}

const INDICATORS: Record<string, { ko: string; en: string }> = {
  rsi: { ko: "RSI", en: "RSI" },
  drawdown_pct: { ko: "기간 고점 대비", en: "From period high" },
  donchian_high: { ko: "기간 최고가", en: "Period high" },
  bollinger_pct_b: { ko: "볼린저 밴드 안 위치", en: "Position in Bollinger band" },
  bollinger_lower: { ko: "볼린저 하단 가격", en: "Lower Bollinger price" },
  disparity_pct: { ko: "이동평균 대비", en: "From moving average" },
  macd_hist: { ko: "MACD 차이", en: "MACD difference" },
  us_bellwether_1d_pct: { ko: "미국 대표주 하루 변동", en: "US leader, 1 day" },
};

/** The server stores percentages as fractions: -0.085 is -8.5%. */
const reading = (value: string | null, isFraction: boolean): string =>
  value === null ? "—" : isFraction ? percent(value, 2) : roundDecimal(value, 2);

function EvidenceTables({ evidence }: { evidence: EvidenceSnapshot }) {
  const { locale } = useI18n();
  const t = useCopy();
  const conditions: DataColumn<ConditionEvaluation>[] = [
    { id: "name", title: true, header: t("조건", "Condition"), grow: true, cell: ({ left_label }) => left_label },
    { id: "value", header: t("측정값", "Measured"), align: "end", cell: ({ left_value, right_label }) => reading(left_value, right_label.endsWith("%")) },
    { id: "threshold", header: t("기준", "Threshold"), align: "end", cell: ({ operator, right_label, right_value }) => (
      // A named threshold, such as the 20-day high, needs its number beside it.
      `${OPERATORS[operator][locale]} ${right_label}${right_value !== null && !/^-?\d+(\.\d+)?%?$/.test(right_label) ? ` ${reading(right_value, false)}` : ""}`
    ) },
    { id: "result", header: t("판정", "Result"), cell: ({ passed }) => <StateBadge tone={passed ? "ok" : "off"}>{passed ? t("충족", "Met") : t("미달", "Not met")}</StateBadge> },
  ];
  const indicators: DataColumn<EvidenceSnapshot["indicators"][number]>[] = [
    { id: "name", title: true, header: t("지표", "Indicator"), grow: true, cell: ({ indicator }) => INDICATORS[indicator]?.[locale] ?? t("지표", "Indicator") },
    { id: "period", header: t("기간", "Period"), align: "end", cell: ({ period }) => t(`${period}일`, `${period}d`) },
    { id: "value", header: t("지금", "Now"), align: "end", cell: ({ value, indicator }) => reading(value, indicator.endsWith("_pct")) },
    { id: "previous", header: t("하루 전", "Day before"), align: "end", cell: ({ previous_value, indicator }) => reading(previous_value, indicator.endsWith("_pct")) },
  ];
  return (
    <div className="grid gap-3 @4xl:grid-cols-2">
      {evidence.conditions.length > 0 && <div className="overflow-x-auto rounded-md border border-border"><DataTable label={t("조건과 측정값", "Conditions")} rows={evidence.conditions} columns={conditions} rowKey={({ node_id }) => node_id} /></div>}
      {evidence.indicators.length > 0 && <div className="overflow-x-auto rounded-md border border-border"><DataTable label={t("지표 값", "Indicators")} rows={evidence.indicators} columns={indicators} rowKey={({ node_id }) => node_id} /></div>}
    </div>
  );
}
