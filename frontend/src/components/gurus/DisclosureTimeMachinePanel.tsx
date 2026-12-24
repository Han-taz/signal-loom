"use client";

import { Button } from "@astryxdesign/core/Button";
import { Card } from "@astryxdesign/core/Card";
import { Heading } from "@astryxdesign/core/Heading";
import { HStack } from "@astryxdesign/core/HStack";
import { SegmentedControl, SegmentedControlItem } from "@astryxdesign/core/SegmentedControl";
import { Text } from "@astryxdesign/core/Text";
import { VStack } from "@astryxdesign/core/VStack";
import {
  AlertTriangle,
  ArrowRight,
  Clock,
  Loader2,
  RefreshCw,
  ShoppingCart,
} from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { isSampleEvent, SampleOrderNotice } from "@/components/gurus/SampleOrderNotice";
import { EquityCurveChart } from "@/components/studio/EquityCurveChart";
import {
  Alert,
  Badge,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui";
import { useI18n } from "@/design-system/i18n";
import type { FetchLike } from "@/lib/api";
import { decimalSign, formatMoney } from "@/lib/format";
import { runDisclosureTimeMachine } from "@/lib/smart-money-api";
import type {
  DisclosureTimeMachineResult,
  DisclosureTradeAudit,
  DisclosureTradeAuditStatus,
  SmartMoneyEvent,
} from "@/lib/smart-money-schemas";

export type TimeMachineHorizon = "30" | "90" | "365";

export interface DisclosureTimeMachinePanelProps {
  events: readonly SmartMoneyEvent[];
  title?: string;
  initialHorizon?: TimeMachineHorizon;
  safetyBlocked?: boolean;
  onCopyBuy?: (event: SmartMoneyEvent) => void;
  baseUrl?: string;
  fetchImpl?: FetchLike;
}

function formatSignedPct(raw: string | null): string {
  if (raw === null) return "—";
  const sign = decimalSign(raw);
  return `${sign > 0 ? "+" : ""}${raw}%`;
}

function pctToneClass(raw: string | null): string {
  if (raw === null) return "text-muted-foreground";
  const sign = decimalSign(raw);
  if (sign > 0) return "text-profit";
  if (sign < 0) return "text-loss";
  return "text-foreground";
}

function auditStatusBadge(
  status: DisclosureTradeAuditStatus,
  ko: boolean,
): { tone: "success" | "neutral" | "danger"; label: string } {
  if (status === "filled") {
    return { tone: "success", label: ko ? "T+1 체결" : "Filled T+1" };
  }
  if (status === "skipped_no_bars") {
    return { tone: "neutral", label: ko ? "일봉 없음" : "No bars" };
  }
  if (status === "skipped_insufficient_cash") {
    return { tone: "neutral", label: ko ? "현금 부족" : "Low cash" };
  }
  return { tone: "danger", label: ko ? "리스크 거절" : "Rejected" };
}

function formatDateOnly(iso: string): string {
  return iso.slice(0, 10);
}

export function DisclosureTimeMachinePanel({
  events,
  title,
  initialHorizon = "90",
  safetyBlocked = false,
  onCopyBuy,
  baseUrl,
  fetchImpl,
}: DisclosureTimeMachinePanelProps) {
  const { locale } = useI18n();
  const ko = locale === "ko";

  const [horizon, setHorizon] = useState<TimeMachineHorizon>(initialHorizon);
  const [result, setResult] = useState<DisclosureTimeMachineResult | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const abortRef = useRef<AbortController | null>(null);

  const eventKey = useMemo(
    () => events.map((ev) => ev.event_id).join("|"),
    [events],
  );
  const eventById = useMemo(() => {
    const map = new Map<string, SmartMoneyEvent>();
    for (const ev of events) {
      map.set(ev.event_id, ev);
    }
    return map;
  }, [events]);

  const executeSimulation = useCallback(
    async (horizonStr: TimeMachineHorizon) => {
      abortRef.current?.abort();
      if (events.length === 0) {
        setResult(null);
        setError(null);
        return;
      }
      const controller = new AbortController();
      abortRef.current = controller;
      setLoading(true);
      setError(null);
      try {
        const res = await runDisclosureTimeMachine(
          {
            events: [...events],
            horizon_days: Number(horizonStr),
          },
          {
            baseUrl,
            fetchImpl,
            signal: controller.signal,
          },
        );
        if (!controller.signal.aborted) {
          setResult(res);
        }
      } catch (err) {
        if (!controller.signal.aborted) {
          setError(err instanceof Error ? err.message : String(err));
        }
      } finally {
        if (!controller.signal.aborted) {
          setLoading(false);
        }
      }
    },
    [events, baseUrl, fetchImpl],
  );

  useEffect(() => {
    void executeSimulation(horizon);
    return () => {
      abortRef.current?.abort();
    };
  }, [eventKey, horizon, executeSimulation]);

  if (events.length === 0) {
    return (
      <Card padding={5} data-testid="time-machine-empty">
        <VStack gap={2}>
          <Heading level={2}>
            {title ?? (ko ? "공시 다음 날 따라 샀으면?" : "Disclosure Time Machine")}
          </Heading>
          <Text size="sm" color="secondary">
            {ko
              ? "검증할 공시 이벤트를 선택하면 실제 거래일이 아닌 공시 공개 다음 거래일(T+1) 시가 진입 기준으로 정직하게 백테스트합니다."
              : "Select a disclosure event to replay an honest zero-lookahead T+1 open entry backtest."}
          </Text>
        </VStack>
      </Card>
    );
  }

  const leadEvent = events[0]!;
  const leadAudit: DisclosureTradeAudit | undefined = result?.audits[0];
  const benchmarkLabel =
    result?.benchmark_symbol.ticker === "069500"
      ? "KODEX 200"
      : result?.benchmark_symbol.ticker ?? "SPY";

  return (
    <Card padding={5} data-testid="disclosure-time-machine-panel">
      <VStack gap={4}>
        <HStack wrap="wrap" justify="between" align="center" gap={3}>
          <VStack gap={1}>
            <HStack wrap="wrap" align="center" gap={2}>
              <Clock size={18} className="text-accent" />
              <Heading level={2}>
                {title ?? (ko ? "공시 다음 날 따라 샀으면?" : "What if you bought at T+1 open?")}
              </Heading>
              <Badge tone="backtest">
                {ko ? "Zero-Lookahead · T+1 시가 체결" : "Zero-Lookahead · T+1 Open"}
              </Badge>
            </HStack>
            <Text size="sm" color="secondary">
              {ko
                ? "내부자·기관의 실제 매수일이 아니라 공시가 공개된 다음 거래일(T+1) 시가에 진입한 현실 수익률입니다."
                : "Honest replay entering strictly at next-trading-day (T+1) open after public filing timestamp."}
            </Text>
          </VStack>

          <HStack wrap="wrap" align="center" gap={2}>
            <SegmentedControl
              size="sm"
              label={ko ? "보유 기간" : "Holding horizon"}
              value={horizon}
              onChange={(val) => setHorizon(val as TimeMachineHorizon)}
            >
              <SegmentedControlItem value="30" label={ko ? "30일" : "30D"} />
              <SegmentedControlItem value="90" label={ko ? "90일" : "90D"} />
              <SegmentedControlItem value="365" label={ko ? "1년" : "1Y"} />
            </SegmentedControl>

            <Button
              size="sm"
              variant="secondary"
              icon={<RefreshCw size={14} className={loading ? "animate-spin" : ""} />}
              isDisabled={loading}
              label={ko ? "다시 계산" : "Re-run"}
              onClick={() => void executeSimulation(horizon)}
            />
          </HStack>
        </HStack>

        {/* 3-date honest timeline strip */}
        <div
          data-testid="time-machine-timeline"
          className="grid grid-cols-1 gap-3 rounded-lg border border-border-strong bg-canvas p-4 md:grid-cols-3"
        >
          <div className="flex flex-col gap-1">
            <span className="text-xs font-semibold text-muted-foreground">
              {ko ? "① 실제 거래일 (비공개 구간)" : "1. Trade Date (Private)"}
            </span>
            <span className="sl-tabular font-mono text-sm font-semibold text-foreground">
              {leadEvent.trade_date}
            </span>
            <span className="text-xs text-muted-foreground">
              {ko
                ? `${leadEvent.actor_name} · ${leadEvent.name_ko}`
                : `${leadEvent.actor_name} · ${leadEvent.name_en}`}
            </span>
          </div>

          <div className="flex flex-col gap-1 border-border md:border-l md:pl-4">
            <div className="flex items-center gap-1.5 text-xs font-semibold text-muted-foreground">
              <ArrowRight size={13} className="text-accent" />
              <span>{ko ? "② 공시 공개일" : "2. Public Filing"}</span>
              <Badge tone="paper" data-testid="timeline-lag-badge">
                {ko
                  ? `+${leadEvent.disclosure_lag_days}일 시차`
                  : `+${leadEvent.disclosure_lag_days}d lag`}
              </Badge>
            </div>
            <span className="sl-tabular font-mono text-sm font-semibold text-foreground">
              {formatDateOnly(leadEvent.filed_at_utc)}
            </span>
            <span className="text-xs text-muted-foreground">
              {result?.pre_filing_drift_pct != null
                ? ko
                  ? `공시 전 선반영 ${formatSignedPct(result.pre_filing_drift_pct)}`
                  : `Pre-filing drift ${formatSignedPct(result.pre_filing_drift_pct)}`
                : ko
                  ? "공시 직전 변동 계산 중"
                  : "Computing pre-filing drift"}
            </span>
          </div>

          <div className="flex flex-col gap-1 border-border md:border-l md:pl-4">
            <div className="flex items-center gap-1.5 text-xs font-semibold text-muted-foreground">
              <ArrowRight size={13} className="text-accent" />
              <span>{ko ? "③ T+1 시가 매수 (현실 진입)" : "3. T+1 Open Entry"}</span>
            </div>
            <span
              data-testid="timeline-entry-date"
              className="sl-tabular font-mono text-sm font-semibold text-foreground"
            >
              {leadAudit?.entry_date ?? (loading ? "…" : ko ? "체결 불가" : "Not filled")}
            </span>
            <span className="text-xs text-muted-foreground">
              {leadAudit?.entry_price
                ? ko
                  ? `시가 체결 ${formatMoney(leadAudit.entry_price, result?.currency ?? leadEvent.currency)}`
                  : `Filled at ${formatMoney(leadAudit.entry_price, result?.currency ?? leadEvent.currency)}`
                : leadAudit?.reason || (ko ? "다음 거래일 시가 기준" : "Next trading open")}
            </span>
          </div>
        </div>

        {loading && !result && (
          <div className="flex items-center gap-2 py-4 text-sm text-muted-foreground">
            <Loader2 size={16} className="animate-spin" />
            <span>
              {ko
                ? "T+1 시가 진입 백테스트를 실행하는 중…"
                : "Running T+1 open disclosure replay…"}
            </span>
          </div>
        )}

        {error && (
          <Alert role="alert" tone="error" data-testid="time-machine-error">
            {error}
          </Alert>
        )}

        {result && (
          <VStack gap={4}>
            {result.lag_erased_alpha && (
              <Alert
                role="alert"
                tone="warning"
                data-testid="lag-erased-alpha-alert"
              >
                <div className="flex items-start gap-2">
                  <AlertTriangle size={16} className="mt-0.5 shrink-0" />
                  <span>
                    {ko
                      ? `공시 시차 경고: 공시 전 이미 ${formatSignedPct(result.pre_filing_drift_pct)} 선반영된 뒤 T+1 시가에 매수해 초과수익이 사라졌거나 손실(${formatSignedPct(result.strategy_return_pct)})이 발생했습니다.`
                      : `Disclosure lag warning: price already moved ${formatSignedPct(result.pre_filing_drift_pct)} before public filing; entering at T+1 open yielded ${formatSignedPct(result.strategy_return_pct)}.`}
                  </span>
                </div>
              </Alert>
            )}

            {/* KPI Strip */}
            <div
              data-testid="time-machine-kpis"
              className="grid grid-cols-2 gap-3 lg:grid-cols-4"
            >
              <div className="rounded-lg border border-border bg-surface-elevated p-3">
                <div className="text-xs text-muted-foreground">
                  {ko ? "전략 수익률 (T+1 진입)" : "Strategy Return (T+1)"}
                </div>
                <div
                  data-testid="kpi-strategy-return"
                  className={`sl-tabular mt-1 font-mono text-lg font-bold ${pctToneClass(result.strategy_return_pct)}`}
                >
                  {formatSignedPct(result.strategy_return_pct)}
                </div>
              </div>

              <div className="rounded-lg border border-border bg-surface-elevated p-3">
                <div className="text-xs text-muted-foreground">
                  {ko ? `벤치마크 (${benchmarkLabel})` : `Benchmark (${benchmarkLabel})`}
                </div>
                <div
                  data-testid="kpi-benchmark-return"
                  className={`sl-tabular mt-1 font-mono text-lg font-bold ${pctToneClass(result.benchmark_return_pct)}`}
                >
                  {formatSignedPct(result.benchmark_return_pct)}
                </div>
              </div>

              <div className="rounded-lg border border-border bg-surface-elevated p-3">
                <div className="text-xs text-muted-foreground">
                  {ko ? "초과수익 (Alpha)" : "Alpha vs Benchmark"}
                </div>
                <div
                  data-testid="kpi-alpha"
                  className={`sl-tabular mt-1 font-mono text-lg font-bold ${pctToneClass(result.alpha_pct)}`}
                >
                  {formatSignedPct(result.alpha_pct)}
                </div>
              </div>

              <div className="rounded-lg border border-border bg-surface-elevated p-3">
                <div className="text-xs text-muted-foreground">
                  {ko ? "최대 낙폭 (MDD)" : "Max Drawdown (MDD)"}
                </div>
                <div
                  data-testid="kpi-mdd"
                  className="sl-tabular mt-1 font-mono text-lg font-bold text-loss"
                >
                  -{result.max_drawdown_pct}%
                </div>
              </div>
            </div>

            {result.equity_curve.length > 0 && (
              <EquityCurveChart
                points={result.equity_curve}
                currency={result.currency}
                fills={result.fills}
              />
            )}

            {/* Per-event Audit Table */}
            <Table className="text-xs sm:text-sm" data-testid="time-machine-audit-table">
              <TableHeader>
                <TableRow>
                  <TableHead>{ko ? "종목 · 주체" : "Stock · Actor"}</TableHead>
                  <TableHead>{ko ? "거래일 → 공시일" : "Trade → Filed"}</TableHead>
                  <TableHead>{ko ? "T+1 진입" : "T+1 Entry"}</TableHead>
                  <TableHead className="text-right">{ko ? "공시 전 선반영" : "Pre-Filing"}</TableHead>
                  <TableHead className="text-right">{ko ? "수익률" : "Return"}</TableHead>
                  <TableHead>{ko ? "상태" : "Status"}</TableHead>
                  {onCopyBuy && (
                    <TableHead className="pr-0 text-right">{ko ? "주문" : "Action"}</TableHead>
                  )}
                </TableRow>
              </TableHeader>
              <TableBody>
                {result.audits.map((audit) => {
                  const statusMeta = auditStatusBadge(audit.status, ko);
                  const srcEvent = eventById.get(audit.event_id);
                  return (
                    <TableRow key={audit.event_id}>
                      <TableCell>
                        <div className="font-semibold text-foreground">{audit.name_ko}</div>
                        <div className="font-mono text-[11px] text-muted-foreground">
                          {audit.symbol.exchange}:{audit.symbol.ticker} · {audit.actor_name}
                        </div>
                      </TableCell>
                      <TableCell className="sl-tabular font-mono">
                        <div>
                          {audit.trade_date} → {formatDateOnly(audit.filed_at_utc)}
                        </div>
                        <div className="text-[11px] text-muted-foreground">
                          {ko ? `+${audit.disclosure_lag_days}일 시차` : `+${audit.disclosure_lag_days}d lag`}
                        </div>
                      </TableCell>
                      <TableCell className="sl-tabular font-mono">
                        {audit.entry_date && audit.entry_price ? (
                          <div>
                            <div>{audit.entry_date}</div>
                            <div className="text-[11px] text-muted-foreground">
                              {formatMoney(
                                audit.entry_price,
                                audit.symbol.exchange === "KRX" || audit.symbol.exchange === "NXT"
                                  ? "KRW"
                                  : "USD",
                              )}
                            </div>
                          </div>
                        ) : (
                          <span className="text-muted-foreground">—</span>
                        )}
                      </TableCell>
                      <TableCell
                        className={`sl-tabular text-right font-mono font-semibold ${pctToneClass(audit.pre_filing_drift_pct)}`}
                      >
                        {formatSignedPct(audit.pre_filing_drift_pct)}
                      </TableCell>
                      <TableCell
                        className={`sl-tabular text-right font-mono font-semibold ${pctToneClass(audit.trade_return_pct)}`}
                      >
                        {formatSignedPct(audit.trade_return_pct)}
                      </TableCell>
                      <TableCell>
                        <Badge tone={statusMeta.tone}>{statusMeta.label}</Badge>
                        {audit.status !== "filled" && audit.reason && (
                          <div className="mt-1 text-[11px] text-muted-foreground">
                            {audit.reason}
                          </div>
                        )}
                      </TableCell>
                      {onCopyBuy && (
                        <TableCell className="pr-0 text-right">
                          {srcEvent ? (
                            <Button
                              size="sm"
                              variant="secondary"
                              isDisabled={safetyBlocked || isSampleEvent(srcEvent)}
                              icon={<ShoppingCart size={13} />}
                              label={ko ? "따라 사기" : "Copy buy"}
                              onClick={() => onCopyBuy(srcEvent)}
                            />
                          ) : (
                            <span className="text-muted-foreground">—</span>
                          )}
                          {srcEvent && isSampleEvent(srcEvent) && <SampleOrderNotice ko={ko} />}
                        </TableCell>
                      )}
                    </TableRow>
                  );
                })}
              </TableBody>
            </Table>
          </VStack>
        )}
      </VStack>
    </Card>
  );
}
