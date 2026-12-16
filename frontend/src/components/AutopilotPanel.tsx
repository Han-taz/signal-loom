import { Badge } from "@astryxdesign/core/Badge";
import { Button } from "@astryxdesign/core/Button";
import { Card } from "@astryxdesign/core/Card";
import { Grid } from "@astryxdesign/core/Grid";
import { Heading } from "@astryxdesign/core/Heading";
import { HStack } from "@astryxdesign/core/HStack";
import { Text } from "@astryxdesign/core/Text";
import { VStack } from "@astryxdesign/core/VStack";
import { ArrowRight, ChartSpline, Mountain, Plus, TrendingUp } from "lucide-react";

import { AutopilotActions, type PaperSafety } from "@/components/AutopilotActions";
import { useI18n } from "@/design-system/i18n";
import type { SignalLoomApiClient } from "@/lib/api";
import { STOCKS, translateStrategy } from "@/lib/plain-strategy";
import type { StrategySchedule, WorkflowGraph } from "@/lib/workflow-schemas";

const GALLERY_META = {
  "005930": {
    icon: ChartSpline,
    badge: "success" as const,
    ko: { market: "국내 주식", tag: "입문 추천", desc: "단기 주가가 최근 평균을 넘으면 사고, 흐름이 꺾이면 알아서 팔아요." },
    en: { market: "KR Equity", tag: "Starter pick", desc: "Buys when short-term momentum rises above average and exits when it fades." },
  },
  AAPL: {
    icon: TrendingUp,
    badge: "warning" as const,
    ko: { market: "미국 주식", tag: "적극 추세", desc: "상승 힘이 붙을 때 따라 들어가고, 추세가 약해지면 손실을 줄여줘요." },
    en: { market: "US Equity", tag: "Momentum", desc: "Follows upward momentum and trims exposure once strength cools off." },
  },
  MSFT: {
    icon: Mountain,
    badge: "info" as const,
    ko: { market: "미국 주식", tag: "균형형", desc: "큰 변동에 흔들리지 않도록 여유 있게 상승 추세를 따라가요." },
    en: { market: "US Equity", tag: "Balanced", desc: "Tracks broader trends steadily without overreacting to short dips." },
  },
} as const;

interface PanelProps {
  schedules: StrategySchedule[] | null | undefined;
  workflows: WorkflowGraph[] | null;
  client: SignalLoomApiClient;
  safety: PaperSafety;
  refresh: () => Promise<void>;
}

export function AutopilotPanel({ schedules, workflows, client, safety, refresh }: PanelProps) {
  const { locale, messages: { autopilot, workspace } } = useI18n();
  const ko = locale === "ko";
  return (
    <VStack gap={3}>
      <HStack justify="between" align="center" gap={3} wrap="wrap">
        <Heading level={2}>{ko ? "지금 내 자동매매" : "My autopilots"}</Heading>
        {schedules?.length !== 0 && <Button href="/studio" label={ko ? "새로 만들기" : "Create one"} icon={<Plus size={16} />} />}
      </HStack>
      {!schedules ? <Text color="secondary">{schedules === null ? workspace.unavailable : (ko ? "일정 확인 중…" : "Checking schedules…")}</Text> : schedules.length === 0 ? (
        <VStack gap={3}>
          <Card padding={5}>
            <HStack wrap="wrap" justify="between" align="center" gap={3}>
              <VStack gap={1}>
                <Heading level={3}>{ko ? "어떤 종목을 따라가 볼까요?" : "Which stock would you like to follow?"}</Heading>
                <Text color="secondary">{ko ? "모의투자라 실제 돈이 나가지 않아요. 추천 전략을 고르거나 질문 3개로 바로 시작해 보세요." : "Paper mode uses zero real money. Pick a starter strategy or answer three quick questions."}</Text>
              </VStack>
              <Button href="/studio" variant="primary" label={ko ? "3분 만에 첫 자동매매 만들기" : "Create your first autopilot in 3 minutes"} endContent={<ArrowRight size={16} />} />
            </HStack>
          </Card>
          <Grid columns={{ minWidth: 245, max: 3 }} gap={3}>
            {STOCKS.map((stock) => {
              const meta = GALLERY_META[stock.ticker];
              const Icon = meta.icon;
              const copy = meta[locale];
              return (
                <Card key={stock.ticker} padding={4} variant="muted">
                  <VStack height="100%" gap={4} justify="between">
                    <VStack gap={2}>
                      <HStack align="center" justify="between" gap={2}>
                        <HStack align="center" gap={2}>
                          <Icon size={18} aria-hidden />
                          <Text size="sm" color="secondary">{copy.market}</Text>
                        </HStack>
                        <Badge variant={meta.badge} label={copy.tag} />
                      </HStack>
                      <Heading level={3}>{stock[locale]}</Heading>
                      <Text size="sm" color="secondary">{copy.desc}</Text>
                    </VStack>
                    <Button
                      href={`/studio?stock=${stock.ticker}`}
                      width="100%"
                      variant="secondary"
                      label={ko ? `${stock[locale]} 따라하기` : `Follow ${stock[locale]}`}
                      endContent={<ArrowRight size={16} />}
                    />
                  </VStack>
                </Card>
              );
            })}
          </Grid>
        </VStack>
      ) : (
        <Grid columns={{ minWidth: 345, max: 3 }} gap={3}>
          {schedules.map((schedule) => {
            const graph = workflows?.find(({ id }) => id === schedule.workflow_id);
            const policy = schedule.execution_policy === "AUTO" ? (ko ? "자동 주문" : "Automatic orders") : autopilot.policies[schedule.execution_policy];
            return (
              <Card key={schedule.schedule_id} padding={5}>
                <VStack gap={3}>
                  <HStack wrap="wrap" gap={2} align="center" justify="between">
                    <Heading level={3}>{schedule.name}</Heading>
                    <Badge variant={schedule.enabled ? "success" : "neutral"} label={schedule.enabled ? (ko ? "켜짐" : "Enabled") : (ko ? "일시중지 중" : "Paused")} />
                  </HStack>
                  <Text>{graph ? translateStrategy(graph, locale).summary : workspace.unavailable}</Text>
                  <Text size="sm" color="secondary">{policy} · {schedule.market_hours_only ? (ko ? "정규장만" : "Market hours") : (ko ? "장외 포함" : "All hours")}
                    {schedule.last_status && ` · ${autopilot.runStates[schedule.last_status] ?? schedule.last_status}`}</Text>
                  <AutopilotActions home schedule={schedule} client={client} safety={safety} refresh={refresh} />
                </VStack>
              </Card>
            );
          })}
        </Grid>
      )}
    </VStack>
  );
}
