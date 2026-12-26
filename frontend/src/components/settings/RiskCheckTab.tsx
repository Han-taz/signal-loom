"use client";

import { useCallback, useMemo, useState } from "react";

import { SymbolCell } from "@/components/dock/cells";
import { SymbolLabel } from "@/components/frame/symbol-name";
import { Panel } from "@/components/settings/Panel";
import { DataTable, EmptyState, ResourceView, Stat, StateBadge, type DataColumn } from "@/components/ui";
import { useCopy, useI18n } from "@/design-system/i18n";
import { compareDecimal, directionClass, formatAmount, percent, signedAmount, signedPercent } from "@/lib/format";
import { RiskApiClient } from "@/lib/risk-api";
import type { CorrelatedPair, PositionStressImpact, RiskXRayReport, StressScenarioResult, ThemeExposure } from "@/lib/risk-schemas";
import { parseSymbolKey, symbolCode, symbolKey } from "@/lib/symbols";
import { usePolledResource } from "@/lib/trading/resource";

/** What a crash would do to the account as it is now, and where it is concentrated. */
export function RiskCheckTab() {
  const t = useCopy();
  const client = useMemo(() => new RiskApiClient(), []);
  const load = useCallback((signal: AbortSignal) => client.getRiskXRay(signal), [client]);
  const { resource, refresh } = usePolledResource(load, 60_000);
  return (
    <ResourceView resource={resource} label={t("위험 점검", "risk check")} onRetry={() => void refresh()}>
      {(report) => (
        <div className="space-y-4">
          <Overview report={report} />
          <Stress report={report} />
          <Concentration report={report} />
        </div>
      )}
    </ResourceView>
  );
}

function Overview({ report }: { report: RiskXRayReport }) {
  const { locale } = useI18n();
  const t = useCopy();
  const krw = (raw: string) => formatAmount(raw, "KRW", locale);
  const level = { safe: ["ok", t("낮음", "Low")], caution: ["problem", t("주의", "Elevated")], danger: ["problem", t("높음", "High")] } as const;
  const [tone, label] = level[report.health_status];
  return (
    <Panel title={t("지금 계좌의 위험", "Account risk now")} actions={<StateBadge tone={tone}>{label}</StateBadge>}>
      <div className="space-y-3 p-3">
        <p className="text-sm">{t(report.health_summary_ko, report.health_summary_en)}</p>
        {report.idle_paper_usd && <p className="text-xs text-muted-foreground">{t(`모의투자 계좌에 기본으로 들어 있는 ${formatAmount(report.idle_paper_usd, "USD", locale)}는 미국 주식을 사기 전까지 이 화면의 계산에서 뺍니다.`, `The ${formatAmount(report.idle_paper_usd, "USD", locale)} that comes with a paper account is left out here until you hold a US stock.`)}</p>}
        <div className="grid grid-cols-2 gap-3 @3xl:grid-cols-4">
          <Stat label={t("총자산 (원화 환산)", "Total in won")} value={{ kind: "value", text: krw(report.total_equity_krw) }}
            note={compareDecimal(report.unhedged_usd_exposure_krw, "0") === 0 ? undefined : report.fx_rate_source === "cached" ? t(`1달러 ${report.fx_rate_usdkrw}원`, `USD/KRW ${report.fx_rate_usdkrw}`) : <span className="text-warning-text">{t(`환율을 읽지 못해 ${report.fx_rate_usdkrw}원으로 계산`, `No exchange rate, assuming ${report.fx_rate_usdkrw}`)}</span>} />
          <Stat label={t("현금", "Cash")} value={{ kind: "value", text: percent(report.cash_ratio_pct, 1) }} note={krw(report.total_cash_krw)} />
          <Stat label={t("달러에 노출된 자산", "Exposed to the dollar")} value={{ kind: "value", text: percent(report.unhedged_usd_ratio_pct, 1) }} note={krw(report.unhedged_usd_exposure_krw)} />
          <Stat label={t("레버리지·인버스", "Leveraged or inverse")} value={{ kind: "value", text: percent(report.leveraged_ratio_pct, 1) }} note={krw(report.leveraged_exposure_krw)} />
        </div>
      </div>
    </Panel>
  );
}

function Stress({ report }: { report: RiskXRayReport }) {
  const { locale } = useI18n();
  const t = useCopy();
  const [picked, setPicked] = useState(report.worst_scenario_id);
  const selected = report.scenarios.find(({ scenario_id }) => scenario_id === picked) ?? report.scenarios[0];
  const money = (raw: string) => <span className={directionClass(raw)}>{signedAmount(raw, "KRW", locale)}</span>;
  const columns: DataColumn<StressScenarioResult>[] = [
    { id: "name", title: true, grow: true, header: t("가정", "Scenario"), cell: (row) => (
      <span title={t(row.subtitle_ko, row.subtitle_en)} className="font-medium">{t(row.title_ko, row.title_en)}{row.scenario_id === report.worst_scenario_id && <span className="ml-1.5 text-xs text-warning-text">{t("가장 나쁨", "worst")}</span>}</span>
    ) },
    { id: "price", header: t("주가 때문", "From prices"), align: "end", cell: ({ equity_shock_krw }) => money(equity_shock_krw), compare: (a, b) => compareDecimal(a.equity_shock_krw, b.equity_shock_krw) },
    { id: "fx", header: t("환율 때문", "From exchange rate"), align: "end", cell: (row) => <span title={t(`원/달러 환율 ${signedPercent(row.fx_shock_pct)}`, `USD/KRW ${signedPercent(row.fx_shock_pct)}`)}>{money(row.fx_shock_krw)}</span>, compare: (a, b) => compareDecimal(a.fx_shock_krw, b.fx_shock_krw) },
    { id: "total", header: t("합계", "Total"), align: "end", cell: ({ total_pnl_krw }) => money(total_pnl_krw), compare: (a, b) => compareDecimal(a.total_pnl_krw, b.total_pnl_krw) },
    { id: "rate", header: t("자산 대비", "Of equity"), align: "end", cell: ({ total_pnl_pct }) => <span className={directionClass(total_pnl_pct)}>{signedPercent(total_pnl_pct)}</span>, compare: (a, b) => compareDecimal(a.total_pnl_pct, b.total_pnl_pct) },
    { id: "after", header: t("남는 자산", "Equity after"), align: "end", cell: ({ total_equity_after_krw }) => formatAmount(total_equity_after_krw, "KRW", locale) },
  ];
  const weak: DataColumn<PositionStressImpact>[] = [
    { id: "symbol", title: true, header: t("종목", "Symbol"), cell: ({ symbol }) => <SymbolCell symbol={symbol} /> },
    { id: "value", header: t("지금 평가액", "Value now"), align: "end", cell: ({ current_value_krw }) => formatAmount(current_value_krw, "KRW", locale) },
    { id: "price", header: t("주가 때문", "From prices"), align: "end", cell: ({ equity_shock_krw }) => money(equity_shock_krw) },
    { id: "fx", header: t("환율 때문", "From exchange rate"), align: "end", cell: ({ fx_shock_krw }) => money(fx_shock_krw) },
    { id: "total", header: t("합계", "Total"), align: "end", cell: (row) => <>{money(row.total_pnl_krw)} <span className="text-muted-foreground">{signedPercent(row.total_pnl_pct)}</span></>, compare: (a, b) => compareDecimal(a.total_pnl_krw, b.total_pnl_krw) },
    { id: "note", header: t("참고", "Note"), grow: true, cell: (row) => [
      compareDecimal(row.leverage_factor, "1") !== 0 && t(`${row.leverage_factor}배 상품`, `${row.leverage_factor}x product`),
      (row.symbol.exchange === "KRX" || row.symbol.exchange === "NXT") && row.underlying_currency === "USD" && t("국내 상장이지만 달러 자산", "Listed in Korea, dollar asset"),
    ].filter(Boolean).join(", ") || "—" },
  ];
  return (
    <Panel title={t("폭락 가정", "Crash scenarios")} hint={t("과거 폭락이 다시 온다면 지금 자산이 얼마나 바뀌는지 계산합니다. 달러 자산은 환율이 올라 이익이 될 수도 있습니다", "How today's assets would change if a past crash happened again. Dollar assets can gain from the exchange rate")}>
      <div className="overflow-x-auto">
        <DataTable label={t("폭락 가정", "Crash scenarios")} rows={report.scenarios} columns={columns} rowKey={({ scenario_id }) => scenario_id} onRowOpen={({ scenario_id }) => setPicked(scenario_id)} selectedKey={selected?.scenario_id ?? null}
          empty={<EmptyState title={t("계산할 가정이 없습니다", "No scenarios")} />} />
      </div>
      {selected && (
        <div data-testid="weakest-positions" className="border-t-2 border-border-strong">
          <div className="px-3 py-2">
            <h3 className="text-sm font-semibold">{t(`${selected.title_ko}: 가장 많이 잃는 종목`, `${selected.title_en}: largest losses`)}</h3>
            <p className="text-xs text-muted-foreground">{t(selected.subtitle_ko, selected.subtitle_en)}</p>
          </div>
          <div className="overflow-x-auto border-t border-border">
            <DataTable label={t("가장 많이 잃는 종목", "Largest losses")} rows={selected.top_vulnerable} columns={weak} rowKey={({ symbol }) => symbolKey(symbol)}
              empty={<EmptyState title={t("보유한 종목이 없습니다", "No positions")} />} />
          </div>
        </div>
      )}
    </Panel>
  );
}

function Concentration({ report }: { report: RiskXRayReport }) {
  const { locale } = useI18n();
  const t = useCopy();
  const themes: DataColumn<ThemeExposure>[] = [
    { id: "name", title: true, header: t("분야", "Theme"), cell: (row) => <span className="font-medium">{t(row.label_ko, row.label_en)}</span> },
    { id: "weight", header: t("비중", "Weight"), align: "end", cell: ({ weight_pct, is_concentrated }) => <span className={is_concentrated ? "font-medium text-warning-text" : undefined}>{percent(weight_pct, 1)}{is_concentrated && t(" 쏠림", " heavy")}</span>, compare: (a, b) => compareDecimal(a.weight_pct, b.weight_pct) },
    { id: "value", header: t("금액", "Value"), align: "end", cell: ({ value_krw }) => formatAmount(value_krw, "KRW", locale) },
    { id: "symbols", header: t("종목", "Symbols"), grow: true, cell: ({ symbols }) => <span className="flex flex-wrap gap-x-3">{symbols.map((key) => { const symbol = parseSymbolKey(key); return symbol && <SymbolLabel key={key} symbol={symbol} />; })}</span> },
  ];
  const pairs: DataColumn<CorrelatedPair>[] = [
    { id: "pair", title: true, header: t("두 종목", "Pair"), cell: (row) => <span className="font-medium" title={[row.symbol_a, row.symbol_b].map((key) => { const symbol = parseSymbolKey(key); return symbol ? symbolCode(symbol, locale) : ""; }).join(", ")}>{row.name_a_ko} · {row.name_b_ko}</span> },
    { id: "correlation", header: t("같이 움직인 정도", "Correlation"), align: "end", cell: ({ correlation }) => percent(correlation, 0), compare: (a, b) => compareDecimal(a.correlation, b.correlation) },
    { id: "weight", header: t("합친 비중", "Combined weight"), align: "end", cell: ({ combined_weight_pct }) => percent(combined_weight_pct, 1), compare: (a, b) => compareDecimal(a.combined_weight_pct, b.combined_weight_pct) },
    { id: "days", header: t("비교한 날", "Days"), align: "end", cell: ({ overlap_days }) => t(`${overlap_days}일`, `${overlap_days}`) },
    { id: "note", header: t("뜻", "Meaning"), grow: true, cell: (row) => { const text = t(row.warning_ko, row.warning_en); return <span title={text}>{text}</span>; } },
  ];
  return (
    <Panel title={t("쏠림", "Concentration")} hint={t("국내와 미국, 국내에 상장된 해외 ETF를 합쳐서 봅니다", "Korea, the US and Korean-listed foreign ETFs together")}>
      <div className="overflow-x-auto">
        <DataTable label={t("분야별 비중", "Weight by theme")} rows={report.theme_exposures} columns={themes} rowKey={({ theme_id }) => theme_id} defaultSort={{ id: "weight", direction: "desc" }}
          empty={<EmptyState title={t("보유한 종목이 없습니다", "No positions")} />} />
      </div>
      <h3 className="border-t-2 border-border-strong px-3 py-2 text-sm font-semibold">{t("같이 움직이는 종목", "Symbols that move together")}{" "}
        <span className="text-xs font-normal text-muted-foreground">{t(`최근 ${report.correlation_window_days}일 일봉, 같이 거래된 날이 ${report.correlation_min_overlap_days}일 이상일 때만 계산합니다`, `Last ${report.correlation_window_days} days, with at least ${report.correlation_min_overlap_days} shared trading days`)}</span></h3>
      <div className="overflow-x-auto border-t border-border">
        <DataTable label={t("같이 움직이는 종목", "Correlated pairs")} rows={report.correlated_pairs} columns={pairs} rowKey={(row) => `${row.symbol_a}-${row.symbol_b}`}
          empty={<EmptyState title={t("50% 이상 같이 움직인 쌍이 없습니다", "No pair reached 50%")} detail={t("일봉이 모자란 종목은 빠졌을 수 있습니다.", "Symbols with too few daily prices may be left out.")} />} />
      </div>
    </Panel>
  );
}
