"use client";

import Link from "next/link";
import { useCallback, useState } from "react";

import { DecisionsTab } from "@/components/dock/DecisionsTab";
import { useTrading } from "@/components/frame/trading";
import { useStartGate } from "@/components/ownership/use-start-gate";
import { GuardedShares } from "@/components/operations/GuardedShares";
import { RuleOnlyPanel } from "@/components/operations/RuleOnlyPanel";
import { ScheduleCard } from "@/components/operations/ScheduleCard";
import { OneShareNotice } from "@/components/strategy/OneShareNotice";
import { ScheduleForm, type ScheduleChoice } from "@/components/operations/ScheduleForm";
import { StopLevels } from "@/components/operations/StopLevels";
import { TrackingPanel } from "@/components/operations/TrackingPanel";
import { DecisionReceiptDrawer } from "@/components/receipts/DecisionReceiptDrawer";
import type { StrategyTabProps } from "@/components/strategy/strategy-tabs";
import { OverallBadge } from "@/components/validation/VerdictPanel";
import { Alert, ResourceView, SectionHeader, Select, StateBadge } from "@/components/ui";
import { useCopy, useI18n } from "@/design-system/i18n";
import { readMarketCalendar, sessionState } from "@/lib/market-state";
import { describeFailure } from "@/lib/plain-error";
import { getVerdict } from "@/lib/quant";
import { listReceipts } from "@/lib/receipt-api";
import type { OutcomeGroup } from "@/lib/receipt-schemas";
import { symbolsOf } from "@/lib/rule-outline";
import { orderCurrency } from "@/lib/risk-reason";
import { hasStop, paperScheduleId, parseUnknownHighs, permissionInForce, stopLevels } from "@/lib/schedule-state";
import { isKoreanSymbol } from "@/lib/symbols";
import type { MarketRegion } from "@/lib/trading/market-session";
import { resourceData, usePolledResource } from "@/lib/trading/resource";
import { docFromGraph } from "@/lib/workflow-editor";
import type { ScheduleCreateRequest } from "@/lib/workflow-schemas";

const POLL_MS = 15_000;

/** 운용: start it on paper, watch it, and stop it. */
export function OperationsTab(props: StrategyTabProps) {
  const { workflowId, graph, dirty, revision, showRule, refresh: refreshHeader } = props;
  const { client, account } = useTrading();
  const { locale } = useI18n();
  const t = useCopy();
  // Every strategy, because others may own shares of the same stock.
  const load = useCallback((signal: AbortSignal) => client.listSchedules(signal), [client]);
  const { resource, refresh } = usePolledResource(load, POLL_MS);
  const readCalendar = useCallback((signal: AbortSignal) => readMarketCalendar(client, signal), [client]);
  const calendar = usePolledResource(readCalendar, 60_000).resource;
  // The newest decision says whether the high since the purchase could be proved.
  const readLatest = useCallback((signal: AbortSignal) => revision > 0 ? listReceipts({ workflowId, limit: 1, includeEvidence: false, fetchImpl: client.fetchImpl, signal }) : Promise.resolve([]), [client, revision, workflowId]);
  const latest = resourceData(usePolledResource(readLatest, POLL_MS).resource)?.[0]?.receipt;
  const [receipt, setReceipt] = useState<string | null>(null);
  const [group, setGroup] = useState<OutcomeGroup>("all");

  const changed = useCallback(async () => {
    await Promise.all([refresh(), refreshHeader()]);
  }, [refresh, refreshHeader]);
  const symbols = graph ? symbolsOf(docFromGraph(graph).nodes) : [];
  const regions: MarketRegion[] = [...new Set(symbols.map((symbol) => isKoreanSymbol(symbol) ? "kr" as const : "us" as const))];
  const currency = symbols[0] ? orderCurrency(symbols[0]) : "KRW";
  const groups: Record<OutcomeGroup, string> = { all: t("전체", "All"), trade: t("매매", "Trades"), non_trade: t("안 산 이유", "Why not"), intervention: t("내 개입", "My changes") };
  return (
    <div className="sl-screen">
      <ResourceView resource={resource} label={t("일정", "the schedule")} onRetry={() => void refresh()}>
        {(everyone) => {
          const schedules = everyone.filter((schedule) => schedule.workflow_id === workflowId);
          const watched = schedules.find(({ enabled }) => enabled) ?? schedules[0];
          return (
            <div className="space-y-5">
              {dirty && schedules.some(({ enabled }) => enabled) && <Alert role="status" tone="warning">{t("저장하지 않은 변경은 아직 운용에 쓰이지 않습니다. 저장하면 다음 확인부터 새 규칙으로 돕니다.", "Unsaved changes are not running yet. Once saved, the next check uses the new rule.")}</Alert>}
              {schedules.length === 0 ? <StartPaper {...props} onStarted={changed} />
                : <section className="space-y-2"><SectionHeader title={t("일정", "Schedule")} count={schedules.length > 1 ? schedules.length : undefined} />
                  {schedules.map((schedule) => <ScheduleCard key={schedule.schedule_id} schedule={schedule} graph={dirty ? null : graph} currency={currency} regions={regions} session={calendar.kind === "ready" ? sessionState(calendar.data, regions) : null} onChanged={changed} onShowRule={showRule} />)}</section>}
              {watched && graph && <GuardedShares key={`shares-${watched.schedule_id}`} schedule={watched} schedules={everyone} traded={symbols} policy={watched.effective_execution_policy ?? permissionInForce(graph.execution_policy, watched.execution_policy)}
                hasStop={hasStop(graph)} account={resourceData(account)} accountLoading={account.kind === "loading"} onChanged={changed} />}
              {graph && <StopLevels rows={stopLevels(graph, resourceData(account), parseUnknownHighs(latest?.reason_params.trailing_stop_unknown), watched)} />}
              {watched && revision > 0 && <>
                <TrackingPanel key={`track-${watched.schedule_id}`} workflowId={workflowId} scheduleId={watched.schedule_id} />
                <RuleOnlyPanel key={`rule-${watched.schedule_id}`} scheduleId={watched.schedule_id} onOpenReceipt={setReceipt} />
              </>}
            </div>
          );
        }}
      </ResourceView>
      {revision > 0 && (
        <section className="space-y-2">
          <SectionHeader title={t("판단 기록", "Decisions")} hint={t("산 이유와 사지 않은 이유. 줄을 누르면 근거를 봅니다.", "Why it bought and why it did not. Press a row for the evidence.")}
            actions={<Select aria-label={t("보기", "Show")} className="w-auto" value={group} onChange={({ target }) => {
              const next = (["all", "trade", "non_trade", "intervention"] as const).find((id) => id === target.value);
              if (next) setGroup(next);
            }}>{(["all", "trade", "non_trade", "intervention"] as const).map((id) => <option key={id} value={id}>{groups[id]}</option>)}</Select>} />
          <div className="max-h-96 overflow-auto rounded-lg border border-border bg-surface"><DecisionsTab key={group} group={group} workflowId={workflowId} onOpen={({ receipt: row }) => setReceipt(row.receipt_id)} /></div>
        </section>
      )}
      <DecisionReceiptDrawer isOpen={receipt !== null} onOpenChange={(open) => { if (!open) setReceipt(null); }} workflowId={workflowId} selectedReceiptId={receipt} title={graph?.name} locale={locale} />
    </div>
  );
}

function StartPaper({ workflowId, graph, dirty, errorCount, revision, save, onStarted, showRule }: StrategyTabProps & { onStarted: () => Promise<void> }) {
  const { client, safety } = useTrading();
  const { messages: { autopilot } } = useI18n();
  const t = useCopy();
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState<{ saved: boolean; message: string } | null>(null);
  const [startGate, startDialog] = useStartGate();
  const readVerdict = useCallback((signal: AbortSignal) => revision > 0 ? getVerdict(client, workflowId, signal) : Promise.resolve(null), [client, revision, workflowId]);
  const verdict = resourceData(usePolledResource(readVerdict, 0).resource);

  const blocked = !graph || errorCount > 0 ? t("규칙에 고칠 점이 있습니다.", "The rule has something to fix first.")
    : !safety.paperReady ? autopilot.paperOnly : null;

  async function start(choice: ScheduleChoice) {
    if (!graph || blocked || busy) return;
    setBusy(true);
    setFailure(null);
    let saved = !dirty;
    try {
      if (dirty) saved = await save();
      if (!saved) return;
      await startGate((confirmed) => store(choice, confirmed));
    } catch (error) {
      setFailure({ saved, message: describeFailure(error) });
      // The answer may have been lost after the server stored it, so look before trying again.
      if (saved) await onStarted().catch(() => undefined);
    } finally {
      setBusy(false);
    }
  }

  async function store(choice: ScheduleChoice, confirmed: boolean) {
    if (!graph) return;
    // Asked again here: a halt or a mode change may have come while the rule was being saved.
    if (!(await safety.verifyPaper())) throw new Error(autopilot.paperOnly);
    const wanted: ScheduleCreateRequest = { schedule_id: paperScheduleId(workflowId), workflow_id: workflowId, name: graph.name, enabled: true, ...choice, ...(confirmed && { confirm_outside_trading: true }) };
    const stored = await client.saveSchedule(wanted);
    const same = stored.enabled && stored.schedule_id === wanted.schedule_id && stored.workflow_id === workflowId && stored.interval_seconds === choice.interval_seconds
      && stored.market_hours_only === choice.market_hours_only && stored.execution_policy === choice.execution_policy;
    if (!same) throw new Error(t("서버가 요청과 다른 일정을 돌려주었습니다.", "The server stored a different schedule."));
    await onStarted();
  }
  const tested = verdict?.status === "current" && !dirty ? verdict.overall : null;
  return (
    <section className="space-y-3">
      <SectionHeader title={t("모의투자로 시작", "Start on paper")} hint={t("진짜 돈은 쓰지 않습니다. 정한 주기마다 규칙을 확인합니다.", "No real money is used. The rule is checked at the interval you choose.")} />
      <div className="flex flex-wrap items-center gap-2 text-sm" data-testid="start-verdict">
        {tested ? <OverallBadge overall={tested} /> : <StateBadge tone="waiting">{verdict?.verdict ? t("다시 검증 필요", "Test again") : t("검증 전", "Not tested")}</StateBadge>}
        <span>{tested === "paper_ready" ? t("검증을 통과했습니다. 모의투자로 새 자료에서도 맞는지 확인하세요.", "It passed its test. See on paper whether it holds on new data.")
          : tested === "holding_plan" ? t("비중을 지키는 보유 계획입니다. 검증 탭에서 위험과 비용을 먼저 보세요.", "This is a holding plan. Look at its risk and cost in the Test tab first.")
            : tested ? t("검증에서 걸린 점이 있습니다. 시작할 수는 있지만 결과를 믿고 금액을 늘리지 마세요.", "Its test found problems. You can still start it, but do not raise the size on the result.")
              : t("지금 규칙은 검증하지 않았습니다. 시작할 수는 있지만 운보다 나은지 모르는 상태입니다.", "This rule has not been tested. You can start it without knowing whether it beats luck.")}</span>
      </div>
      {graph && <OneShareNotice nodes={graph.nodes} />}
      <fieldset disabled={busy || blocked !== null}>
        <ScheduleForm initial={{ interval_seconds: 300, market_hours_only: true, execution_policy: graph?.execution_policy ?? "APPROVAL_REQUIRED" }} busy={busy || blocked !== null}
          submitLabel={busy ? t("시작하는 중", "Starting") : t("저장하고 모의 시작", "Save and start on paper")} onSubmit={(choice) => void start(choice)} />
      </fieldset>
      {startDialog}
      {blocked && <p className="text-sm text-warning-text">{blocked}{blocked !== autopilot.paperOnly && <button type="button" className="ml-1.5 underline" onClick={() => showRule()}>{t("규칙 열기", "Open the rule")}</button>}</p>}
      {failure && <Alert role="alert" tone="error">{failure.saved ? t("규칙은 저장했지만 시작했는지 확인하지 못했습니다. 다시 눌러도 두 번 시작되지 않습니다.", "The rule is saved, but the start is unconfirmed. Pressing again cannot start it twice.") : t("시작하지 못했습니다.", "Could not start.")} ({failure.message})</Alert>}
      <p className="text-xs text-muted-foreground">{t("진짜 계좌를 흔들지 않고 여러 전략을 겨루려면", "To compare several strategies without touching the account, use")} <Link className="underline underline-offset-2" href="/strategies/race">{t("모의 경주", "the race")}</Link>{t("를 쓰세요.", ".")}</p>
    </section>
  );
}
