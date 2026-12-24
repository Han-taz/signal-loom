import { Badge } from "@astryxdesign/core/Badge";
import { Button } from "@astryxdesign/core/Button";
import { Card } from "@astryxdesign/core/Card";
import { Grid } from "@astryxdesign/core/Grid";
import { Heading } from "@astryxdesign/core/Heading";
import { HStack } from "@astryxdesign/core/HStack";
import { SegmentedControl, SegmentedControlItem } from "@astryxdesign/core/SegmentedControl";
import { Text } from "@astryxdesign/core/Text";
import { VStack } from "@astryxdesign/core/VStack";
import { ArrowRight, ChartSpline, GitCompareArrows, Mountain, Plus, ReceiptText, TrendingUp } from "lucide-react";
import { useState } from "react";

import { AutopilotActions, type PaperSafety } from "@/components/AutopilotActions";
import { ShadowArenaPanel } from "@/components/shadow/ShadowArenaPanel";
import { Alert } from "@/components/ui";
import { MiniSparkline, sampleSeriesForTicker } from "@/components/ui/sparkline";
import { useI18n } from "@/design-system/i18n";
import type { SignalLoomApiClient } from "@/lib/api";
import { STOCKS, translateStrategy } from "@/lib/plain-strategy";
import type { StrategySchedule, WorkflowGraph } from "@/lib/workflow-schemas";

function explainScheduleError(raw: string, ko: boolean): string {
  if (raw.includes("order_notional_exceeds_limit")) {
    return ko
      ? "1회 최대 매수 금액 한도(기본 100만원)를 초과해 리스크 엔진이 주문을 차단했어요. 비중을 낮추거나 한도 설정을 조정해 주세요."
      : "Blocked by the per-order notional risk cap (default 1,000,000 KRW). Lower the share or raise the risk cap.";
  }
  if (raw.includes("symbol_weight_exceeds_limit")) {
    return ko
      ? "한 종목 최대 비중 한도(기본 20%)를 초과해 리스크 엔진이 주문을 차단했어요. 비중을 20% 이하로 낮추거나 한도를 조정해 주세요."
      : "Blocked by the single-symbol weight risk cap (default 20%). Lower the allocation or raise the risk cap.";
  }
  if (raw.includes("EGW00215") || raw.includes("EGW00201")) {
    return ko
      ? "증권사 초당 호출 한도를 잠시 초과해 주문이 거절됐어요. 잠시 후 다시 시도해 주세요."
      : "Broker rate limit was briefly exceeded. Please try again shortly.";
  }
  if (raw.includes("macro_blackout_blocked")) {
    return ko
      ? "FOMC·CPI·고용지표 발표 전후 야간 방패 블랙아웃 중이라 신규 매수를 안전하게 건너뛰었어요."
      : "New buy paused during the Sleep Mode macro blackout window.";
  }
  if (raw.includes("sleep_mode_blocked") || raw.includes("sleep_mode_capped_to_zero")) {
    return ko
      ? "미장 야간 방패 설정에 따라 간밤 신규 매수를 보류했어요 (손절·익절 매도는 정상 작동)."
      : "New buy held by Sleep Mode overnight protection (protective sells stay active).";
  }
  if (raw.includes("node_timeout")) {
    return ko
      ? "증권사 시세·잔고 조회가 지연되어 이번 실행이 중단됐어요. 다음 주기에 자동으로 다시 확인해요."
      : "Broker lookup timed out during this run. It will retry on the next cycle.";
  }
  return raw;
}

const GALLERY_META = {
  "005930": {
    icon: ChartSpline,
    badge: "success" as const,
    pillTone: "bg-success-surface text-success-text",
    stability: 4,
    ko: { market: "국내 주식 · KRX", tag: "입문 추천", level: "안정적", desc: "단기 주가가 최근 평균을 넘으면 사고, 흐름이 꺾이면 알아서 팔아요." },
    en: { market: "KR Equity · KRX", tag: "Starter pick", level: "Steady", desc: "Buys when short-term momentum rises above average and exits when it fades." },
  },
  AAPL: {
    icon: TrendingUp,
    badge: "warning" as const,
    pillTone: "bg-paper-surface text-paper",
    stability: 3,
    ko: { market: "미국 주식 · NASDAQ", tag: "적극 추세", level: "활동적", desc: "상승 힘이 붙을 때 따라 들어가고, 추세가 약해지면 손실을 줄여줘요." },
    en: { market: "US Equity · NASDAQ", tag: "Momentum", level: "Active", desc: "Follows upward momentum and trims exposure once strength cools off." },
  },
  MSFT: {
    icon: Mountain,
    badge: "info" as const,
    pillTone: "bg-backtest-surface text-backtest",
    stability: 4,
    ko: { market: "미국 주식 · NASDAQ", tag: "균형형", level: "균형", desc: "큰 변동에 흔들리지 않도록 여유 있게 상승 추세를 따라가요." },
    en: { market: "US Equity · NASDAQ", tag: "Balanced", level: "Balanced", desc: "Tracks broader trends steadily without overreacting to short dips." },
  },
} as const;

interface PanelProps {
  schedules: StrategySchedule[] | null | undefined;
  workflows: WorkflowGraph[] | null;
  client: SignalLoomApiClient;
  safety: PaperSafety;
  refresh: () => Promise<void>;
  onInspectReceipts?: (schedule: StrategySchedule) => void;
  onOpenParallel?: (schedule: StrategySchedule) => void;
}

export function AutopilotPanel({
  schedules,
  workflows,
  client,
  safety,
  refresh,
  onInspectReceipts,
  onOpenParallel,
}: PanelProps) {
  const { locale, messages: { autopilot, workspace } } = useI18n();
  const ko = locale === "ko";
  const [viewMode, setViewMode] = useState<"autopilot" | "shadow">("autopilot");
  return (
    <VStack gap={3}>
      <HStack justify="between" align="center" gap={3} wrap="wrap">
        <HStack align="center" gap={3} wrap="wrap">
          <Heading level={2}>{ko ? "지금 내 자동매매" : "My autopilots"}</Heading>
          <SegmentedControl
            label={ko ? "자동매매 보기 전환" : "Autopilot view"}
            value={viewMode}
            onChange={(next) => setViewMode(next === "shadow" ? "shadow" : "autopilot")}
          >
            <SegmentedControlItem value="autopilot" label={ko ? "내 자동매매" : "My schedules"} />
            <SegmentedControlItem value="shadow" label={ko ? "모의 경주장" : "Shadow arena"} />
          </SegmentedControl>
        </HStack>
        {viewMode === "autopilot" && schedules?.length !== 0 && (
          <Button href="/studio" label={ko ? "새로 만들기" : "Create one"} icon={<Plus size={16} />} />
        )}
      </HStack>
      {viewMode === "shadow" ? (
        <ShadowArenaPanel />
      ) : !schedules ? <Text color="secondary">{schedules === null ? workspace.unavailable : (ko ? "일정 확인 중…" : "Checking schedules…")}</Text> : schedules.length === 0 ? (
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
          <Grid columns={{ minWidth: 260, max: 3 }} gap={4}>
            {STOCKS.map((stock) => {
              const meta = GALLERY_META[stock.ticker];
              const Icon = meta.icon;
              const copy = meta[locale];
              const series = sampleSeriesForTicker(stock.ticker);
              return (
                <div key={stock.ticker} className="sl-strategy-card flex h-full flex-col justify-between gap-4 p-5">
                  <VStack gap={3}>
                    <HStack align="center" justify="between" gap={2}>
                      <HStack align="center" gap={2}>
                        <span className={`sl-icon-pill ${meta.pillTone}`}><Icon size={18} aria-hidden /></span>
                        <VStack gap={0}>
                          <Text size="sm" color="secondary">{copy.market}</Text>
                          <Heading level={3}>{stock[locale]}</Heading>
                        </VStack>
                      </HStack>
                      <Badge variant={meta.badge} label={copy.tag} />
                    </HStack>
                    {series && (
                      <div className="sl-sparkline-box p-3">
                        <HStack justify="between" align="center" gap={2} className="mb-1.5">
                          <Text size="sm" color="secondary">
                            {ko ? `샘플 ${series.days}일 흐름` : `${series.days}-day sample`}
                          </Text>
                          <span className={`sl-tabular text-sm font-bold ${series.positive ? "text-profit" : "text-loss"}`}>
                            {series.changePct}
                          </span>
                        </HStack>
                        <MiniSparkline
                          values={series.closes}
                          positive={series.positive}
                          label={`${stock[locale]} ${series.changePct}`}
                          height={54}
                        />
                      </div>
                    )}
                    <Text size="sm" color="secondary">{copy.desc}</Text>
                    <HStack align="center" justify="between" gap={2}>
                      <Text size="sm" color="secondary">{ko ? "성향" : "Profile"} · {copy.level}</Text>
                      <span className="inline-flex items-center gap-1" aria-hidden>
                        {[1, 2, 3, 4, 5].map((dot) => (
                          <span
                            key={dot}
                            className={`size-2 rounded-full ${dot <= meta.stability ? "bg-accent" : "bg-surface-muted"}`}
                          />
                        ))}
                      </span>
                    </HStack>
                  </VStack>
                  <Button
                    href={`/studio?stock=${stock.ticker}`}
                    width="100%"
                    variant="secondary"
                    label={ko ? `${stock[locale]} 따라하기` : `Follow ${stock[locale]}`}
                    endContent={<ArrowRight size={16} />}
                  />
                </div>
              );
            })}
          </Grid>
        </VStack>
      ) : (
        <VStack gap={4}>
          <Grid columns={{ minWidth: 345, max: 3 }} gap={4}>
            {schedules.map((schedule) => {
              const graph = workflows?.find(({ id }) => id === schedule.workflow_id);
              const translated = graph ? translateStrategy(graph, locale) : null;
              const ticker = translated?.symbol?.ticker;
              const series = ticker ? sampleSeriesForTicker(ticker) : null;
              const policy = schedule.execution_policy === "AUTO" ? (ko ? "자동 주문" : "Automatic orders") : autopilot.policies[schedule.execution_policy];
              return (
                <div key={schedule.schedule_id} className="sl-strategy-card flex h-full flex-col justify-between gap-4 p-5">
                  <VStack gap={3}>
                    <HStack wrap="wrap" gap={2} align="center" justify="between">
                      <HStack align="center" gap={2}>
                        <span className={`size-2.5 rounded-full ${schedule.enabled ? "sl-live-dot bg-success" : "bg-muted-foreground"}`} />
                        <Heading level={3}>{schedule.name}</Heading>
                      </HStack>
                      <Badge variant={schedule.enabled ? "success" : "neutral"} label={schedule.enabled ? (ko ? "켜짐" : "Enabled") : (ko ? "일시중지 중" : "Paused")} />
                    </HStack>
                    {series && ticker && (
                      <div className="sl-sparkline-box p-2.5">
                        <HStack justify="between" align="center" gap={2} className="mb-1">
                          <Text size="sm" color="secondary">{ticker} · {ko ? `샘플 ${series.days}일` : `${series.days}d sample`}</Text>
                          <span className={`sl-tabular text-xs font-bold ${series.positive ? "text-profit" : "text-loss"}`}>{series.changePct}</span>
                        </HStack>
                        <MiniSparkline values={series.closes} positive={series.positive} label={`${schedule.name} ${series.changePct}`} height={42} />
                      </div>
                    )}
                    <Text size="sm">{translated ? translated.summary : workspace.unavailable}</Text>
                    <Text size="sm" color="secondary">{policy} · {schedule.market_hours_only ? (ko ? "정규장만" : "Market hours") : (ko ? "장외 포함" : "All hours")}
                      {schedule.last_status && ` · ${autopilot.runStates[schedule.last_status] ?? schedule.last_status}`}</Text>
                    {schedule.last_error && (
                      <Alert tone="warning" className="text-xs">
                        {explainScheduleError(schedule.last_error, ko)}
                      </Alert>
                    )}
                  </VStack>
                  <VStack gap={2}>
                    {(onInspectReceipts || onOpenParallel) && (
                      <HStack gap={2} wrap="wrap">
                        {onInspectReceipts && (
                          <Button
                            size="sm"
                            variant="ghost"
                            icon={<ReceiptText size={14} />}
                            label={ko ? "판단 영수증" : "Receipts"}
                            onClick={() => onInspectReceipts(schedule)}
                          />
                        )}
                        {onOpenParallel && (
                          <Button
                            size="sm"
                            variant="ghost"
                            icon={<GitCompareArrows size={14} />}
                            label={ko ? "평행우주 비교" : "What-if"}
                            onClick={() => onOpenParallel(schedule)}
                          />
                        )}
                      </HStack>
                    )}
                    <AutopilotActions home schedule={schedule} client={client} safety={safety} refresh={refresh} />
                  </VStack>
                </div>
              );
            })}
          </Grid>
          <details className="rounded-xl border border-border bg-surface px-5 py-3.5">
            <summary className="flex items-center justify-between gap-2 text-sm font-semibold">
              <span>{ko ? "다른 추천 전략 둘러보기 (삼성전자 · 애플 · 마이크로소프트)" : "Explore other starter strategies"}</span>
              <Text size="sm" color="secondary">{ko ? "펼치기" : "Expand"}</Text>
            </summary>
            <div className="mt-4">
              <Grid columns={{ minWidth: 260, max: 3 }} gap={4}>
                {STOCKS.map((stock) => {
                  const meta = GALLERY_META[stock.ticker];
                  const Icon = meta.icon;
                  const copy = meta[locale];
                  const series = sampleSeriesForTicker(stock.ticker);
                  return (
                    <div key={stock.ticker} className="sl-strategy-card flex h-full flex-col justify-between gap-3 p-4">
                      <VStack gap={2}>
                        <HStack align="center" justify="between" gap={2}>
                          <HStack align="center" gap={2}>
                            <span className={`sl-icon-pill ${meta.pillTone}`}><Icon size={17} aria-hidden /></span>
                            <Heading level={3}>{stock[locale]}</Heading>
                          </HStack>
                          <Badge variant={meta.badge} label={copy.tag} />
                        </HStack>
                        {series && (
                          <div className="sl-sparkline-box p-2.5">
                            <MiniSparkline values={series.closes} positive={series.positive} label={`${stock[locale]} ${series.changePct}`} height={40} />
                          </div>
                        )}
                        <Text size="sm" color="secondary">{copy.desc}</Text>
                      </VStack>
                      <Button href={`/studio?stock=${stock.ticker}`} width="100%" variant="secondary"
                        label={ko ? `${stock[locale]} 따라하기` : `Follow ${stock[locale]}`} endContent={<ArrowRight size={15} />} />
                    </div>
                  );
                })}
              </Grid>
            </div>
          </details>
        </VStack>
      )}
    </VStack>
  );
}
