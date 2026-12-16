import { Badge } from "@astryxdesign/core/Badge";
import { Card } from "@astryxdesign/core/Card";
import { Heading } from "@astryxdesign/core/Heading";
import { HStack } from "@astryxdesign/core/HStack";
import { SelectableCard } from "@astryxdesign/core/SelectableCard";
import { SelectableCardGroup } from "@astryxdesign/core/SelectableCardGroup";
import { Text } from "@astryxdesign/core/Text";
import { VStack } from "@astryxdesign/core/VStack";
import { BookOpen, CircleDollarSign, TrendingDown, TrendingUp } from "lucide-react";

import { StockPicker } from "@/components/StockPicker";
import { useI18n } from "@/design-system/i18n";
import { compactDecimal, formatMoney, percent, productMoney } from "@/lib/format";
import type { PlainRules } from "@/lib/plain-strategy";
import { currentPace, PACES } from "@/lib/recipes";
import type { Currency } from "@/lib/schemas";
import { ExecutionPolicySchema, type ExecutionPolicy } from "@/lib/workflow-schemas";

interface QuestionsProps {
  rules: PlainRules;
  policy: ExecutionPolicy;
  onStock: (ticker: string) => void;
  onPace: (key: string) => void;
  onAllocation: (fraction: string) => void;
  onPolicy: (policy: ExecutionPolicy) => void;
}

function Question({ number, label }: { number: string; label: string }) {
  return <HStack gap={2} align="center"><Badge label={number} variant="info" /><Heading level={3}>{label}</Heading></HStack>;
}

export function RecipeQuestions({ rules, policy, onStock, onPace, onAllocation, onPolicy }: QuestionsProps) {
  const { locale, messages: { autopilot } } = useI18n();
  const ko = locale === "ko";
  const pace = currentPace(rules);
  const speeds = ko ? { slow: ["신중하게", "큰 흐름만"], standard: ["표준", "추천"], fast: ["민감하게", "빠른 반응"] }
    : { slow: ["Slow", "Bigger moves"], standard: ["Standard", "Suggested"], fast: ["Fast", "Quicker response"] };
  const amounts = ko ? ["소액 연습", "적당히", "추천"] : ["Practice", "Moderate", "Suggested"];
  const weights = ["0.20", "0.40", "0.60"];
  const weight = weights.find((choice) => rules.fraction && compactDecimal(choice) === compactDecimal(rules.fraction));
  const hints = ko ? { DRY_RUN: "주문 없이 알림만", APPROVAL_REQUIRED: "승인 요청만 보내요", AUTO: "가상 자금으로 주문" }
    : { DRY_RUN: "Alerts, no orders", APPROVAL_REQUIRED: "Request only", AUTO: "Virtual funds" };
  return (
    <Card padding={5}>
      <VStack gap={5}>
        <VStack gap={3}>
          <Question number="01" label={ko ? "어떤 종목으로 시작할까요?" : "Which stock would you like to follow?"} />
          <StockPicker value={rules.symbol?.ticker ?? null} onChange={onStock} />
          {!rules.windows && <Text color="secondary">{ko ? "종목을 고르면 지금 규칙이 새 기본 규칙으로 바뀌어요." : "Choosing a stock replaces the current rules with a new recipe."}</Text>}
        </VStack>
        {rules.windows && <VStack gap={3}>
          <Question number="02" label={ko ? "어떤 속도로 따라갈까요?" : "How quickly should it react?"} />
          <SelectableCardGroup value={pace} label={ko ? "반응 속도" : "Pace"} isLabelHidden onChange={onPace}>
            {PACES.map(({ key }) => <SelectableCard key={key} value={key} label={speeds[key].join(" · ")} padding={3} className="flex-1 basis-32">
              <VStack gap={1}><Text weight="semibold">{speeds[key][0]}</Text><Text size="sm" color="secondary">{speeds[key][1]}</Text></VStack>
            </SelectableCard>)}
          </SelectableCardGroup>
          {!pace && <Text color="secondary">{ko ? "직접 설정한 기간을 사용해요." : "Using custom periods."}</Text>}
        </VStack>}
        <VStack gap={3}>
          <Question number="03" label={ko ? "얼마를, 어떻게 맡길까요?" : "How much, and who places orders?"} />
          {rules.fraction && <SelectableCardGroup value={weight ?? null} label={ko ? "계좌에서 이 종목에 쓸 비중" : "Target share of account"} onChange={onAllocation}>
            {weights.map((choice, index) => <SelectableCard key={choice} value={choice} label={`${amounts[index]} ${percent(choice)}`} padding={3} className="flex-1 basis-32">
              <VStack gap={1}><Text size="lg" weight="semibold">{percent(choice)}</Text><Text size="sm" color="secondary">{amounts[index]}</Text></VStack>
            </SelectableCard>)}
          </SelectableCardGroup>}
          <SelectableCardGroup value={policy} label={ko ? "주문 방식" : "Order permissions"} onChange={(value) => onPolicy(ExecutionPolicySchema.parse(value))}>
            {(["DRY_RUN", "APPROVAL_REQUIRED", "AUTO"] as const).map((key) => (
              <SelectableCard key={key} value={key} label={autopilot.policies[key]} padding={3} className="flex-1 basis-32">
                <VStack gap={1}><Text weight="semibold">{autopilot.policies[key]}</Text><Text size="sm" color="secondary">{hints[key]}</Text></VStack>
              </SelectableCard>
            ))}
          </SelectableCardGroup>
        </VStack>
      </VStack>
    </Card>
  );
}

export function RulePreview({ rules, cash, currency, policy }: {
  rules: PlainRules; cash: string | null; currency: Currency; policy: ExecutionPolicy;
}) {
  const { locale, messages: { autopilot } } = useI18n();
  const ko = locale === "ko";
  const allocation = cash && rules.fraction ? productMoney(cash, rules.fraction, currency) : null;
  const rows = [
    { title: ko ? "언제 사나요?" : "When do I buy?", value: rules.buy, icon: TrendingUp },
    { title: ko ? "얼마나 사나요?" : "How much?", value: rules.size, icon: CircleDollarSign },
    { title: ko ? "언제 파나요?" : "When do I sell?", value: rules.sell, icon: TrendingDown },
  ];
  return (
    <Card padding={5} data-testid="plain-rules" className="sl-tabular">
      <VStack gap={4}>
        <HStack justify="between" wrap="wrap" align="center" gap={2}>
          <Heading level={2}>{ko ? "내 자동매매 규칙서" : "My trading rules"}</Heading><Badge label={rules.tag} variant="info" />
        </HStack>
        <Text aria-live="polite" weight="medium">{rules.summary}</Text>
        {rules.supported && rows.map(({ title, value, icon: Icon }) => (
          <HStack key={title} align="start" gap={3}>
            <Icon size={19} className="shrink-0 text-accent" />
            <VStack gap={1}>
              <Text weight="semibold">{title}</Text><Text color="secondary">{value}</Text>
              {value === rules.size && cash && allocation && <Text size="sm" weight="medium">
                {ko ? `예: ${formatMoney(cash, currency).replace(" KRW", "원")} 중 ${allocation.replace(" KRW", "원")}`
                  : `Example: ${allocation} of ${formatMoney(cash, currency)}`}
              </Text>}
            </VStack>
          </HStack>
        ))}
        <HStack gap={2} wrap="wrap" align="center">
          <Badge label={autopilot.policies[policy]} variant={policy === "AUTO" ? "warning" : "neutral"} />
          {rules.orderKind && <Text size="sm" color="secondary">{rules.orderKind === "limit" ? (ko ? "지정가" : "Limit price") : (ko ? "시장가" : "Market price")}</Text>}
        </HStack>
        <details>
          <summary className="flex items-center gap-2 text-sm font-semibold"><BookOpen size={16} />{ko ? "용어 쉽게 보기" : "Explain the terms"}</summary>
          <VStack gap={2} className="mt-3">
            {autopilot.glossary.map(([term, definition]) => <details key={term}>
              <summary className="text-sm">{term}</summary><Text size="sm" color="secondary">{definition}</Text>
            </details>)}
          </VStack>
        </details>
      </VStack>
    </Card>
  );
}
