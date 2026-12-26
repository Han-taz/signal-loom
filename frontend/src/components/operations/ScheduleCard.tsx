"use client";

import { Pause, Play, Trash2 } from "lucide-react";
import { useEffect, useState } from "react";

import { useTrading } from "@/components/frame/trading";
import { useStartGate } from "@/components/ownership/use-start-gate";
import { ScheduleForm, type ScheduleChoice } from "@/components/operations/ScheduleForm";
import { stopTroubles } from "@/components/today/attention";
import { Alert, Button, ConfirmDialog, StateBadge } from "@/components/ui";
import { useCopy, useI18n } from "@/design-system/i18n";
import { ApiRequestError } from "@/lib/api";
import { describeFailure } from "@/lib/plain-error";
import { symbolsOf } from "@/lib/rule-outline";
import { describeNode, partsText } from "@/lib/rule-text";
import { permissionInForce, runsOnceADay, stopCause } from "@/lib/schedule-state";
import type { SessionState } from "@/lib/market-state";
import type { Currency } from "@/lib/schemas";
import { parseSymbolKey, symbolKey } from "@/lib/symbols";
import { inRegularHours, type MarketRegion } from "@/lib/trading/market-session";
import { BUILTIN_BLOCKS, localized } from "@/lib/workflow-blocks";
import { docFromGraph } from "@/lib/workflow-editor";
import type { StrategyRunSummary, StrategySchedule, WorkflowGraph } from "@/lib/workflow-schemas";

interface ScheduleCardProps {
  schedule: StrategySchedule;
  /** The saved rule, or null while it cannot be read. */
  graph: WorkflowGraph | null;
  currency: Currency;
  regions: readonly MarketRegion[];
  /** Null when the server's calendar could not be read. */
  session: SessionState | null;
  onChanged: () => Promise<void>;
  onShowRule: (nodeId?: string) => void;
}

const clock = (iso: string, locale: string) => new Date(iso).toLocaleString(locale, { month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", hourCycle: "h23" });

/** Regular hours in the viewer's own words. */
function hoursText(regions: readonly MarketRegion[], t: ReturnType<typeof useCopy>): string {
  return regions.map((region) => region === "kr" ? t("국내 평일 09:00~15:30", "Korea, weekdays 09:00-15:30 KST") : t("미국 평일 09:30~16:00(뉴욕), 한국 시간 밤 11:30~6:00, 서머타임에는 10:30~5:00", "US, weekdays 09:30-16:00 New York")).join(", ");
}

/** One schedule: what it does now, with what permission, why it stopped, and every action on it. */
export function ScheduleCard({ schedule, graph, currency, regions, session, onChanged, onShowRule }: ScheduleCardProps) {
  const { client, safety } = useTrading();
  const { locale, messages: { autopilot } } = useI18n();
  const t = useCopy();
  const [busy, setBusy] = useState<"run" | "toggle" | "edit" | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [summary, setSummary] = useState<StrategyRunSummary | null>(null);
  const [editing, setEditing] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [startGate, startDialog] = useStartGate();
  const [now, setNow] = useState(() => new Date());
  useEffect(() => {
    const timer = window.setInterval(() => setNow(new Date()), 30_000);
    return () => window.clearInterval(timer);
  }, []);

  const { schedule_id: id, enabled, last_run_at_utc: last, interval_seconds: interval } = schedule;
  const inForce = schedule.effective_execution_policy ?? (graph ? permissionInForce(graph.execution_policy, schedule.execution_policy) : schedule.execution_policy);
  const inHours = session?.open ?? regions.some((region) => inRegularHours(region, now));
  const daily = graph !== null && runsOnceADay(graph);
  const blockName = (nodeId: string) => {
    if (!graph) return null;
    const doc = docFromGraph(graph);
    const [traded] = symbolsOf(doc.nodes);
    const node = doc.nodes.find((item) => item.id === nodeId);
    const block = node && BUILTIN_BLOCKS.get(node.data.nodeType);
    return node && block ? `${localized(block.label, locale === "ko")}: ${partsText(describeNode({ ko: locale === "ko", doc, names: new Map(), traded: traded ? symbolKey(traded) : null }, node))}` : null;
  };
  const problem = stopCause(schedule, currency, t, locale, blockName);
  const trouble = stopTroubles(schedule).length > 0;
  const every = interval < 60 ? t(`${interval}초마다`, `every ${interval}s`) : interval < 3600 ? t(`${Math.round(interval / 60)}분마다`, `every ${Math.round(interval / 60)} min`) : interval < 86400 ? t(`${Math.round(interval / 3600)}시간마다`, `every ${Math.round(interval / 3600)} h`) : t("하루에 한 번", "once a day");
  const nextRun = !enabled ? null : schedule.market_hours_only && !inHours ? session ? clock(session.opensAt, locale) : t("다음 정규장이 열리면", "When regular hours begin")
    : last === null ? t("곧", "Shortly") : clock(new Date(Math.max(now.getTime(), Date.parse(last) + interval * 1000)).toISOString(), locale);

  /** PAPER is asked again right before anything that can lead to an order, also after a confirmation. */
  async function act(kind: "run" | "toggle" | "edit", raisesRisk: boolean, work: (confirmed: boolean) => Promise<void>) {
    if (busy) return;
    setBusy(kind);
    setError(null);
    setSummary(null);
    try {
      await startGate(async (confirmed) => {
        if (raisesRisk && !(await safety.verifyPaper())) throw new Error(autopilot.paperOnly);
        await work(confirmed);
        await onChanged();
      });
    } catch (failure) {
      setError(describeFailure(failure));
    } finally {
      setBusy(null);
    }
  }
  const apply = ({ interval_seconds, market_hours_only, execution_policy }: ScheduleChoice) => act("edit", enabled, async (confirmed) => {
    await client.saveSchedule({ schedule_id: id, workflow_id: schedule.workflow_id, name: schedule.name, enabled, interval_seconds, market_hours_only, execution_policy, ...(confirmed && { confirm_outside_trading: true as const }) });
    setEditing(false);
  });

  const outside = (schedule.outside_trading ?? []).flatMap(({ symbol: key, orders, last_order_at_utc: last }) => {
    const symbol = parseSymbolKey(key);
    return symbol ? [{ symbol, orders, last }] : [];
  });
  const facts: [string, React.ReactNode][] = [
    [t("확인 주기", "Checks"), daily ? t("거래일마다 한 번 (순위 전략)", "Once per trading date (ranking)") : every],
    [t("시간", "Hours"), schedule.market_hours_only ? hoursText(regions, t) || t("정규장만", "Market hours only") : t("장외 시간에도 확인", "Outside market hours too")],
    [t("주문 권한", "Permission"), <span key="permission">{autopilot.policies[inForce]}{graph && graph.execution_policy !== schedule.execution_policy && (
      <span className="block text-xs text-muted-foreground">{t(`규칙은 ‘${autopilot.policies[graph.execution_policy]}’, 일정은 ‘${autopilot.policies[schedule.execution_policy]}’입니다. 더 조심스러운 쪽을 씁니다.`, `The rule says “${autopilot.policies[graph.execution_policy]}” and the schedule “${autopilot.policies[schedule.execution_policy]}”. The stricter one applies.`)}</span>)}</span>],
    [t("마지막 확인", "Last check"), last ? `${clock(last, locale)} · ${autopilot.runStates[schedule.last_status ?? ""] ?? "—"}` : t("아직 없음", "None yet")],
    [t("다음 확인", "Next check"), nextRun ?? t("멈춰 있어 없음", "None while paused")],
  ];
  return (
    <article aria-label={schedule.name} data-testid={`schedule-${id}`} className="space-y-3 rounded-lg border border-border bg-surface p-3">
      <div className="flex flex-wrap items-center gap-2">
        {enabled ? <StateBadge tone={problem || trouble ? "problem" : "ok"}>{problem || trouble ? t("확인 필요", "Needs attention") : t("모의 운용 중", "Running on paper")}</StateBadge> : <StateBadge tone="off">{t("멈춤", "Paused")}</StateBadge>}
        <h3 className="min-w-0 truncate text-sm font-semibold" title={id}>{schedule.name}</h3>
        <div className="ml-auto flex flex-wrap items-center gap-1.5">
          <Button size="sm" variant="outline" disabled={busy !== null || !safety.paperReady} title={safety.paperReady ? undefined : autopilot.paperOnly}
            onClick={() => void act("run", true, async (confirmed) => setSummary(await client.runScheduleNow(id, false, confirmed)))}>{busy === "run" ? t("실행하는 중", "Running") : t("지금 한 번 실행", "Run once now")}</Button>
          <Button size="sm" variant="outline" disabled={busy !== null || (!enabled && !safety.paperReady)}
            onClick={() => void act("toggle", !enabled, async (confirmed) => { await client.toggleSchedule(id, !enabled, confirmed); })}>
            {enabled ? <Pause size={13} aria-hidden /> : <Play size={13} aria-hidden />}{enabled ? t("멈추기", "Pause") : t("다시 시작", "Start again")}</Button>
          <Button size="sm" variant="ghost" aria-expanded={editing} onClick={() => setEditing((current) => !current)}>{t("일정 바꾸기", "Change schedule")}</Button>
          <Button size="sm" variant="ghost" className="w-7 px-0" aria-label={t("일정 삭제", "Delete schedule")} onClick={() => setDeleting(true)}><Trash2 size={14} aria-hidden /></Button>
        </div>
      </div>
      {!safety.paperReady && <p className="text-xs text-warning-text">{autopilot.paperOnly} {t("멈추기와 삭제는 할 수 있습니다.", "You can still pause or delete it.")}</p>}
      {editing && <ScheduleForm initial={schedule} busy={busy === "edit"} submitLabel={t("일정 저장", "Save schedule")} onSubmit={(choice) => void apply(choice)} />}
      <dl className="grid gap-x-6 gap-y-2 text-sm [grid-template-columns:repeat(auto-fit,minmax(140px,1fr))]">
        {facts.map(([label, value]) => <div key={label}><dt className="text-xs text-muted-foreground">{label}</dt><dd>{value}</dd></div>)}
      </dl>
      {enabled && schedule.market_hours_only && !inHours && <p className="text-xs text-muted-foreground">{session?.holiday
        ? t(`휴장일(${session.holiday})이라 주문하지 않습니다. 고장이 아닙니다.`, `The market is closed for ${session.holiday}, so it does not order. Nothing is wrong.`)
        : t("지금은 정규장 시간이 아니라 주문하지 않습니다. 고장이 아닙니다.", "It is outside regular hours, so it does not order. Nothing is wrong.")}{!session && ` ${t("휴장일은 확인하지 못했습니다.", "Holidays could not be checked.")}`}</p>}
      {problem && (
        <div className="space-y-1 rounded-md border border-warning-border bg-warning-surface px-3 py-2 text-sm text-warning-text" data-testid="stop-cause">
          <p className="font-medium">{problem.cause}{last && problem.action !== "resume" && <span className="font-normal"> ({clock(last, locale)})</span>}</p>
          <p>{problem.holdings}</p>
          <p>{t("다음:", "Next:")} {problem.next}{problem.action === "rule" && <button type="button" className="ml-1.5 underline underline-offset-2" onClick={() => onShowRule(schedule.last_error?.split(":")[1])}>{t("규칙 열기", "Open the rule")}</button>}</p>
        </div>
      )}
      {inForce === "AUTO" && <p className="text-xs text-muted-foreground">{t("‘지금 한 번 실행’도 조건이 맞으면 모의 주문을 냅니다. 장이 닫혀 있으면 건너뜁니다.", "“Run once now” also places paper orders when the rule matches. It is skipped while the market is closed.")}</p>}
      {outside.length > 0 && <p className="text-xs text-muted-foreground" data-testid="outside-trading">{t("앱 밖에서도 거래되는 종목입니다.", "Also traded outside the app.")} {outside.map(({ symbol, orders, last }) => (
        <span key={symbol.ticker} className="mr-1.5">{symbol.ticker}: {t(`지난 30일 ${orders}건, 마지막 ${clock(last, locale)}.`, `${orders} orders in 30 days, last ${clock(last, locale)}.`)}</span>
      ))}{t("앱 밖에서 팔 때마다 이 전략이 팔 수 있는 수가 줄 수 있습니다. 확실한 해결책은 이 앱에 따로 계좌를 쓰는 것입니다.", "Each outside sale can lower what this strategy may sell. The sure solution is a separate account for this app.")}</p>}
      {startDialog}
      {error && <Alert role="alert" tone="error">{t("하지 못했습니다", "That did not work")}: {error}</Alert>}
      {summary && <p role="status" className="text-sm" data-testid="run-summary">{autopilot.runStates[summary.status] ?? t("알 수 없는 상태", "Unknown state")}: {summary.status === "skipped_market_closed"
        ? t("정규장이 아니어서 규칙을 계산하지 않았습니다. 장이 열린 뒤 다시 눌러 보세요.", "The market is closed, so the rule was not evaluated. Try again in market hours.")
        : t(`신호 ${summary.intents_emitted}건, 주문 ${summary.orders_submitted}건, 거절 ${summary.orders_rejected}건`, `${summary.intents_emitted} signals, ${summary.orders_submitted} orders, ${summary.orders_rejected} refused`)}</p>}
      <ConfirmDialog open={deleting} onOpenChange={setDeleting} title={t("이 일정을 삭제할까요?", "Delete this schedule?")} confirmLabel={t("일정 삭제", "Delete schedule")}
        description={t("자동 확인만 없어집니다. 전략의 규칙과 검증 결과, 이미 낸 주문, 보유한 종목은 그대로입니다. 보유 종목의 손절은 더 이상 자동으로 확인하지 않습니다.", "Only the automatic checks end. The strategy, its test, past orders and holdings stay. Stops on holdings are no longer checked for you.")}
        onConfirm={async () => {
          try {
            await client.deleteSchedule(id);
          } catch (failure) {
            // Already gone is what was asked for.
            if (!(failure instanceof ApiRequestError && failure.status === 404)) throw failure;
          }
          await onChanged();
        }} />
    </article>
  );
}
