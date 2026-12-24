import { Badge } from "@astryxdesign/core/Badge";
import { Card } from "@astryxdesign/core/Card";
import { Heading } from "@astryxdesign/core/Heading";
import { HStack } from "@astryxdesign/core/HStack";
import { SelectableCard } from "@astryxdesign/core/SelectableCard";
import { SelectableCardGroup } from "@astryxdesign/core/SelectableCardGroup";
import { Text } from "@astryxdesign/core/Text";
import { VStack } from "@astryxdesign/core/VStack";
import { BookOpen, CircleDollarSign, TrendingDown, TrendingUp } from "lucide-react";

import { SymbolSearchBox } from "@/components/SymbolSearchBox";
import { Alert, Input, Select } from "@/components/ui";
import { MiniSparkline, sampleSeriesForTicker } from "@/components/ui/sparkline";
import { useI18n } from "@/design-system/i18n";
import type { SignalLoomApiClient } from "@/lib/api";
import { compactDecimal, formatMoney, parseScaled, percent, productMoney } from "@/lib/format";
import { stockName, type PlainRules } from "@/lib/plain-strategy";
import {
  currentPace,
  detectTechnique,
  PACES,
  STRATEGY_TECHNIQUES,
  type StrategyTechniqueKey,
} from "@/lib/recipes";
import type { Currency } from "@/lib/schemas";
import { PRESET_CATEGORIES } from "@/lib/strategy-library";
import {
  ExecutionPolicySchema,
  type ExecutionPolicy,
  type LlmModelsResponse,
  type SymbolSearchItem,
} from "@/lib/workflow-schemas";

interface QuestionsProps {
  client?: SignalLoomApiClient;
  rules: PlainRules;
  policy: ExecutionPolicy;
  llmModels?: LlmModelsResponse | null;
  selectedStockLabel?: string | null;
  onSymbol?: (item: SymbolSearchItem) => void;
  onTechnique?: (technique: StrategyTechniqueKey) => void;
  onPace: (key: string) => void;
  onAllocation: (fraction: string) => void;
  onPolicy: (policy: ExecutionPolicy) => void;
  onAiModel?: (model: string | null) => void;
}

function Question({ number, label }: { number: string; label: string }) {
  return <HStack gap={2} align="center"><Badge label={number} variant="info" /><Heading level={3}>{label}</Heading></HStack>;
}

export function RecipeQuestions({
  client,
  rules,
  policy,
  llmModels = null,
  selectedStockLabel = null,
  onSymbol,
  onTechnique,
  onPace,
  onAllocation,
  onPolicy,
  onAiModel,
}: QuestionsProps) {
  const { locale, messages: { autopilot } } = useI18n();
  const ko = locale === "ko";
  const pace = currentPace(rules);
  const technique = detectTechnique(rules);
  const techniqueMeta = STRATEGY_TECHNIQUES.find((item) => item.key === technique) ?? null;
  const selectedName = rules.symbol ? (selectedStockLabel || stockName(rules.symbol, locale)) : null;
  const speeds = ko ? { slow: ["신중하게", "큰 흐름만"], standard: ["표준", "추천"], fast: ["민감하게", "빠른 반응"] }
    : { slow: ["Slow", "Bigger moves"], standard: ["Standard", "Suggested"], fast: ["Fast", "Quicker response"] };
  const amounts = ko
    ? ["안전 추천", "소액 연습", "적당히", "집중"]
    : ["Safe default", "Practice", "Moderate", "Focused"];
  const weights = ["0.10", "0.20", "0.40", "0.60"];
  const weight = weights.find((choice) => rules.fraction && compactDecimal(choice) === compactDecimal(rules.fraction));
  const currentPct = (() => {
    if (!rules.fraction) return 10;
    const scaled = parseScaled(rules.fraction);
    const pct = Number((scaled.value * 100n) / 10n ** BigInt(scaled.scale));
    return Math.max(1, Math.min(100, Number.isFinite(pct) && pct > 0 ? pct : 10));
  })();
  function applyPercent(rawPct: number) {
    const clamped = Math.max(1, Math.min(100, Math.round(rawPct)));
    const nextFraction = clamped === 100 ? "1.00" : `0.${String(clamped).padStart(2, "0")}`;
    onAllocation(nextFraction);
  }
  const hints = ko ? { DRY_RUN: "주문 없이 알림만", APPROVAL_REQUIRED: "승인 요청만 보내요", AUTO: "가상 자금으로 주문" }
    : { DRY_RUN: "Alerts, no orders", APPROVAL_REQUIRED: "Request only", AUTO: "Virtual funds" };
  return (
    <Card padding={5}>
      <VStack gap={5}>
        <VStack gap={3}>
          <Question number="01" label={ko ? "어떤 종목으로 시작할까요?" : "Which stock would you like to follow?"} />
          {onSymbol && <SymbolSearchBox client={client} onSelect={onSymbol} />}
          {rules.symbol && (
            <HStack gap={2} align="center" wrap="wrap" data-testid="selected-symbol-badge">
              <Text size="sm" color="secondary">
                {ko ? "선택된 종목" : "Selected stock"}
              </Text>
              <Badge
                variant="info"
                label={
                  selectedName
                    ? `${selectedName} · ${rules.symbol.exchange}:${rules.symbol.ticker}`
                    : `${rules.symbol.exchange}:${rules.symbol.ticker}`
                }
              />
            </HStack>
          )}
          {!technique && <Text color="secondary">{ko ? "종목을 고르면 지금 규칙이 새 기본 규칙으로 바뀌어요." : "Choosing a stock replaces the current rules with a new recipe."}</Text>}
        </VStack>
        {rules.windows && <VStack gap={3}>
          <Question number="02" label={ko ? "어떤 투자 기법과 속도를 쓸까요?" : "Which strategy & pace should it use?"} />
          {onTechnique && (
            <label className="grid min-w-0 gap-1.5 text-sm">
              <span>{ko ? "투자 기법" : "Investment technique"}</span>
              <Select
                data-testid="easy-technique-select"
                value={technique ?? ""}
                onChange={({ target }) => {
                  if (target.value) onTechnique(target.value as StrategyTechniqueKey);
                }}
              >
                {!technique && <option value="">{ko ? "직접 설정한 규칙" : "Custom rule"}</option>}
                {PRESET_CATEGORIES.map((category) => {
                  const items = STRATEGY_TECHNIQUES.filter((item) => item.category === category.key);
                  return items.length > 0 && (
                    <optgroup key={category.key} label={category[locale]}>
                      {items.map((item) => (
                        <option key={item.key} value={item.key}>{ko ? item.labelKo : item.labelEn}</option>
                      ))}
                    </optgroup>
                  );
                })}
              </Select>
              {techniqueMeta && (
                <Text size="sm" color="secondary">
                  {ko ? techniqueMeta.hintKo : techniqueMeta.hintEn}
                </Text>
              )}
            </label>
          )}
          {techniqueMeta?.supportsPace && <>
            <SelectableCardGroup value={pace} label={ko ? "반응 속도" : "Pace"} isLabelHidden onChange={onPace}>
              {PACES.map(({ key }) => <SelectableCard key={key} value={key} label={speeds[key].join(" · ")} padding={3} className="flex-1 basis-32">
                <VStack gap={1}><Text weight="semibold">{speeds[key][0]}</Text><Text size="sm" color="secondary">{speeds[key][1]}</Text></VStack>
              </SelectableCard>)}
            </SelectableCardGroup>
            {!pace && <Text color="secondary">{ko ? "직접 설정한 기간을 사용해요." : "Using custom periods."}</Text>}
          </>}
        </VStack>}
        <VStack gap={3}>
          <Question number="03" label={ko ? "얼마를, 어떻게 맡길까요?" : "How much, and who places orders?"} />
          {rules.fraction && (
            <VStack gap={3}>
              <SelectableCardGroup value={weight ?? null} label={ko ? "계좌에서 이 종목에 쓸 비중" : "Target share of account"} onChange={onAllocation}>
                {weights.map((choice, index) => <SelectableCard key={choice} value={choice} label={`${amounts[index]} ${percent(choice)}`} padding={3} className="flex-1 basis-28">
                  <VStack gap={1}><Text size="lg" weight="semibold">{percent(choice)}</Text><Text size="sm" color="secondary">{amounts[index]}</Text></VStack>
                </SelectableCard>)}
              </SelectableCardGroup>
              <div className="rounded-lg border border-border bg-canvas/60 p-3">
                <VStack gap={2}>
                  <HStack justify="between" align="center" gap={2} wrap="wrap">
                    <label htmlFor="allocation-slider" className="text-xs font-semibold text-foreground">
                      {ko ? "세부 비중 직접 조절 (1% ~ 100%)" : "Fine-tune allocation (1% - 100%)"}
                    </label>
                    <HStack align="center" gap={1.5}>
                      {[5, 10, 15, 25].map((presetPct) => (
                        <button
                          key={presetPct}
                          type="button"
                          onClick={() => applyPercent(presetPct)}
                          className={`rounded-md border px-2 py-0.5 text-xs font-medium transition-colors max-sm:min-w-10 ${
                            currentPct === presetPct
                              ? "border-accent bg-accent text-accent-foreground"
                              : "border-border-strong bg-surface text-muted-foreground hover:bg-surface-elevated hover:text-foreground"
                          }`}
                        >
                          {presetPct}%
                        </button>
                      ))}
                      <div className="flex items-center gap-1">
                        <Input
                          type="number"
                          min={1}
                          max={100}
                          step={1}
                          aria-label={ko ? "세부 비중 퍼센트" : "Allocation percent"}
                          data-testid="allocation-percent-input"
                          className="h-8 w-16 px-2 text-right font-mono text-xs"
                          value={String(currentPct)}
                          onChange={({ target }) => {
                            const n = Number.parseInt(target.value, 10);
                            if (Number.isFinite(n)) applyPercent(n);
                          }}
                        />
                        <span className="text-xs font-semibold text-muted-foreground">%</span>
                      </div>
                    </HStack>
                  </HStack>
                  <input
                    id="allocation-slider"
                    data-testid="allocation-slider"
                    type="range"
                    min={1}
                    max={100}
                    step={1}
                    value={currentPct}
                    onChange={({ target }) => applyPercent(Number(target.value))}
                    className="w-full cursor-pointer accent-accent"
                  />
                  <Text size="sm" color="secondary">
                    {currentPct <= 20
                      ? (ko
                          ? `현재 ${currentPct}% · 기본 종목당 한도(20%) 이내예요. (1,000만원 계좌 기준 10% 이하면 1회 매수 100만원 한도도 바로 통과)`
                          : `Currently ${currentPct}% — within the default 20% per-symbol risk limit.`)
                      : (ko
                          ? `현재 ${currentPct}% · 기본 안전 한도(종목 최대 20%)보다 높아 자동 주문 시 차단될 수 있어요.`
                          : `Currently ${currentPct}% — exceeds the default 20% single-symbol risk cap.`)}
                  </Text>
                </VStack>
              </div>
            </VStack>
          )}
          <SelectableCardGroup value={policy} label={ko ? "주문 방식" : "Order permissions"} onChange={(value) => onPolicy(ExecutionPolicySchema.parse(value))}>
            {(["DRY_RUN", "APPROVAL_REQUIRED", "AUTO"] as const).map((key) => (
              <SelectableCard key={key} value={key} label={autopilot.policies[key]} padding={3} className="flex-1 basis-32">
                <VStack gap={1}><Text weight="semibold">{autopilot.policies[key]}</Text><Text size="sm" color="secondary">{hints[key]}</Text></VStack>
              </SelectableCard>
            ))}
          </SelectableCardGroup>
        </VStack>
        {rules.windows && onAiModel && (() => {
          const models = llmModels?.models ?? [];
          const defaultModel = llmModels?.default_model ?? "";
          const activeValue = rules.aiEnabled ? (rules.aiModel ?? "") : "__off__";
          const hasExplicit = activeValue !== "__off__" && activeValue !== "" && !models.includes(activeValue);
          return (
            <VStack gap={3}>
              <Question number="04" label={ko ? "AI 보조 판단을 함께 쓸까요? (선택)" : "Add AI second opinion? (Optional)"} />
              <label className="grid min-w-0 gap-1.5 text-sm">
                <span>{ko ? "사용할 AI 모델" : "AI model"}</span>
                <Select
                  data-testid="easy-ai-model-select"
                  value={activeValue}
                  onChange={({ target }) => {
                    onAiModel(target.value === "__off__" ? null : target.value);
                  }}
                >
                  <option value="__off__">{ko ? "사용 안 함 (기술적 규칙만 사용)" : "Off (technical rules only)"}</option>
                  <option value="">
                    {defaultModel
                      ? (ko ? `AI 사용 · 서버 기본값 (${defaultModel})` : `Enable AI · Server default (${defaultModel})`)
                      : (ko ? "AI 사용 · 서버 기본값" : "Enable AI · Server default")}
                  </option>
                  {hasExplicit && <option value={activeValue}>{activeValue}</option>}
                  {models.map((modelId) => (
                    <option key={modelId} value={modelId}>{modelId}</option>
                  ))}
                </Select>
              </label>
              <Text size="sm" color="secondary">
                {llmModels?.configured
                  ? (ko
                      ? `LiteLLM에 연결된 ${models.length}개 모델 중 원하는 모델을 고를 수 있어요. 백테스트에서는 과거 추세 규칙으로 결정론 계산해요.`
                      : `Choose any of ${models.length} models connected via LiteLLM. Backtests remain deterministic.`)
                  : (ko
                      ? "LiteLLM 모델 목록이 없어도 기본값으로 설정할 수 있어요. 미연결 시 안전하게 거래를 보류해요."
                      : "You can still choose the default model; unconfigured proxies fail closed to neutral.")}
              </Text>
            </VStack>
          );
        })()}
      </VStack>
    </Card>
  );
}

export function RulePreview({ rules, cash, currency, policy, llmDefaultModel }: {
  rules: PlainRules; cash: string | null; currency: Currency; policy: ExecutionPolicy; llmDefaultModel?: string;
}) {
  const { locale, messages: { autopilot } } = useI18n();
  const ko = locale === "ko";
  const allocation = cash && rules.fraction ? productMoney(cash, rules.fraction, currency) : null;
  const parsedFraction = rules.fraction ? parseScaled(rules.fraction) : null;
  const exceedsDefaultWeight =
    parsedFraction !== null &&
    parsedFraction.value * 5n > 10n ** BigInt(parsedFraction.scale);
  const series = rules.symbol ? sampleSeriesForTicker(rules.symbol.ticker) : null;
  const rows = [
    { title: ko ? "언제 사나요?" : "When do I buy?", value: rules.buy, icon: TrendingUp, pill: "bg-profit-surface text-profit" },
    { title: ko ? "얼마나 사나요?" : "How much?", value: rules.size, icon: CircleDollarSign, pill: "bg-backtest-surface text-backtest" },
    { title: ko ? "언제 파나요?" : "When do I sell?", value: rules.sell, icon: TrendingDown, pill: "bg-loss-surface text-loss" },
  ];
  return (
    <div data-testid="plain-rules" className="sl-rulebook-card sl-tabular p-5">
      <VStack gap={4}>
        <HStack justify="between" wrap="wrap" align="center" gap={2}>
          <Heading level={2}>{ko ? "내 자동매매 규칙서" : "My trading rules"}</Heading><Badge label={rules.tag} variant="info" />
        </HStack>
        <Text aria-live="polite" weight="medium">{rules.summary}</Text>
        {series && rules.symbol && (
          <div className="sl-sparkline-box p-3">
            <HStack justify="between" align="center" gap={2} className="mb-1">
              <Text size="sm" color="secondary">
                {ko ? `${rules.symbol.ticker} 샘플 ${series.days}일 흐름` : `${rules.symbol.ticker} ${series.days}-day sample`}
              </Text>
              <span className={`text-sm font-bold ${series.positive ? "text-profit" : "text-loss"}`}>{series.changePct}</span>
            </HStack>
            <MiniSparkline values={series.closes} positive={series.positive} label={`${rules.symbol.ticker} ${series.changePct}`} height={48} />
          </div>
        )}
        <VStack gap={3}>
          {rules.supported && rows.map(({ title, value, icon: Icon, pill }) => (
            <HStack key={title} align="start" gap={3}>
              <span className={`sl-icon-pill ${pill}`}><Icon size={18} /></span>
              <VStack gap={1}>
                <Text weight="semibold">{title}</Text><Text color="secondary">{value}</Text>
                {value === rules.size && cash && allocation && <Text size="sm" weight="medium">
                  {ko ? `예: ${formatMoney(cash, currency).replace(" KRW", "원")} 중 ${allocation.replace(" KRW", "원")}`
                    : `Example: ${allocation} of ${formatMoney(cash, currency)}`}
                </Text>}
              </VStack>
            </HStack>
          ))}
        </VStack>
        <HStack gap={2} wrap="wrap" align="center">
          <Badge label={autopilot.policies[policy]} variant={policy === "AUTO" ? "warning" : "neutral"} />
          {rules.aiEnabled && (
            <Badge
              variant="info"
              label={`AI · ${rules.aiModel || llmDefaultModel || (ko ? "기본 모델" : "Default")}`}
            />
          )}
          {rules.orderKind && <Text size="sm" color="secondary">{rules.orderKind === "limit" ? (ko ? "지정가" : "Limit price") : (ko ? "시장가" : "Market price")}</Text>}
        </HStack>
        {policy === "AUTO" && exceedsDefaultWeight && (
          <Alert tone="warning" className="text-xs">
            {ko
              ? "기본 안전 한도(1회 매수 최대 100만원 · 종목당 최대 20%)보다 큰 비중이에요. 실제 자동 주문을 넣으려면 비중을 낮추거나 백엔드 리스크 한도(RISK_MAX_*)를 조정해 주세요."
              : "This exceeds default risk limits (1M KRW per buy order, 20% per symbol). Lower the allocation or update backend RISK_MAX_* settings before auto-ordering."}
          </Alert>
        )}
        <details className="rounded-lg border border-border bg-canvas/50 px-3 py-2.5">
          <summary className="flex items-center gap-2 text-sm font-semibold"><BookOpen size={16} className="text-accent" />{ko ? "용어 쉽게 보기" : "Explain the terms"}</summary>
          <VStack gap={2} className="mt-3">
            {autopilot.glossary.map(([term, definition]) => <details key={term} className="rounded-md bg-surface px-3 py-2">
              <summary className="text-sm font-medium">{term}</summary><Text size="sm" color="secondary">{definition}</Text>
            </details>)}
          </VStack>
        </details>
      </VStack>
    </div>
  );
}
