"use client";

import { Card } from "@astryxdesign/core/Card";
import { Grid } from "@astryxdesign/core/Grid";
import { Heading } from "@astryxdesign/core/Heading";
import { HStack } from "@astryxdesign/core/HStack";
import { Text } from "@astryxdesign/core/Text";
import { VStack } from "@astryxdesign/core/VStack";
import {
  AlertTriangle,
  CheckCircle2,
  ShieldAlert,
  Sparkles,
} from "lucide-react";

import { Badge } from "@/components/ui";
import { compactDecimal, decimalSign } from "@/lib/format";
import type {
  RobustnessGrade,
  RobustnessReport,
} from "@/lib/strategy-dna-schemas";

export interface RobustnessCardProps {
  report: RobustnessReport;
  busy?: boolean;
  onApplyRefinement?: (instruction: string) => void;
}

const GRADE_META: Record<
  RobustnessGrade,
  { label: string; tone: "success" | "paper" | "danger"; summary: string }
> = {
  robust: {
    label: "안정적",
    tone: "success",
    summary: "전반기·후반기 일관성과 ±20% 설정 민감도 검사를 통과했어요.",
  },
  caution: {
    label: "주의 필요",
    tone: "paper",
    summary: "일부 구간 성과 약화 또는 표본 부족 신호가 있어 보완을 권장해요.",
  },
  overfit_risk: {
    label: "과최적화 의심",
    tone: "danger",
    summary: "후반기 성과 급락, 체결 부족, 또는 파라미터 민감도 위험이 감지됐어요.",
  },
};

const DATA_SOURCE_LABELS: Record<RobustnessReport["data_source"], string> = {
  broker: "실제 KIS 일봉",
  cache: "캐시 KIS 일봉",
  sample: "샘플 시뮬레이션",
};

function formatSignedPct(raw: string): string {
  const cleaned = compactDecimal(raw);
  const sign = decimalSign(cleaned);
  return `${sign > 0 ? "+" : ""}${cleaned}%`;
}

function formatRatioPercent(rawRatio: string): string {
  const cleaned = compactDecimal(rawRatio);
  const [intPart = "0", fracPart = ""] = cleaned.split(".");
  const padded = (fracPart + "00").slice(0, 2);
  const pctInt = BigInt(intPart) * 100n + BigInt(padded);
  return `${pctInt.toString()}%`;
}

export function RobustnessCard({
  report,
  busy = false,
  onApplyRefinement,
}: RobustnessCardProps) {
  const meta = GRADE_META[report.grade];
  const passedCount = report.perturbation_outcomes.filter((o) => o.passed).length;
  const totalVariants = report.perturbation_outcomes.length;
  const excessSign = decimalSign(report.excess_return_vs_benchmark_pct);

  return (
    <Card
      padding={5}
      data-testid="robustness-card"
      className="sl-rulebook-card sl-tabular"
    >
      <VStack gap={4}>
        <HStack justify="between" align="center" gap={3} wrap="wrap">
          <HStack gap={2} align="center">
            <Heading level={3}>120일 자동 검증 · 과최적화 진단</Heading>
            <Badge tone={meta.tone} data-testid="robustness-grade-badge">
              {report.grade === "robust" && <CheckCircle2 size={13} />}
              {report.grade === "caution" && <AlertTriangle size={13} />}
              {report.grade === "overfit_risk" && <ShieldAlert size={13} />}
              {meta.label}
            </Badge>
          </HStack>
          <HStack gap={2} align="center">
            <Badge tone="neutral" data-testid="robustness-source-badge">
              {DATA_SOURCE_LABELS[report.data_source]}
            </Badge>
            <Text size="sm" color="secondary">
              검증 {report.evaluated_bars}봉 · 워밍업 {report.warmup_bars}봉
            </Text>
          </HStack>
        </HStack>

        <Text size="sm" color="secondary">
          {meta.summary}
        </Text>

        <Grid columns={{ minWidth: 220, max: 3 }} gap={3}>
          {/* 1. IS / OOS split proof */}
          <div
            className="rounded-lg border border-border bg-surface p-3.5"
            data-testid="robustness-proof-split"
          >
            <VStack gap={1}>
              <Text size="sm" color="secondary">
                전반기(60%) vs 후반기(40%)
              </Text>
              <Text weight="bold">
                {formatSignedPct(report.in_sample_return_pct)} /{" "}
                {formatSignedPct(report.out_of_sample_return_pct)}
              </Text>
              <Text size="sm" color="secondary">
                체결 {report.in_sample_fills}건 → {report.out_of_sample_fills}건 ·
                최대 낙폭 -{compactDecimal(report.full_max_drawdown_pct)}%
              </Text>
            </VStack>
          </div>

          {/* 2. +-20% parameter perturbation proof */}
          <div
            className="rounded-lg border border-border bg-surface p-3.5"
            data-testid="robustness-proof-perturbation"
          >
            <VStack gap={1}>
              <Text size="sm" color="secondary">
                ±20% 파라미터 민감도
              </Text>
              <Text weight="bold">
                {passedCount}/{totalVariants} 통과 (
                {formatRatioPercent(report.perturbation_pass_ratio)})
              </Text>
              <Text size="sm" color="secondary">
                설정을 ±20% 흔들었을 때 성과가 유지되는 비율
              </Text>
            </VStack>
          </div>

          {/* 3. Buy-and-Hold benchmark comparison proof */}
          <div
            className="rounded-lg border border-border bg-surface p-3.5"
            data-testid="robustness-proof-benchmark"
          >
            <VStack gap={1}>
              <Text size="sm" color="secondary">
                단순 보유(Buy &amp; Hold) 비교
              </Text>
              <Text weight="bold">
                <span
                  className={excessSign >= 0 ? "text-profit" : "text-loss"}
                >
                  {formatSignedPct(report.excess_return_vs_benchmark_pct)}
                </span>{" "}
                초과
              </Text>
              <Text size="sm" color="secondary">
                전략 {formatSignedPct(report.full_return_pct)} vs 단순 보유{" "}
                {formatSignedPct(report.benchmark_return_pct)}
              </Text>
            </VStack>
          </div>
        </Grid>

        {report.diagnostics_ko.length > 0 && (
          <ul
            className="space-y-1.5 rounded-lg border border-border bg-canvas/55 p-3 text-xs text-muted-foreground"
            data-testid="robustness-diagnostics"
          >
            {report.diagnostics_ko.map((line) => (
              <li key={line}>• {line}</li>
            ))}
          </ul>
        )}

        {report.suggested_refinements.length > 0 && (
          <VStack gap={2} data-testid="robustness-refinement-chips">
            <HStack gap={1} align="center">
              <Sparkles size={13} className="text-accent" />
              <Text size="sm" weight="semibold" color="secondary">
                원클릭 안전 보완 제안
              </Text>
            </HStack>
            <div className="flex flex-wrap gap-2">
              {report.suggested_refinements.map((item, idx) => (
                <button
                  key={item.label_ko}
                  type="button"
                  disabled={busy || !onApplyRefinement}
                  title={item.reason_ko}
                  data-testid={`robustness-refine-chip-${idx}`}
                  onClick={() => onApplyRefinement?.(item.instruction)}
                  className="rounded-full border border-border-strong bg-surface-elevated px-3 py-1.5 text-xs font-semibold text-foreground transition-colors hover:border-accent hover:bg-surface-muted disabled:opacity-50"
                >
                  {item.label_ko}
                </button>
              ))}
            </div>
          </VStack>
        )}
      </VStack>
    </Card>
  );
}
