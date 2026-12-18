"use client";

import { Button } from "@astryxdesign/core/Button";
import { Card } from "@astryxdesign/core/Card";
import { Heading } from "@astryxdesign/core/Heading";
import { HStack } from "@astryxdesign/core/HStack";
import { Text } from "@astryxdesign/core/Text";
import { TextInput } from "@astryxdesign/core/TextInput";
import { VStack } from "@astryxdesign/core/VStack";
import { ArrowRight, ShieldCheck, Sparkles, Wand2 } from "lucide-react";
import { useState, type FormEvent } from "react";

import { Alert, Badge } from "@/components/ui";
import {
  compileStrategyDna,
  refineStrategyDna,
  type StrategyDnaApiOptions,
} from "@/lib/strategy-dna-api";
import type {
  StrategyDnaCompileResponse,
  StrategyDnaDiffItem,
  StrategyDnaPresetSuggestion,
  StrategySpec,
} from "@/lib/strategy-dna-schemas";

export const STRATEGY_DNA_STARTER_CHIPS: readonly StrategyDnaPresetSuggestion[] = [
  {
    label_ko: "엔비디아 -5% 분할매수 + S&P500 방어",
    prompt:
      "엔비디아가 고점 대비 5% 떨어지고 S&P500 200일선 위일 때 10%씩 분할 매수하고 -7% 손절, +15% 익절",
  },
  {
    label_ko: "삼성전자 RSI 30 과매도 반등",
    prompt:
      "삼성전자 RSI 30 이하일 때 20% 비중으로 매수하고 RSI 70 이상이면 매도, 손절 -5%",
  },
  {
    label_ko: "테슬라 20일 돌파 + 트레일링 스탑",
    prompt:
      "테슬라 20일 신고가 돌파할 때 15% 비중으로 매수하고 트레일링 스탑 -7%",
  },
];

export interface StrategyDnaBarProps {
  activeSpec?: StrategySpec | null;
  latestDiff?: readonly StrategyDnaDiffItem[];
  compileSource?: "llm" | "rule_fallback" | null;
  summaryKo?: string;
  warnings?: readonly string[];
  model?: string | null;
  apiOptions?: StrategyDnaApiOptions;
  onCompiled?: (response: StrategyDnaCompileResponse) => void;
  onCompileRequest?: (prompt: string) => Promise<StrategyDnaCompileResponse>;
  onRefineRequest?: (
    spec: StrategySpec,
    instruction: string,
  ) => Promise<StrategyDnaCompileResponse>;
}

export function StrategyDnaBar({
  activeSpec: controlledSpec,
  latestDiff: controlledDiff,
  compileSource: controlledSource,
  summaryKo: controlledSummary,
  warnings: controlledWarnings,
  model = null,
  apiOptions,
  onCompiled,
  onCompileRequest,
  onRefineRequest,
}: StrategyDnaBarProps) {
  const [prompt, setPrompt] = useState("");
  const [refineInput, setRefineInput] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [internalResponse, setInternalResponse] =
    useState<StrategyDnaCompileResponse | null>(null);

  const activeSpec =
    controlledSpec !== undefined
      ? controlledSpec
      : (internalResponse?.spec ?? null);
  const latestDiff =
    controlledDiff !== undefined
      ? controlledDiff
      : (internalResponse?.diff ?? []);
  const compileSource =
    controlledSource !== undefined
      ? controlledSource
      : (internalResponse?.source ?? null);
  const summaryKo =
    controlledSummary !== undefined
      ? controlledSummary
      : (internalResponse?.summary_ko ?? "");
  const warnings =
    controlledWarnings !== undefined
      ? controlledWarnings
      : (internalResponse?.warnings ?? []);
  const suggestions =
    internalResponse?.status === "preset_suggestions"
      ? internalResponse.suggestions
      : [];

  const runCompile = async (nextPrompt: string) => {
    const trimmed = nextPrompt.trim();
    if (!trimmed || busy) {
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const response = onCompileRequest
        ? await onCompileRequest(trimmed)
        : await compileStrategyDna({ prompt: trimmed, model }, apiOptions);
      setInternalResponse(response);
      onCompiled?.(response);
    } catch (err) {
      setError(
        err instanceof Error
          ? err.message
          : "전략을 해석하는 중 오류가 발생했어요.",
      );
    } finally {
      setBusy(false);
    }
  };

  const runRefine = async (instruction: string) => {
    const trimmed = instruction.trim();
    if (!activeSpec || !trimmed || busy) {
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const response = onRefineRequest
        ? await onRefineRequest(activeSpec, trimmed)
        : await refineStrategyDna(
            {
              current_spec: activeSpec,
              instruction: trimmed,
              model,
            },
            apiOptions,
          );
      setInternalResponse(response);
      setRefineInput("");
      onCompiled?.(response);
    } catch (err) {
      setError(
        err instanceof Error
          ? err.message
          : "전략 수정 지시를 적용하지 못했어요.",
      );
    } finally {
      setBusy(false);
    }
  };

  const handleCompileSubmit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    void runCompile(prompt);
  };

  const handleRefineSubmit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    void runRefine(refineInput);
  };

  const handleStarterClick = (chip: StrategyDnaPresetSuggestion) => {
    setPrompt(chip.prompt);
    void runCompile(chip.prompt);
  };

  return (
    <Card
      padding={5}
      data-testid="strategy-dna-bar"
      className="sl-hero-card sl-tabular"
    >
      <VStack gap={4}>
        <HStack justify="between" align="center" gap={3} wrap="wrap">
          <HStack gap={2} align="center">
            <span className="sl-icon-pill bg-backtest-surface text-backtest border border-backtest-border">
              <Sparkles size={16} />
            </span>
            <VStack gap={0}>
              <Heading level={2}>말로 전략 만들기</Heading>
              <Text size="sm" color="secondary">
                한국어로 매수·손절·시장 방어 규칙을 적으면 검증 가능한 전략 그래프로
                바꿔드려요.
              </Text>
            </VStack>
          </HStack>
          <Badge tone="paper" data-testid="dna-policy-badge">
            <ShieldCheck size={12} />
            사람 승인 후 실행 (APPROVAL_REQUIRED)
          </Badge>
        </HStack>

        <form onSubmit={handleCompileSubmit} className="space-y-3">
          <div className="flex flex-col gap-2 sm:flex-row sm:items-end">
            <div className="flex-1">
              <TextInput
                id="strategy-dna-prompt"
                label="전략 설명 입력"
                isLabelHidden
                placeholder="예: 엔비디아가 고점 대비 5% 떨어지고 S&P500 200일선 위일 때 10%씩 분할 매수, -7% 손절"
                value={prompt}
                onChange={setPrompt}
                isDisabled={busy}
                data-testid="dna-prompt-input"
              />
            </div>
            <Button
              type="submit"
              variant="primary"
              label={busy ? "변환 중..." : "전략 만들기"}
              icon={<Wand2 size={15} />}
              isDisabled={busy || prompt.trim().length === 0}
              data-testid="dna-compile-btn"
            />
          </div>

          <div
            className="flex flex-wrap items-center gap-2"
            data-testid="dna-starter-chips"
          >
            <Text size="sm" color="secondary">
              예시로 바로 시작:
            </Text>
            {STRATEGY_DNA_STARTER_CHIPS.map((chip, idx) => (
              <button
                key={chip.label_ko}
                type="button"
                disabled={busy}
                data-testid={`dna-starter-chip-${idx}`}
                onClick={() => handleStarterClick(chip)}
                className="rounded-full border border-border-strong bg-surface-elevated px-3 py-1 text-xs font-medium text-foreground transition-colors hover:border-accent hover:bg-surface-muted disabled:opacity-50"
              >
                {chip.label_ko}
              </button>
            ))}
          </div>
        </form>

        {compileSource === "rule_fallback" && (
          <Alert tone="warning" data-testid="dna-fallback-banner">
            AI 미연결 상태라 규칙 파서로 변환했어요
          </Alert>
        )}

        {warnings
          .filter((w) => !w.includes("규칙 파서로 변환했어요"))
          .map((warning) => (
            <Alert key={warning} tone="info" data-testid="dna-warning-banner">
              {warning}
            </Alert>
          ))}

        {error && (
          <Alert tone="error" data-testid="dna-error-banner">
            {error}
          </Alert>
        )}

        {suggestions.length > 0 && !activeSpec && (
          <div
            className="rounded-lg border border-border bg-surface p-3.5"
            data-testid="dna-preset-suggestions"
          >
            <VStack gap={2}>
              <Text size="sm" weight="semibold">
                {summaryKo ||
                  "종목과 매매 조건을 함께 입력하거나 아래 추천 전략을 선택해 주세요."}
              </Text>
              <HStack gap={2} wrap="wrap">
                {suggestions.map((item) => (
                  <button
                    key={item.label_ko}
                    type="button"
                    disabled={busy}
                    onClick={() => handleStarterClick(item)}
                    className="rounded-md border border-accent bg-backtest-surface px-3 py-1.5 text-xs font-semibold text-backtest transition-opacity hover:opacity-90"
                  >
                    {item.label_ko}
                  </button>
                ))}
              </HStack>
            </VStack>
          </div>
        )}

        {activeSpec && (
          <div
            className="rounded-lg border border-border bg-canvas/60 p-4"
            data-testid="dna-active-summary"
          >
            <VStack gap={3}>
              <HStack justify="between" align="center" gap={2} wrap="wrap">
                <VStack gap={1}>
                  <Text size="sm" color="secondary">
                    현재 적용된 Strategy DNA ({activeSpec.symbol.exchange}:
                    {activeSpec.symbol.ticker})
                  </Text>
                  <Text size="sm" weight="semibold">
                    {summaryKo || activeSpec.name}
                  </Text>
                </VStack>
                <Badge tone="backtest">
                  {activeSpec.order_kind === "limit" ? "지정가 주문" : "시장가 주문"}
                </Badge>
              </HStack>

              {latestDiff.length > 0 && (
                <div
                  className="flex flex-wrap gap-2"
                  data-testid="dna-diff-pills"
                >
                  {latestDiff.map((item) => (
                    <span
                      key={`${item.field}-${item.after}`}
                      data-testid="dna-diff-pill"
                      className="inline-flex items-center gap-1.5 rounded-full border border-success-border bg-success-surface px-2.5 py-1 text-xs font-medium text-success-text"
                    >
                      <span>{item.label_ko}</span>
                      <span className="opacity-80">{item.before}</span>
                      <ArrowRight size={12} />
                      <span className="font-semibold">{item.after}</span>
                    </span>
                  ))}
                </div>
              )}

              <form
                onSubmit={handleRefineSubmit}
                className="flex flex-col gap-2 sm:flex-row sm:items-end"
              >
                <div className="flex-1">
                  <TextInput
                    id="strategy-dna-refine"
                    label="후속 수정 지시"
                    isLabelHidden
                    placeholder="후속 수정: 예) 이런 하락장엔 매수 멈추기, 손절선 -5%로 줄이기"
                    value={refineInput}
                    onChange={setRefineInput}
                    isDisabled={busy}
                    data-testid="dna-refine-input"
                  />
                </div>
                <Button
                  type="submit"
                  variant="secondary"
                  label="수정 적용"
                  isDisabled={busy || refineInput.trim().length === 0}
                  data-testid="dna-refine-btn"
                />
              </form>
            </VStack>
          </div>
        )}
      </VStack>
    </Card>
  );
}
