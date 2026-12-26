"use client";

import { ChevronLeft } from "lucide-react";
import Link from "next/link";
import { useCallback, useMemo, useState } from "react";

import { EquityDrawdownChart, type EquityLine } from "@/components/chart/EquityDrawdownChart";
import { useTrading } from "@/components/frame/trading";
import { useStartGate } from "@/components/ownership/use-start-gate";
import { CreateRace } from "@/components/race/CreateRace";
import { PromotionDialog } from "@/components/race/PromotionDialog";
import { MAX_RACERS, RaceTable } from "@/components/race/RaceTable";
import { Alert, Button, ConfirmDialog, ResourceView, SectionHeader, Select } from "@/components/ui";
import { useCopy, useI18n } from "@/design-system/i18n";
import { addDecimal, formatAmount, multiplyDecimal, percent } from "@/lib/format";
import { describeFailure } from "@/lib/plain-error";
import { ShadowArenaApiClient, type CreateShadowArenaPayload } from "@/lib/shadow-api";
import type { ShadowArena, ShadowEntryView, ShadowLeaderboardResponse } from "@/lib/shadow-schemas";
import { resourceData, usePolledResource } from "@/lib/trading/resource";

const POLL_MS = 60_000;

/** 모의 경주: strategies trade virtual money on the same live prices, and only a tested one is promoted. */
export function RaceScreen() {
  const { client } = useTrading();
  const t = useCopy();
  const api = useMemo(() => new ShadowArenaApiClient("", client.fetchImpl), [client]);
  const [chosen, setChosen] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);
  const load = useCallback(async (signal: AbortSignal): Promise<{ arenas: ShadowArena[]; board: ShadowLeaderboardResponse | null }> => {
    const arenas = await api.listArenas(signal);
    const id = arenas.find(({ arena_id }) => arena_id === chosen)?.arena_id ?? arenas[0]?.arena_id;
    return { arenas, board: id ? await api.getLeaderboard(id, signal) : null };
  }, [api, chosen]);
  const { resource, refresh } = usePolledResource(load, POLL_MS);
  const arenas = resourceData(resource)?.arenas ?? [];

  async function create(payload: CreateShadowArenaPayload) {
    const made = await api.createArena(payload);
    setCreating(false);
    setChosen(made.arena.arena_id);
    await refresh();
  }
  return (
    <div className="sl-screen">
      <div className="flex items-center gap-2">
        <Link href="/strategies" aria-label={t("전략 목록", "All strategies")} className="grid size-7 shrink-0 place-items-center rounded-md text-muted-foreground hover:bg-surface-elevated"><ChevronLeft size={17} aria-hidden /></Link>
        <div className="min-w-0 flex-1">
          <SectionHeader level={1} title={t("모의 경주", "Race")} hint={t("가상 돈으로 같은 시세에서 겨룹니다. 계좌와 주문 내역에는 아무 영향이 없습니다.", "Virtual money on the same live prices. Your account and orders are never touched.")}
            actions={<>
              {arenas.length > 1 && <Select aria-label={t("경주 고르기", "Choose a race")} className="w-auto max-w-60" value={resourceData(resource)?.board?.arena.arena_id ?? ""} onChange={({ target }) => setChosen(target.value)}>
                {arenas.map(({ arena_id, name }) => <option key={arena_id} value={arena_id}>{name}</option>)}</Select>}
              {arenas.length > 0 && !creating && <Button variant="outline" onClick={() => setCreating(true)}>{t("새 경주", "New race")}</Button>}
            </>} />
        </div>
      </div>
      <ResourceView resource={resource} label={t("모의 경주", "races")} onRetry={() => void refresh()}>
        {({ board }) => (
          <div className="space-y-5">
            {(creating || !board) && <CreateRace onCreate={create} onCancel={board ? () => setCreating(false) : undefined} />}
            {board && !creating && <Race key={board.arena.arena_id} api={api} board={board} refresh={refresh} />}
          </div>
        )}
      </ResourceView>
    </div>
  );
}

function raceLines(entries: readonly ShadowEntryView[], benchmark: ShadowEntryView | null, held: string): EquityLine[] {
  const line = (entry: ShadowEntryView, kind: EquityLine["kind"]): EquityLine => ({
    id: entry.entry_id, kind, label: kind === "benchmark" ? held : entry.workflow_name,
    // One point per trading date: the last check of the day.
    points: [...new Map(entry.equity_curve.map(({ trading_date, net_return_pct }) => [trading_date, net_return_pct])).entries()]
      .sort(([a], [b]) => a.localeCompare(b)).map(([date, value]) => ({ date, value: multiplyDecimal(addDecimal(value, "1"), "100") })),
  });
  return [...entries.map((entry) => line(entry, "strategy")), ...(benchmark ? [line(benchmark, "benchmark")] : [])].filter(({ points }) => points.length > 1);
}

function Race({ api, board, refresh }: { api: ShadowArenaApiClient; board: ShadowLeaderboardResponse; refresh: () => Promise<void> }) {
  const { client, safety } = useTrading();
  const { messages: { autopilot }, locale } = useI18n();
  const t = useCopy();
  const { arena, benchmark } = board;
  const [busy, setBusy] = useState<string | null>(null);
  const [message, setMessage] = useState<{ tone: "status" | "alert"; text: string } | null>(null);
  const [reviewing, setReviewing] = useState<ShadowEntryView | null>(null);
  const [startGate, startDialog] = useStartGate();
  const [leaving, setLeaving] = useState<ShadowEntryView | null>(null);
  const loadWorkflows = useCallback((signal: AbortSignal) => client.listWorkflows(signal), [client]);
  const workflows = resourceData(usePolledResource(loadWorkflows, 0).resource) ?? [];
  const entries = board.entries.filter(({ status }) => status !== "withdrawn");
  const racing = entries.filter(({ status }) => status === "active" || status === "graduated");
  const free = workflows.filter(({ id }) => !racing.some(({ workflow_id }) => workflow_id === id));
  const [first, ...rest] = useMemo(() => raceLines(entries, benchmark, t("그냥 보유", "Holding")), [benchmark, entries, t]);
  const cash = arena.currency === "KRW" ? arena.initial_cash_krw : arena.initial_cash_usd;

  async function act(key: string, work: () => Promise<string>) {
    setBusy(key);
    setMessage(null);
    try {
      const text = await work();
      await refresh();
      setMessage({ tone: "status", text });
    } catch (error) {
      setMessage({ tone: "alert", text: describeFailure(error) });
    } finally {
      setBusy(null);
    }
  }
  const tick = () => act("tick", async () => {
    // Market hours are respected: a check on closing prices would record trades nobody could make.
    const result = await api.tickArena(arena.arena_id, { force_market_hours: false });
    return result.skipped_market_closed ? t("정규장이 아니어서 확인하지 않았습니다. 장이 열리면 저절로 확인합니다.", "The market is closed, so nothing was checked. It runs by itself in market hours.")
      : result.skipped_idempotent ? t("이번 주기는 이미 확인했습니다.", "This interval was already checked.")
        : t(`전략 ${result.entries_processed}개를 확인했고 가상 체결이 ${result.fills_recorded}건 있었습니다.`, `Checked ${result.entries_processed} strategies, with ${result.fills_recorded} virtual fills.`);
  });
  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
        <h2 className="text-base font-semibold">{arena.name}</h2>
        <p className="sl-tabular text-xs text-muted-foreground">{t("각자 가상으로", "Each starts with")} {formatAmount(cash, arena.currency, locale)} · {t(`정규장에 ${Math.round(arena.tick_interval_seconds / 60)}분마다 확인`, `checked every ${Math.round(arena.tick_interval_seconds / 60)} min in market hours`)} · {t("마지막 확인", "last check")} {arena.last_tick_at_utc ? new Date(arena.last_tick_at_utc).toLocaleString(locale, { month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", hourCycle: "h23" }) : t("아직 없음", "none yet")}</p>
        <div className="ml-auto flex flex-wrap items-center gap-2">
          <Select aria-label={t("참가시킬 전략", "Strategy to add")} className="w-auto max-w-56" value="" disabled={busy !== null || racing.length >= MAX_RACERS || free.length === 0}
            onChange={({ target }) => { const id = target.value; void act("enroll", async () => { const entry = await api.enrollWorkflow(arena.arena_id, id); return t(`‘${entry.workflow_name}’ 전략이 0일부터 시작합니다.`, `“${entry.workflow_name}” starts from day 0.`); }); }}>
            <option value="">{racing.length >= MAX_RACERS ? t(`${MAX_RACERS}개까지 참가`, `${MAX_RACERS} at most`) : free.length === 0 ? t("더 참가할 전략 없음", "No other strategy") : t("전략 참가시키기", "Add a strategy")}</option>
            {free.map(({ id, name }) => <option key={id} value={id}>{name}</option>)}
          </Select>
          <Button variant="outline" disabled={busy !== null} onClick={() => void tick()}>{busy === "tick" ? t("확인하는 중", "Checking") : t("지금 확인", "Check now")}</Button>
        </div>
      </div>
      {message && <Alert role={message.tone} tone={message.tone === "alert" ? "error" : "info"}>{message.text}</Alert>}
      {first ? (
        <EquityDrawdownChart lines={[first, ...rest]} currency={null} log={false} height={280} label={t(`${arena.name}의 자산, 모두 100에서 시작`, `Equity in ${arena.name}, all starting at 100`)} />
      ) : <p className="rounded-lg border border-border bg-surface px-3 py-6 text-center text-sm text-muted-foreground">{t("거래일이 이틀 쌓이면 곡선을 그립니다. 가상 자산을 100에서 시작한 값으로 비교합니다.", "The curves appear after two trading days. Each virtual account starts at 100.")}</p>}
      <RaceTable entries={entries} benchmark={benchmark} busy={busy !== null} onReview={setReviewing} onLeave={setLeaving}
        onRestart={(entry) => void act("fork", async () => { await api.forkEntry(entry.entry_id); return t("바뀐 규칙으로 0일부터 다시 시작했습니다.", "Restarted from day 0 with the changed rule."); })} />
      <p className="text-xs text-muted-foreground">{t(
        `운용으로 넘기는 조건: 거래일 ${arena.policy.min_trading_days}일, 낙폭 ${percent(arena.policy.max_drawdown_pct, 0)} 이하, 끝난 거래 ${arena.policy.min_closed_trades}회, 비용 뺀 수익 ${percent(arena.policy.min_net_return_pct, 1)} 초과, 도중에 규칙 변경이나 오류 없음${arena.policy.require_beat_benchmark ? ", 보유보다 나은 수익" : ""}.`,
        `To be promoted: ${arena.policy.min_trading_days} trading days, a fall of ${percent(arena.policy.max_drawdown_pct, 0)} or less, ${arena.policy.min_closed_trades} closed trades, more than ${percent(arena.policy.min_net_return_pct, 1)} after costs, and no edit or error on the way${arena.policy.require_beat_benchmark ? ", and a better return than holding" : ""}.`)}</p>
      {startDialog}
      <PromotionDialog entry={reviewing} onClose={() => setReviewing(null)} onPromote={(entry, policy) => startGate(async (confirmed) => {
        if (!(await safety.verifyPaper())) throw new Error(autopilot.paperOnly);
        await api.promoteEntry(entry.entry_id, { confirm: true, target_policy: policy, interval_seconds: 300, market_hours_only: true, enable_schedule: true, ...(confirmed && { confirm_outside_trading: true }) });
        await refresh();
        setMessage({ tone: "status", text: t(`‘${entry.workflow_name}’ 전략을 운용으로 넘겼습니다. ‘${autopilot.policies[policy]}’ 권한으로 모의 운용을 시작했습니다.`, `“${entry.workflow_name}” is promoted and runs on paper with the permission “${autopilot.policies[policy]}”.`) });
      })} />
      <ConfirmDialog open={leaving !== null} onOpenChange={(open) => { if (!open) setLeaving(null); }} title={t("경주에서 뺄까요?", "Remove it from the race?")} confirmLabel={t("빼기", "Remove")}
        description={t("쌓인 가상 기록이 끝납니다. 다시 참가하면 0일부터 시작합니다. 전략과 일정은 그대로입니다.", "Its virtual record ends, and joining again starts from day 0. The strategy and its schedule stay.")}
        onConfirm={async () => {
          if (!leaving) return;
          await api.withdrawEntry(leaving.entry_id);
          await refresh();
        }} />
    </div>
  );
}
