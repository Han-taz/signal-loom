"use client";

import { Card } from "@astryxdesign/core/Card";
import { ProgressBar } from "@astryxdesign/core/ProgressBar";
import { AlertTriangle, ShieldCheck, TrendingDown } from "lucide-react";
import { useState } from "react";

import {
  Badge,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui";
import { decimalSign, formatMoney, parseScaled, percent } from "@/lib/format";
import type { RiskXRayReport, StressScenarioResult } from "@/lib/risk-schemas";

interface StressTestTabProps {
  report: RiskXRayReport;
  locale?: "ko" | "en";
}

function ratioToPercentNumber(ratio: string): number {
  const { value, scale } = parseScaled(ratio);
  const divisor = 10n ** BigInt(scale);
  if (divisor === 0n) return 0;
  const scaled = (value * 1000n) / divisor;
  return Math.max(0, Math.min(100, Number(scaled) / 10));
}

function formatSignedKrw(raw: string): string {
  const sign = decimalSign(raw);
  const formatted = formatMoney(raw, "KRW");
  return sign > 0 ? `+${formatted}` : formatted;
}

function formatSignedPct(raw: string): string {
  const sign = decimalSign(raw);
  const formatted = percent(raw);
  return sign > 0 ? `+${formatted}` : formatted;
}

export function StressTestTab({ report, locale = "ko" }: StressTestTabProps) {
  const isKo = locale === "ko";
  const [selectedId, setSelectedId] = useState<string>(
    report.worst_scenario_id || report.scenarios[0]?.scenario_id || "",
  );

  const selected: StressScenarioResult | undefined =
    report.scenarios.find((s) => s.scenario_id === selectedId) ?? report.scenarios[0];

  if (!selected) {
    return (
      <Card padding={4}>
        <p className="text-sm text-muted-foreground">
          {isKo ? "시나리오 데이터가 없습니다." : "No stress scenarios available."}
        </p>
      </Card>
    );
  }

  const totalSign = decimalSign(selected.total_pnl_krw);
  const fxSign = decimalSign(selected.fx_shock_krw);
  const equitySign = decimalSign(selected.equity_shock_krw);
  const cashBarValue = ratioToPercentNumber(selected.cash_buffer_pct);

  return (
    <div className="space-y-4" data-testid="stress-test-tab">
      <div className="space-y-2">
        <p className="text-xs font-medium text-muted-foreground">
          {isKo
            ? "과거 폭락장·환율 급변 시 내 계좌가 얼마나 흔들릴지 미리 시험해 보세요"
            : "Simulate historical crashes and FX shocks on your current portfolio"}
        </p>
        <div className="grid grid-cols-1 gap-2 sm:grid-cols-2" role="radiogroup" aria-label={isKo ? "폭락 시나리오 선택" : "Select stress scenario"}>
          {report.scenarios.map((scenario) => {
            const active = scenario.scenario_id === selected.scenario_id;
            const isWorst = scenario.scenario_id === report.worst_scenario_id;
            return (
              <button
                key={scenario.scenario_id}
                type="button"
                role="radio"
                aria-checked={active}
                data-testid={`scenario-btn-${scenario.scenario_id}`}
                onClick={() => setSelectedId(scenario.scenario_id)}
                className={`flex flex-col gap-1 rounded-lg border px-3 py-2.5 text-left transition-colors ${
                  active
                    ? "border-accent bg-surface-elevated text-foreground"
                    : "border-border bg-surface text-foreground hover:border-border-strong"
                }`}
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="text-xs font-semibold">
                    {isKo ? scenario.title_ko : scenario.title_en}
                  </span>
                  {isWorst ? (
                    <Badge tone="danger">{isKo ? "최대 충격" : "Worst"}</Badge>
                  ) : null}
                </div>
                <div className="flex items-center justify-between gap-2 text-xs">
                  <span className="text-muted-foreground">{scenario.historical_ref}</span>
                  <span
                    className={`font-semibold sl-tabular ${
                      decimalSign(scenario.total_pnl_krw) < 0
                        ? "text-danger-text"
                        : "text-success-text"
                    }`}
                  >
                    {formatSignedPct(scenario.total_pnl_pct)}
                  </span>
                </div>
              </button>
            );
          })}
        </div>
      </div>

      <Card padding={4}>
        <div className="space-y-3">
          <div className="flex flex-wrap items-start justify-between gap-2">
            <div>
              <h3 className="text-sm font-semibold text-foreground">
                {isKo ? selected.title_ko : selected.title_en}
              </h3>
              <p className="mt-0.5 text-xs text-muted-foreground">
                {isKo ? selected.subtitle_ko : selected.subtitle_en}
              </p>
            </div>
            <Badge tone={totalSign < 0 ? "danger" : "success"}>
              <span className="sl-tabular">
                USD/KRW {formatSignedPct(selected.fx_shock_pct)}
              </span>
            </Badge>
          </div>

          <div className="grid grid-cols-1 gap-2 sm:grid-cols-3">
            <div className="rounded-lg border border-border bg-canvas p-3">
              <div className="text-xs text-muted-foreground">
                {isKo ? "주가 변동 손익" : "Equity shock"}
              </div>
              <div
                data-testid="stress-equity-shock"
                className={`mt-1 text-sm font-bold sl-tabular ${
                  equitySign < 0 ? "text-danger-text" : "text-success-text"
                }`}
              >
                {formatSignedKrw(selected.equity_shock_krw)}
              </div>
            </div>

            <div className="rounded-lg border border-border bg-canvas p-3">
              <div className="text-xs text-muted-foreground">
                {isKo ? "환율(USD/KRW) 손익" : "FX shock"}
              </div>
              <div
                data-testid="stress-fx-shock"
                className={`mt-1 text-sm font-bold sl-tabular ${
                  fxSign < 0
                    ? "text-danger-text"
                    : fxSign > 0
                      ? "text-success-text"
                      : "text-muted-foreground"
                }`}
              >
                {formatSignedKrw(selected.fx_shock_krw)}
              </div>
            </div>

            <div
              className={`rounded-lg border p-3 ${
                totalSign < 0
                  ? "border-danger-border bg-danger-surface"
                  : "border-success-border bg-success-surface"
              }`}
            >
              <div className="text-xs text-muted-foreground">
                {isKo ? "총 예상 손익 (주가+환율)" : "Total projected PnL"}
              </div>
              <div
                data-testid="stress-total-pnl"
                className={`mt-1 text-sm font-bold sl-tabular ${
                  totalSign < 0 ? "text-danger-text" : "text-success-text"
                }`}
              >
                {formatSignedKrw(selected.total_pnl_krw)} ({formatSignedPct(selected.total_pnl_pct)})
              </div>
            </div>
          </div>

          <div className="rounded-lg border border-border bg-surface-elevated p-3">
            <div className="mb-1.5 flex items-center justify-between text-xs">
              <span className="flex items-center gap-1.5 font-medium text-foreground">
                <ShieldCheck size={14} className="text-success-text" />
                {isKo ? "현금 완충력 (폭락 방어 비중)" : "Cash cushion buffer"}
              </span>
              <span className="font-semibold text-foreground sl-tabular">
                {formatMoney(selected.cash_buffer_krw, "KRW")} ({percent(selected.cash_buffer_pct)})
              </span>
            </div>
            <ProgressBar
              value={cashBarValue}
              max={100}
              label={isKo ? "현금 완충력" : "Cash buffer"}
              isLabelHidden
              variant={cashBarValue >= 20 ? "success" : cashBarValue >= 10 ? "warning" : "error"}
            />
            <div className="mt-2 flex items-center justify-between text-xs text-muted-foreground sl-tabular">
              <span>
                {isKo ? "충격 전 총자산:" : "Before:"} {formatMoney(selected.total_equity_before_krw, "KRW")}
              </span>
              <span>
                {isKo ? "충격 후 예상:" : "After:"} {formatMoney(selected.total_equity_after_krw, "KRW")}
              </span>
            </div>
          </div>
        </div>
      </Card>

      <Card padding={4}>
        <div className="mb-3 flex items-center justify-between">
          <h4 className="flex items-center gap-1.5 text-sm font-semibold text-foreground">
            <TrendingDown size={15} className="text-danger-text" />
            {isKo ? "가장 취약한 보유 종목" : "Top vulnerable positions"}
          </h4>
          <span className="text-xs text-muted-foreground sl-tabular">
            USD/KRW {formatMoney(report.fx_rate_usdkrw, "KRW")}
          </span>
        </div>

        {selected.top_vulnerable.length === 0 ? (
          <p className="text-xs text-muted-foreground">
            {isKo
              ? "현재 보유 중인 종목이 없어 취약 종목이 없습니다."
              : "No open equity positions."}
          </p>
        ) : (
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>{isKo ? "종목" : "Symbol"}</TableHead>
                <TableHead>{isKo ? "주가 충격" : "Equity"}</TableHead>
                <TableHead>{isKo ? "환율 충격" : "FX"}</TableHead>
                <TableHead className="text-right">{isKo ? "총 예상 손익" : "Total PnL"}</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {selected.top_vulnerable.map((item) => {
                const isLeveraged =
                  item.leverage_factor !== "1" && item.leverage_factor !== "1.0";
                const isKrxUnhedgedUs =
                  item.symbol.exchange === "KRX" && item.underlying_currency === "USD";
                return (
                  <TableRow key={`${item.symbol.exchange}:${item.symbol.ticker}`}>
                    <TableCell>
                      <div className="font-medium text-foreground">
                        {isKo ? item.name_ko : item.name_en}
                      </div>
                      <div className="mt-0.5 flex flex-wrap items-center gap-1 text-xs text-muted-foreground">
                        <span>{item.symbol.exchange}:{item.symbol.ticker}</span>
                        {isLeveraged ? (
                          <Badge tone="danger">{item.leverage_factor}x</Badge>
                        ) : null}
                        {isKrxUnhedgedUs ? (
                          <Badge tone="paper">
                            <AlertTriangle size={11} className="mr-0.5 inline" />
                            {isKo ? "환노출" : "Unhedged FX"}
                          </Badge>
                        ) : null}
                      </div>
                    </TableCell>
                    <TableCell className="sl-tabular text-danger-text">
                      {formatSignedKrw(item.equity_shock_krw)}
                    </TableCell>
                    <TableCell
                      className={`sl-tabular ${
                        decimalSign(item.fx_shock_krw) < 0
                          ? "text-danger-text"
                          : decimalSign(item.fx_shock_krw) > 0
                            ? "text-success-text"
                            : "text-muted-foreground"
                      }`}
                    >
                      {formatSignedKrw(item.fx_shock_krw)}
                    </TableCell>
                    <TableCell className="text-right font-semibold sl-tabular text-danger-text">
                      <div>{formatSignedKrw(item.total_pnl_krw)}</div>
                      <div className="text-xs">{formatSignedPct(item.total_pnl_pct)}</div>
                    </TableCell>
                  </TableRow>
                );
              })}
            </TableBody>
          </Table>
        )}
      </Card>
    </div>
  );
}
