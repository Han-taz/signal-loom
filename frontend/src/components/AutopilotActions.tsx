import { Button } from "@astryxdesign/core/Button";
import { HStack } from "@astryxdesign/core/HStack";
import { Text } from "@astryxdesign/core/Text";
import { VStack } from "@astryxdesign/core/VStack";
import { Pause, Play } from "lucide-react";
import { useState } from "react";

import { Alert } from "@/components/ui";
import type { useTradingStatus } from "@/components/Workspace";
import { useI18n } from "@/design-system/i18n";
import type { SignalLoomApiClient } from "@/lib/api";
import type { StrategyRunSummary, StrategySchedule } from "@/lib/workflow-schemas";

export type PaperSafety = Pick<ReturnType<typeof useTradingStatus>, "paperReady" | "verifyPaper">;

interface ActionProps {
  schedule: StrategySchedule;
  client: SignalLoomApiClient;
  safety: PaperSafety;
  refresh: () => Promise<void>;
  home?: boolean;
}

export function AutopilotActions({ schedule, client, safety, refresh, home }: ActionProps) {
  const { locale, messages: { autopilot } } = useI18n();
  const ko = locale === "ko";
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [summary, setSummary] = useState<StrategyRunSummary | null>(null);
  const { schedule_id: id, enabled } = schedule;
  const run = home ? (ko ? "지금 시험 실행" : "Test now") : (ko ? "지금 1회 시험 실행" : "Test once now");
  async function act(action: "run" | "toggle") {
    const pause = action === "toggle" && enabled;
    if (busy || (!pause && !safety.paperReady)) return;
    setBusy(true);
    setSummary(null);
    setError(null);
    try {
      if (!pause && !(await safety.verifyPaper())) throw new Error(autopilot.paperOnly);
      if (action === "run") setSummary(await client.runScheduleNow(id, false));
      else await client.toggleSchedule(id, !enabled);
      await refresh();
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : autopilot.paperOnly);
    } finally {
      setBusy(false);
    }
  }
  return (
    <VStack gap={2}>
      {schedule.execution_policy === "AUTO" && safety.paperReady && <Text size="sm" color="secondary">
        {ko ? "시험 실행도 조건이 맞으면 모의 주문을 보내요." : "A test can submit paper orders when rules match."}
      </Text>}
      {!safety.paperReady && <Text size="sm" color="secondary">{autopilot.paperOnly}</Text>}
      <HStack gap={2} align="center" wrap="wrap">
        {home && <fieldset disabled={busy || (!enabled && !safety.paperReady)}>
          <Button icon={enabled ? <Pause size={15} /> : <Play size={15} />}
            label={enabled ? (ko ? "일시중지" : "Pause") : (ko ? "켜기" : "Enable")}
            isDisabled={busy || (!enabled && !safety.paperReady)} onClick={() => void act("toggle")} />
        </fieldset>}
        <fieldset disabled={busy || !safety.paperReady}>
          <Button label={run} isDisabled={busy || !safety.paperReady} onClick={() => void act("run")} />
        </fieldset>
        {busy && <Text role="status">{ko ? "확인 중…" : "Checking…"}</Text>}
      </HStack>
      {error && <Alert tone="error" role="alert">{error}</Alert>}
      {summary && <Text role="status">{autopilot.runStates[summary.status] ?? summary.status} · {ko
        ? `신호 ${summary.intents_emitted}건, 주문 ${summary.orders_submitted}건, 거절 ${summary.orders_rejected}건`
        : `${summary.intents_emitted} signals, ${summary.orders_submitted} submitted, ${summary.orders_rejected} rejected`}</Text>}
    </VStack>
  );
}
