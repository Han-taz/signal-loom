"use client";

import { Card } from "@astryxdesign/core/Card";
import { ProgressBar } from "@astryxdesign/core/ProgressBar";
import { Globe, Layers, Link2 } from "lucide-react";

import { Badge } from "@/components/ui";
import { decimalSign, formatMoney, parseScaled, percent } from "@/lib/format";
import type { RiskXRayReport } from "@/lib/risk-schemas";

interface ConcentrationTabProps {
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

export function ConcentrationTab({ report, locale = "ko" }: ConcentrationTabProps) {
  const isKo = locale === "ko";
  const fxPct = ratioToPercentNumber(report.unhedged_usd_ratio_pct);
  const levPct = ratioToPercentNumber(report.leveraged_ratio_pct);

  return (
    <div className="space-y-4" data-testid="concentration-tab">
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
        <Card padding={4}>
          <div className="flex items-center justify-between gap-2">
            <span className="flex items-center gap-1.5 text-xs font-semibold text-foreground">
              <Globe size={14} className="text-accent" />
              {isKo ? "환노출(USD) 자산 비중" : "Unhedged USD exposure"}
            </span>
            <Badge tone={fxPct >= 50 ? "paper" : "neutral"}>
              <span className="sl-tabular">{percent(report.unhedged_usd_ratio_pct)}</span>
            </Badge>
          </div>
          <div className="mt-2">
            <ProgressBar
              value={fxPct}
              max={100}
              label={isKo ? "환노출 비중" : "Unhedged USD ratio"}
              isLabelHidden
              variant={fxPct >= 70 ? "error" : fxPct >= 50 ? "warning" : "accent"}
            />
          </div>
          <p className="mt-2 text-xs text-muted-foreground sl-tabular">
            {formatMoney(report.unhedged_usd_exposure_krw, "KRW")} —{" "}
            {isKo
              ? "미국주식·달러현금·국내상장 환노출 미국ETF 합산"
              : "Includes US stocks, USD cash, and unhedged KRX-listed US ETFs"}
          </p>
        </Card>

        <Card padding={4}>
          <div className="flex items-center justify-between gap-2">
            <span className="flex items-center gap-1.5 text-xs font-semibold text-foreground">
              <Layers size={14} className="text-accent" />
              {isKo ? "레버리지/인버스 비중" : "Leveraged / Inverse exposure"}
            </span>
            <Badge tone={levPct >= 30 ? "danger" : levPct > 0 ? "paper" : "success"}>
              <span className="sl-tabular">{percent(report.leveraged_ratio_pct)}</span>
            </Badge>
          </div>
          <div className="mt-2">
            <ProgressBar
              value={levPct}
              max={100}
              label={isKo ? "레버리지 비중" : "Leveraged ratio"}
              isLabelHidden
              variant={levPct >= 30 ? "error" : levPct > 0 ? "warning" : "success"}
            />
          </div>
          <p className="mt-2 text-xs text-muted-foreground sl-tabular">
            {formatMoney(report.leveraged_exposure_krw, "KRW")}
          </p>
        </Card>
      </div>

      <Card padding={4}>
        <h3 className="mb-3 text-sm font-semibold text-foreground">
          {isKo
            ? "국경초월 테마 편중 (한국 + 미국 + 국내상장 해외ETF 합산)"
            : "Cross-border theme concentration"}
        </h3>
        {report.theme_exposures.length === 0 ? (
          <p className="text-xs text-muted-foreground">
            {isKo ? "보유 종목이 없어 테마 편중이 없습니다." : "No holdings to aggregate."}
          </p>
        ) : (
          <div className="space-y-3">
            {report.theme_exposures.map((theme) => {
              const barVal = ratioToPercentNumber(theme.weight_pct);
              return (
                <div
                  key={theme.theme_id}
                  data-testid={`theme-row-${theme.theme_id}`}
                  className="space-y-1.5 rounded-lg border border-border bg-canvas p-3"
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex items-center gap-2">
                      <span className="text-xs font-semibold text-foreground">
                        {isKo ? theme.label_ko : theme.label_en}
                      </span>
                      {theme.is_concentrated ? (
                        <Badge tone="paper">{isKo ? "편중 주의" : "Concentrated"}</Badge>
                      ) : null}
                    </div>
                    <span className="text-xs font-bold text-foreground sl-tabular">
                      {percent(theme.weight_pct)} ({formatMoney(theme.value_krw, "KRW")})
                    </span>
                  </div>
                  <ProgressBar
                    value={barVal}
                    max={100}
                    label={isKo ? theme.label_ko : theme.label_en}
                    isLabelHidden
                    variant={barVal >= 60 ? "error" : barVal >= 35 ? "warning" : "accent"}
                  />
                  <div className="flex flex-wrap gap-1">
                    {theme.symbols.map((sym) => (
                      <Badge key={sym} tone="neutral">
                        {sym}
                      </Badge>
                    ))}
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </Card>

      <Card padding={4}>
        <div className="mb-3 flex items-center justify-between gap-2">
          <h3 className="flex items-center gap-1.5 text-sm font-semibold text-foreground">
            <Link2 size={15} className="text-accent" />
            {isKo ? "종목 간 동행률 (60일 국경초월 상관관계)" : "Cross-border correlated pairs (60d)"}
          </h3>
          <span className="text-xs text-muted-foreground sl-tabular">
            {isKo
              ? `최소 ${report.correlation_min_overlap_days}영업일`
              : `Min ${report.correlation_min_overlap_days}d`}
          </span>
        </div>

        {report.correlated_pairs.length === 0 ? (
          <p className="text-xs text-muted-foreground">
            {isKo
              ? `최근 ${report.correlation_window_days}일 캐시 일봉 기준 강한 동행(≥50%) 종목 쌍이 없거나 데이터가 아직 충분하지 않습니다.`
              : `No strong correlated pairs (≥50%) found in cached ${report.correlation_window_days}d bars.`}
          </p>
        ) : (
          <div className="space-y-2.5">
            {report.correlated_pairs.map((pair) => {
              const isPositive = decimalSign(pair.correlation) >= 0;
              return (
                <div
                  key={`${pair.symbol_a}-${pair.symbol_b}`}
                  data-testid={`corr-pair-${pair.symbol_a}-${pair.symbol_b}`}
                  className={`rounded-lg border p-3 ${
                    isPositive
                      ? "border-warning-border bg-warning-surface"
                      : "border-success-border bg-success-surface"
                  }`}
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex flex-wrap items-center gap-1.5 text-xs font-semibold text-foreground">
                      <span>{pair.name_a_ko}</span>
                      <span className="text-muted-foreground">↔</span>
                      <span>{pair.name_b_ko}</span>
                      {pair.cross_border ? (
                        <Badge tone="neutral">{isKo ? "한·미 동행" : "KR-US"}</Badge>
                      ) : null}
                    </div>
                    <Badge tone={isPositive ? "paper" : "success"}>
                      <span className="sl-tabular">
                        {isPositive
                          ? `${isKo ? "동행률" : "Corr"} ${percent(pair.correlation)}`
                          : `${isKo ? "역행률" : "Inverse"} ${percent(pair.correlation)}`}
                      </span>
                    </Badge>
                  </div>
                  <p className="mt-1.5 text-xs text-foreground">
                    {isKo ? pair.warning_ko : pair.warning_en}
                  </p>
                  <div className="mt-1 text-xs text-muted-foreground sl-tabular">
                    {pair.symbol_a} · {pair.symbol_b} ({pair.overlap_days}
                    {isKo ? "일" : "d"}, {isKo ? "합산 비중" : "combined"}{" "}
                    {percent(pair.combined_weight_pct)})
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </Card>
    </div>
  );
}
