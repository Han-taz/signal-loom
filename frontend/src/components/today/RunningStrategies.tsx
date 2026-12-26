"use client";

import { Plus, TriangleAlert } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";

import { byText, TimeCell } from "@/components/dock/cells";
import { useTrading } from "@/components/frame/trading";
import type { HaltState } from "@/components/frame/use-trading-status";
import { useStartGate } from "@/components/ownership/use-start-gate";
import { stopTroubles } from "@/components/today/attention";
import { graphSymbols, nextRun, ordersToday, type Decision, type NextRun } from "@/components/today/strategy-rows";
import { Alert, Button, DataTable, EmptyState, ResourceView, SectionHeader, StateBadge, type DataColumn } from "@/components/ui";
import { useCopy, useI18n } from "@/design-system/i18n";
import type { ExpectedRange } from "@/lib/expected-range";
import { signedPercent } from "@/lib/format";
import type { MarketCalendar } from "@/lib/market-calendar";
import { isPartly } from "@/lib/ownership";
import { describeFailure } from "@/lib/plain-error";
import { formatReceiptHeadline } from "@/lib/plain-receipt";
import { explainScheduleError } from "@/lib/plain-schedule";
import { sameSymbol, symbolCode } from "@/lib/symbols";
import { resourceData, type Resource } from "@/lib/trading/resource";
import { useNow } from "@/lib/use-now";
import type { StrategySchedule, WorkflowGraph } from "@/lib/workflow-schemas";

interface RunningStrategiesProps {
  schedules: Resource<StrategySchedule[]>;
  workflows: WorkflowGraph[] | null;
  /** Newest first. */
  decisions: Resource<Decision[]>;
  /** Expected yearly result per strategy, from its test. */
  expected: Resource<ReadonlyMap<string, ExpectedRange>>;
  calendar: Resource<MarketCalendar>;
  onChanged: () => Promise<void>;
}

/** Beside an open side pane the eight columns fit only when their values may take two lines. */
const TWO_LINES = "@max-6xl:inline-block @max-6xl:break-keep @max-6xl:whitespace-normal min-[760px]:@max-6xl:py-1";

/** Every strategy with a schedule. A row opens its 운용 tab, where it can be run once or deleted. */
export function RunningStrategies({ schedules, workflows, decisions, expected, calendar, onChanged }: RunningStrategiesProps) {
  const { client, account, orders, safety } = useTrading();
  const { locale, messages: { autopilot } } = useI18n();
  const router = useRouter();
  const t = useCopy();
  const now = useNow(30_000);
  const [busy, setBusy] = useState<string | null>(null);
  const [failure, setFailure] = useState<string | null>(null);
  const [startGate, startDialog] = useStartGate();
  const positions = resourceData(account)?.positions ?? null;
  const orderRows = resourceData(orders);
  const symbolsOf = ({ workflow_id }: StrategySchedule) => {
    const graph = workflows?.find(({ id }) => id === workflow_id);
    return graph ? graphSymbols(graph) : null;
  };

  async function toggle(schedule: StrategySchedule) {
    setBusy(schedule.schedule_id);
    setFailure(null);
    try {
      await startGate(async (confirmed) => {
        // Pausing only lowers risk, so it needs no check. Starting asks the server right before.
        if (!schedule.enabled && !(await safety.verifyPaper())) throw new Error(autopilot.paperOnly);
        await client.toggleSchedule(schedule.schedule_id, !schedule.enabled, confirmed);
        await onChanged();
      });
    } catch (error) {
      setFailure(`${schedule.name}: ${describeFailure(error)}`);
    } finally {
      setBusy(null);
    }
  }

  const columns: DataColumn<StrategySchedule>[] = [
    { id: "name", title: true, header: t("전략", "Strategy"), compare: byText(({ name }) => name), cell: (row) => (
      <span className={`max-w-40 font-medium max-[759px]:max-w-none @6xl:block @6xl:truncate @7xl:max-w-72 min-[760px]:@max-6xl:w-28 ${TWO_LINES}`} title={row.name}>{row.name}</span>
    ) },
    { id: "state", header: t("상태와 권한", "State and permission"), compare: byText((row) => `${row.enabled}${row.last_status}`), cell: (row) => (
      <span className="inline-flex items-center gap-x-1.5 @max-6xl:flex-col @max-6xl:items-start min-[760px]:@max-6xl:py-1"><ScheduleState schedule={row} halt={safety.halt.kind} />
        {row.effective_execution_policy === null ? <span className="text-xs text-warning-text">{t("전략 없음", "strategy missing")}</span>
          : <span className="text-xs text-muted-foreground">{autopilot.policies[row.effective_execution_policy ?? row.execution_policy]}</span>}</span>
    ) },
    { id: "next", header: t("다음 실행", "Next run"), cell: (row) => <NextRunCell next={nextRun(row, symbolsOf(row) ?? [], resourceData(calendar), now)} now={now} loading={calendar.kind === "loading"} /> },
    { id: "decision", header: t("마지막 판단", "Last decision"), grow: true, cell: (row) => {
      const latest = resourceData(decisions)?.find(({ scheduleId }) => scheduleId === row.schedule_id);
      const text = latest?.mismatch === "unconfirmed" ? t("주문을 보냈지만 증권사 답을 받지 못했습니다", "The order was sent, but the broker did not answer")
        : row.last_error ? explainScheduleError(row.last_error, locale, row.last_error.includes("KRX:") ? "KRW" : "USD")
        : latest ? formatReceiptHeadline(latest.view.receipt, latest.view.evidence, locale)
          : row.last_status ? autopilot.runStates[row.last_status] ?? t("알 수 없는 상태", "Unknown state")
            : decisions.kind === "loading" ? "…" : decisions.kind === "error" ? t("판단 기록을 읽지 못했습니다", "Decisions could not be read") : t("아직 실행하지 않았습니다", "Has not run yet");
      return <span className={`@max-6xl:line-clamp-2 ${TWO_LINES}`} title={row.last_run_at_utc ? `${new Date(row.last_run_at_utc).toLocaleString(locale)} · ${text}` : text}>{text}</span>;
    } },
    { id: "position", header: t("보유", "Held"), cell: (row) => {
      const symbols = symbolsOf(row);
      const [mine, ...more] = row.holdings ?? [];
      if (mine) {
        const partly = [mine, ...more].some(isPartly);
        const count = more.length > 0 ? t(`${more.length + 1}종목`, `${more.length + 1} symbols`) : t(`${mine.bought}주`, `${mine.bought} sh`);
        return partly ? <span className={`text-warning-text min-[760px]:@max-6xl:w-20 ${TWO_LINES}`} title={t("산 주식을 모두 지키지 못합니다. 운용 탭에서 볼 수 있습니다.", "It cannot protect every share it bought. See the Run tab.")}><TriangleAlert size={12} aria-hidden className="mr-1 inline align-[-1px]" />{more.length > 0 ? t(`${count} 일부만 지킴`, `${count}, partly guarded`) : t(`${count} 중 ${mine.guarded}주 지킴`, `guards ${mine.guarded} of ${mine.bought}`)}</span>
          : <span title={t("이 전략이 산 주식", "Shares this strategy bought")}>{count}</span>;
      }
      // It bought nothing, and what else the account holds is not its own.
      if (row.holdings && !row.whole_positions?.length) return <span className="text-muted-foreground">{t("없음", "none")}</span>;
      if (!symbols || !positions) return <Unknown loading={account.kind === "loading"} />;
      const held = symbols.flatMap((symbol) => positions.filter((position) => sameSymbol(position.symbol, symbol)));
      const names = symbols.map((symbol) => symbolCode(symbol, locale)).join(", ");
      const only = held[0];
      return !only ? <span className="text-muted-foreground" title={names}>{t("없음", "none")}</span>
        : <span title={names}>{held.length > 1 ? t(`${held.length}종목`, `${held.length} symbols`) : t(`${only.quantity}주`, `${only.quantity} sh`)}</span>;
    } },
    { id: "orders", header: t("오늘 주문", "Orders today"), cell: (row) => {
      if (!orderRows) return <Unknown loading={orders.kind === "loading"} />;
      const { filled, open, rejected } = ordersToday(orderRows, row.workflow_id, now);
      const parts = [filled && t(`체결 ${filled}`, `${filled} filled`), open && t(`대기 ${open}`, `${open} open`), rejected && t(`거절 ${rejected}`, `${rejected} refused`)].filter(Boolean);
      return parts.length > 0 ? <span className={`min-[760px]:@max-6xl:w-14 ${TWO_LINES}`}>{parts.join(" · ")}</span> : <span className="text-muted-foreground">{t("없음", "none")}</span>;
    } },
    { id: "expected", header: t("검증 예상 (1년)", "Tested (year)"), align: "end", cell: (row) => <Expected range={resourceData(expected)?.get(row.workflow_id)} /> },
    { id: "actions", header: t("동작", "Actions"), align: "end", actions: true, cell: (row) => (
      <Button size="sm" variant="outline" disabled={busy !== null || (!row.enabled && !safety.paperReady)} aria-label={`${row.name} ${row.enabled ? t("멈추기", "pause") : t("다시 시작", "start again")}`}
        title={!row.enabled && !safety.paperReady ? autopilot.paperOnly : undefined} onClick={() => void toggle(row)}>
        {busy === row.schedule_id ? t("처리 중", "Working") : row.enabled ? t("멈추기", "Pause") : t("다시 시작", "Start again")}
      </Button>
    ) },
  ];

  const rows = resourceData(schedules);
  const running = rows?.filter(({ enabled }) => enabled).length ?? 0;
  const paused = (rows?.length ?? 0) - running;
  return (
    <section aria-label={t("전략 운용", "Strategies")} className="rounded-lg border border-border bg-surface">
      <div className="border-b border-border px-3 py-0.5">
        <SectionHeader title={t("전략 운용", "Strategies")}
          hint={rows && rows.length > 0 ? `${t(`운용 중 ${running}`, `${running} running`)}${paused ? ` · ${t(`멈춤 ${paused}`, `${paused} paused`)}` : ""}. ${t("줄을 누르면 운용 화면이 열립니다", "A row opens its run view")}` : undefined}
          actions={<Button asChild size="sm" variant="ghost"><Link href="/strategies/new"><Plus size={14} aria-hidden />{t("새 전략", "New strategy")}</Link></Button>} />
      </div>
      {startDialog}
      {failure && <Alert role="alert" tone="warning" className="m-2 text-xs">{failure}</Alert>}
      <div className="overflow-x-auto">
        <ResourceView resource={schedules} label={t("전략 일정", "schedules")} onRetry={() => void onChanged()}>
          {(data) => (
            <DataTable label={t("전략 운용", "Strategies")} rows={data} columns={columns} rowKey={({ schedule_id }) => schedule_id}
              onRowOpen={({ workflow_id }) => router.push(`/strategies/${encodeURIComponent(workflow_id)}?tab=run`)}
              empty={<EmptyState title={t("운용에 올린 전략이 없습니다", "No strategy is scheduled")}
                detail={t("전략을 만들어 운용 탭에서 시작하면 여기에 나옵니다.", "Create a strategy and start it from its Run tab.")}
                action={<Button asChild size="sm" variant="outline"><Link href="/strategies/new">{t("새 전략", "New strategy")}</Link></Button>} />} />
          )}
        </ResourceView>
      </div>
    </section>
  );
}

function ScheduleState({ schedule, halt }: { schedule: StrategySchedule; halt: HaltState["kind"] }) {
  const t = useCopy();
  if (!schedule.enabled) return <StateBadge tone="off">{t("멈춤", "Paused")}</StateBadge>;
  const orders = (schedule.effective_execution_policy ?? schedule.execution_policy) === "AUTO";
  if (orders && halt === "halted") return <StateBadge tone="problem">{t("전체 정지로 막힘", "Halted")}</StateBadge>;
  if (orders && halt === "unknown") return <StateBadge tone="problem">{t("정지 여부 모름", "Halt unknown")}</StateBadge>;
  if (schedule.last_status === "halted_node_error" || schedule.last_status === "error") return <StateBadge tone="problem">{t("실행 실패", "Run failed")}</StateBadge>;
  if (stopTroubles(schedule).length > 0) return <StateBadge tone="problem">{t("매도 확인 필요", "Check sales")}</StateBadge>;
  if (schedule.last_error) return <StateBadge tone="problem">{t("주문 문제", "Order problem")}</StateBadge>;
  if (schedule.last_status === "awaiting_approval") return <StateBadge tone="waiting">{t("승인 요청함", "Asked you")}</StateBadge>;
  return <StateBadge tone="ok">{t("운용 중", "Running")}</StateBadge>;
}

/** Not read yet and could not be read are different answers. */
function Unknown({ loading, title }: { loading: boolean; title?: string }) {
  const t = useCopy();
  return <span className="text-muted-foreground" title={title}>{loading ? "…" : t("확인 안 됨", "unknown")}</span>;
}

/** `undefined` until the first answer for this strategy. */
function Expected({ range }: { range: ExpectedRange | undefined }) {
  const t = useCopy();
  if (!range || range.kind === "unread") return <Unknown loading={!range} />;
  if (range.kind === "untested") return <span className="text-muted-foreground">{t("검증 안 함", "not tested")}</span>;
  if (range.kind === "stale") return <span className="text-muted-foreground" title={t("검증한 뒤 규칙이나 앱의 검사 방법이 바뀌었습니다. 고장이 아닙니다.", "The rule or the app's checks changed after its test. Nothing is broken.")}>{t("다시 검증 필요", "test again")}</span>;
  if (range.kind === "range") return <span className={`min-[760px]:@max-6xl:w-16 ${TWO_LINES}`} title={t("과거 거래를 다시 섞었을 때 90%가 들어간 연 수익률 범위입니다", "Where 90% of reshuffled histories landed, per year")}>{signedPercent(range.low, 1)} ~ {signedPercent(range.high, 1)}</span>;
  return <span className="text-muted-foreground" title={t("거래가 모자라 범위를 계산할 수 없습니다", "Too few trades for a range")}>{t("표본 부족", "too few trades")}</span>;
}

function NextRunCell({ next, now, loading }: { next: NextRun; now: Date; loading: boolean }) {
  const t = useCopy();
  switch (next.kind) {
    case "paused": return <span className="text-muted-foreground">—</span>;
    case "unknown": return <Unknown loading={loading} title={t("장 시간을 확인하지 못했습니다", "Market hours could not be read")} />;
    case "next_session": return t("다음 정규장", "Next session");
    case "at": {
      const minutes = Math.round((next.at.getTime() - now.getTime()) / 60_000);
      return minutes < 1 ? t("곧", "Soon") : minutes < 60 ? t(`${minutes}분 뒤`, `in ${minutes} min`) : <TimeCell iso={next.at.toISOString()} />;
    }
    default: {
      const _exhaustive: never = next;
      return _exhaustive;
    }
  }
}
