"use client";

import { Copy, Flag, Plus, Trash2 } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useMemo, useRef, useState, type MouseEvent } from "react";

import { byText } from "@/components/dock/cells";
import { useSymbolName } from "@/components/frame/symbol-name";
import { useTrading } from "@/components/frame/trading";
import { StrategyDeleteDialog } from "@/components/strategy/StrategyDeleteDialog";
import {
  Alert, Button, DataTable, EmptyState, Input, ResourceView, SectionHeader, Select, StaleNotice, StateBadge,
  type DataColumn, type StateTone,
} from "@/components/ui";
import { useCopy, useI18n } from "@/design-system/i18n";
import { ApiRequestError } from "@/lib/api";
import { directionClass, signedPercent } from "@/lib/format";
import { describeFailure } from "@/lib/plain-error";
import { staleReason } from "@/lib/stale-verdict";
import { explainScheduleError } from "@/lib/plain-schedule";
import {
  getVerdictDetail, listAllSchedules, listAllWorkflows, listEditTimes, listVerdicts,
  type ListOverall, type ListStat, type VerdictDetail,
} from "@/lib/strategy-list-api";
import { symbolCode } from "@/lib/symbols";
import {
  byStat, byVerdictThenEdited, copyOf, matchesSearch, matchesState, STATE_FILTERS, strategyRows, testNumbers,
  VERDICT_KEYS, verdictKey,
  type StateFilter, type StrategyRow, type TestNumbers, type Universe, type VerdictEntry, type VerdictKey,
} from "@/lib/strategy-list";
import type { SymbolId } from "@/lib/schemas";
import { resourceData, usePolledResource, type Resource } from "@/lib/trading/resource";
import { fallText } from "@/lib/quant-text";

const MAX_COMPARED = 5;

const href = (id: string) => `/strategies/${encodeURIComponent(id)}`;
const stop = (event: MouseEvent) => event.stopPropagation();

function useCopyText() {
  const t = useCopy();
  return useMemo(() => ({
    verdict: {
      paper_ready: t("모의투자 가능", "Ready for paper"),
      review: t("재검토", "Review"),
      not_enough_evidence: t("근거 부족", "Not enough evidence"),
      checking: t("검증 중", "Testing"),
      holding_plan: t("보유 계획", "Holding plan"),
      stale: t("다시 검증 필요", "Test again"),
      untested: t("검증 전", "Not tested"),
      unknown: t("확인 안 됨", "Unknown"),
    } satisfies Record<VerdictKey, string>,
    state: {
      all: t("모든 상태", "Any state"),
      running: t("운용 중", "Running"),
      failed: t("실행 오류", "Run failed"),
      paused: t("멈춤", "Paused"),
      none: t("일정 없음", "No schedule"),
    } satisfies Record<StateFilter, string>,
    missing: (reason: string | null) => ({
      short_history: t("기간이 짧아 계산할 수 없습니다", "The period is too short"),
      too_few_returns: t("수익률 표본이 모자랍니다", "Too few returns"),
      no_fills: t("체결이 없습니다", "No fills"),
      no_benchmark: t("비교 대상이 없습니다", "Nothing to compare with"),
    })[reason ?? ""] ?? t("계산할 수 없습니다", "Cannot be computed"),
  }), [t]);
}

/** What is traded, on the line under the strategy's name. */
function UniverseLine({ universe }: { universe: Universe }) {
  const t = useCopy();
  const { locale } = useI18n();
  const [first, ...rest] = universe.symbols;
  const all = universe.symbols.map((symbol) => symbolCode(symbol, locale)).join(", ");
  let text = t("종목 없음", "No symbol");
  if (universe.ranked) text = t(`${universe.symbols.length}종목 중 순위 선정`, `Ranked from ${universe.symbols.length}`);
  return (
    <span className="block truncate text-xs leading-3.5 text-muted-foreground" title={all || undefined}>
      {first && !universe.ranked
        ? <><SymbolName symbol={first} />{rest.length > 0 && t(` 외 ${rest.length}`, ` +${rest.length}`)}</>
        : text}
    </span>
  );
}

function SymbolName({ symbol }: { symbol: SymbolId }) {
  const name = useSymbolName(symbol);
  const { locale } = useI18n();
  return <>{name ? `${name} ${symbol.ticker}` : symbolCode(symbol, locale)}</>;
}

/** The day is enough here; the exact time is in the title. */
function EditedDate({ iso }: { iso: string }) {
  const { locale } = useI18n();
  const date = new Date(iso);
  const sameYear = date.getFullYear() === new Date().getFullYear();
  return (
    <time dateTime={iso} title={date.toLocaleString(locale)} className="text-muted-foreground">
      {date.toLocaleDateString(locale, { year: sameYear ? undefined : "2-digit", month: "numeric", day: "numeric" })}
    </time>
  );
}

const TONE: Record<ListOverall, StateTone> = { paper_ready: "ok", review: "waiting", not_enough_evidence: "off", checking: "running", holding_plan: "off", unknown: "problem" };

/** Reads every verdict, then the fair benchmark of each tested strategy once per test. */
function useVerdicts() {
  const { client } = useTrading();
  const seen = useRef(new Map<string, VerdictDetail>());
  const load = useCallback(async (signal: AbortSignal) => {
    const rows = await listVerdicts(client, signal);
    const entries = await Promise.all(rows.map(async (row): Promise<[string, VerdictEntry]> => {
      if (!row.headline) return [row.workflow_id, { row, detail: null }];
      const key = `${row.workflow_id}@${row.status}@${row.overall}@${row.tested_at_utc}`;
      let detail = seen.current.get(key) ?? null;
      if (!detail) {
        // A failure is not cached, so the next read tries again.
        detail = await getVerdictDetail(client, row.workflow_id, signal).catch(() => null);
        if (detail) seen.current.set(key, detail);
      }
      return [row.workflow_id, { row, detail }];
    }));
    return new Map(entries);
  }, [client]);
  return usePolledResource(load, 10_000);
}

export function StrategyListScreen() {
  const { client } = useTrading();
  const router = useRouter();
  const t = useCopy();
  const copy = useCopyText();
  const { locale, messages } = useI18n();

  const loadStrategies = useCallback(async (signal: AbortSignal) => {
    const [graphs, editedAt] = await Promise.all([
      listAllWorkflows(client, signal),
      listEditTimes(client, signal).catch(() => null),
    ]);
    return { graphs, editedAt };
  }, [client]);
  const loadSchedules = useCallback((signal: AbortSignal) => listAllSchedules(client, signal), [client]);
  const strategies = usePolledResource(loadStrategies, 30_000);
  const schedules = usePolledResource(loadSchedules, 15_000);
  const verdicts = useVerdicts();

  const [query, setQuery] = useState("");
  const [verdictFilter, setVerdictFilter] = useState<VerdictKey | "all">("all");
  const [stateFilter, setStateFilter] = useState<StateFilter>("all");
  const [selected, setSelected] = useState<string[]>([]);
  const [deleting, setDeleting] = useState<{ id: string; name: string } | null>(null);
  const [copying, setCopying] = useState(false);
  const [notice, setNotice] = useState<{ text: string; id?: string; failed?: boolean } | null>(null);

  const data = resourceData(strategies.resource);
  const rows = useMemo(
    () => strategyRows(data?.graphs ?? [], resourceData(schedules.resource), resourceData(verdicts.resource), data?.editedAt ?? null),
    [data, schedules.resource, verdicts.resource],
  );
  const shown = rows.filter((row) => matchesSearch(row, query)
    && (verdictFilter === "all" || verdictKey(row.verdict) === verdictFilter)
    && matchesState(row.state, stateFilter));
  const filtered = query.trim() !== "" || verdictFilter !== "all" || stateFilter !== "all";
  // A strategy deleted elsewhere must not stay in the comparison.
  const chosen = selected.filter((id) => rows.some((row) => row.id === id));

  const refresh = () => Promise.all([strategies.refresh(), schedules.refresh(), verdicts.refresh()]);
  const clearFilters = () => { setQuery(""); setVerdictFilter("all"); setStateFilter("all"); };

  async function duplicate(row: StrategyRow) {
    setCopying(true);
    setNotice(null);
    try {
      const graph = await client.getWorkflow(row.id);
      for (let attempt = 2; ; attempt += 1) {
        const next = copyOf(graph, rows.map(({ id }) => id), t("사본", "copy"), attempt);
        try {
          // 0 means "must not exist yet", so a copy never overwrites a strategy.
          await client.saveWorkflow(next, undefined, 0);
        } catch (failure) {
          if (failure instanceof ApiRequestError && failure.code === "workflow_revision_conflict" && attempt < 20) continue;
          throw failure;
        }
        setNotice({ text: t(`‘${next.name}’ 사본을 만들었습니다. 일정은 복제하지 않습니다.`, `Created “${next.name}”. Schedules are not copied.`), id: next.id });
        await refresh();
        return;
      }
    } catch (failure) {
      setNotice({ failed: true, text: `${t(`‘${row.name}’ 복제에 실패했습니다.`, `Could not copy “${row.name}”.`)} ${describeFailure(failure)}` });
    } finally {
      setCopying(false);
    }
  }

  const pending = (resource: Resource<unknown>) => (resource.kind === "loading" ? t("확인 중", "Checking") : t("확인 안 됨", "Unknown"));
  const muted = (text: string, title?: string) => <span className="text-muted-foreground" title={title}>{text}</span>;

  /** One number of the last test. Untested, running, unreadable and uncomputable all look different. */
  function numberCell(row: StrategyRow, read: (numbers: TestNumbers) => ListStat | null, format: (value: string) => string, direction: boolean) {
    const numbers = testNumbers(row);
    if (!numbers) {
      if (row.verdict.kind === "untested") return <><span aria-hidden className="text-muted-foreground">—</span><span className="sr-only">{copy.verdict.untested}</span></>;
      if (row.verdict.kind === "running") return muted(t("계산 중", "Working"));
      return muted(pending(verdicts.resource));
    }
    const stat = read(numbers);
    if (!stat) return muted(t("확인 안 됨", "Unknown"));
    if (stat.value === null) return muted(t("계산 불가", "No value"), copy.missing(stat.missing_reason));
    const old = row.verdict.kind !== "current";
    return (
      <span className={old ? "text-muted-foreground" : direction ? directionClass(stat.value) : undefined}
        title={old ? t("이전 검증의 값입니다", "From an earlier test") : undefined}>
        {old && <span className="mr-1 text-xs">{t("이전", "old")}</span>}
        {format(stat.value)}
      </span>
    );
  }

  function verdictCell(row: StrategyRow) {
    const { verdict } = row;
    const testLink = (label: string) => (
      <Link href={`${href(row.id)}?tab=test`} onClick={stop} className="rounded-sm text-xs font-medium underline underline-offset-2"
        aria-label={`${row.name} ${label}`}>{label}</Link>
    );
    switch (verdict.kind) {
      case "current":
        return <StateBadge tone={TONE[verdict.overall]}>{copy.verdict[verdict.overall]}</StateBadge>;
      case "running":
        return <StateBadge tone="running">{copy.verdict.checking}</StateBadge>;
      case "stale": {
        const why = [
          staleReason(verdict.revision, verdict.testedRevision, t),
          verdict.previous && t(`이전 판정: ${copy.verdict[verdict.previous]}.`, `Previous verdict: ${copy.verdict[verdict.previous]}.`),
          t("눌러서 다시 검증하세요.", "Open to test again."),
        ].filter(Boolean).join(" ");
        return (
          <Link href={`${href(row.id)}?tab=test`} onClick={stop} className="inline-flex rounded-sm" title={why} aria-label={`${row.name} ${copy.verdict.stale}`}>
            <StateBadge tone="waiting">{copy.verdict.stale}</StateBadge>
          </Link>
        );
      }
      case "untested":
        return <span className="inline-flex items-center gap-2">{muted(copy.verdict.untested)}{testLink(t("검증하기", "Test"))}</span>;
      case "unknown":
        return muted(pending(verdicts.resource));
      default: {
        const _exhaustive: never = verdict;
        return _exhaustive;
      }
    }
  }

  function stateCell({ state }: StrategyRow) {
    switch (state.kind) {
      case "unknown":
        return muted(pending(schedules.resource));
      case "none":
        return muted(copy.state.none);
      case "paused":
        return <StateBadge tone="off">{copy.state.paused}</StateBadge>;
      case "running":
      case "failed":
        return (
          state.kind === "running"
            ? <StateBadge tone="ok">{messages.autopilot.policies[state.policy]}</StateBadge>
            : <StateBadge tone="problem" title={`${messages.autopilot.policies[state.policy]}: ${explainScheduleError(state.error, locale, state.error.includes("KRX:") ? "KRW" : "USD")}`}>{copy.state.failed}</StateBadge>
        );
      default: {
        const _exhaustive: never = state;
        return _exhaustive;
      }
    }
  }

  function selectCell(row: StrategyRow) {
    const checked = chosen.includes(row.id);
    const why = checked ? null
      : !testNumbers(row) ? t("검증한 전략만 비교할 수 있습니다", "Only tested strategies can be compared")
        : chosen.length >= MAX_COMPARED ? t(`${MAX_COMPARED}개까지 비교합니다`, `Compare up to ${MAX_COMPARED}`) : null;
    return (
      <label className="inline-flex size-6 items-center justify-center" onClick={stop} title={why ?? undefined}>
        <input type="checkbox" className="size-4 accent-[var(--sl-accent)]" checked={checked} disabled={why !== null}
          aria-label={t(`${row.name} 비교에 담기`, `Add ${row.name} to the comparison`)}
          onChange={() => setSelected(checked ? chosen.filter((id) => id !== row.id) : [...chosen, row.id])} />
      </label>
    );
  }

  const percentColumn = (id: string, header: string, read: (numbers: TestNumbers) => ListStat | null, format: (value: string) => string, direction = true, optional = false): DataColumn<StrategyRow> => ({
    id, header, optional, align: "end", compare: byStat(read), cell: (row) => numberCell(row, read, format, direction),
  });
  const gap = (value: string) => `${signedPercent(value, 1)}p`;

  const columns: DataColumn<StrategyRow>[] = [
    { id: "select", header: t("비교", "Pick"), cell: selectCell },
    { id: "name", title: true, grow: true, header: t("이름 · 대상", "Name · universe"), compare: byText((row) => row.name), cell: (row) => (
      <>
        <Link href={href(row.id)} onClick={stop} className="block truncate font-medium leading-4 hover:underline" title={row.name}>{row.name}</Link>
        <UniverseLine universe={row.universe} />
      </>
    ) },
    { id: "state", header: t("운용", "Running"), cell: stateCell, compare: byText((row) => row.state.kind) },
    { id: "verdict", header: t("판정", "Verdict"), cell: verdictCell, compare: byVerdictThenEdited },
    percentColumn("cagr", t("연수익", "Yearly"), ({ cagr }) => cagr, (value) => signedPercent(value, 1)),
    percentColumn("matched", t("같은 비중 대비", "vs matched"), ({ overMatched }) => overMatched, gap),
    percentColumn("holding", t("전액 보유 대비", "vs all-in"), ({ overHolding }) => overHolding, gap, true, true),
    percentColumn("drawdown", t("최대 낙폭", "Fall"), ({ drawdown }) => drawdown, (value) => fallText(value, 1), false),
    { id: "trades", header: t("거래", "Trades"), align: "end",
      compare: (a, b) => (testNumbers(a)?.trades ?? -1) - (testNumbers(b)?.trades ?? -1),
      cell: (row) => {
        const numbers = testNumbers(row);
        if (!numbers) return numberCell(row, () => null, String, false);
        return (
          <span className={row.verdict.kind === "current" ? undefined : "text-muted-foreground"}
            title={numbers.tradeUnit === "rebalance_sell" ? t("리밸런싱 매도 수", "Rebalancing sells") : t("사고판 완결 거래 수", "Closed round trips")}>
            {numbers.trades.toLocaleString()}
          </span>
        );
      } },
    { id: "edited", header: t("수정", "Edited"), align: "end", optional: true,
      compare: (a, b) => (a.editedAt ?? "").localeCompare(b.editedAt ?? ""),
      cell: (row) => (row.editedAt ? <EditedDate iso={row.editedAt} /> : muted(t("확인 안 됨", "Unknown"))) },
    { id: "actions", header: t("작업", "Actions"), actions: true, cell: (row) => (
      <span className="inline-flex">
        <Button size="sm" variant="ghost" disabled={copying} aria-label={t(`${row.name} 복제`, `Duplicate ${row.name}`)} title={t("복제", "Duplicate")}
          onClick={() => void duplicate(row)}><Copy size={14} aria-hidden /></Button>
        <Button size="sm" variant="ghost" aria-label={t(`${row.name} 삭제`, `Delete ${row.name}`)} title={t("삭제", "Delete")}
          onClick={() => { setNotice(null); setDeleting({ id: row.id, name: row.name }); }}><Trash2 size={14} aria-hidden /></Button>
      </span>
    ) },
  ];

  const count = (key: VerdictKey) => rows.filter((row) => verdictKey(row.verdict) === key).length;
  const hint = [
    resourceData(verdicts.resource) && `${copy.verdict.paper_ready} ${count("paper_ready")}`,
    resourceData(schedules.resource) && `${copy.state.running} ${rows.filter((row) => matchesState(row.state, "running")).length}`,
    resourceData(schedules.resource) && rows.some((row) => matchesState(row.state, "paused")) && `${copy.state.paused} ${rows.filter((row) => matchesState(row.state, "paused")).length}`,
  ].filter(Boolean).join(" · ");
  const staleRead = [
    { resource: schedules.resource, retry: schedules.refresh },
    { resource: verdicts.resource, retry: verdicts.refresh },
  ];

  return (
    <div className="sl-screen">
      <SectionHeader level={1} title={t("전략", "Strategies")} count={data ? rows.length : undefined} hint={data && rows.length > 0 ? hint : undefined}
        actions={(
          <>
            <Button asChild variant="outline"><Link href="/strategies/race" title={t("저장한 전략을 가상 계좌에서 나란히 돌려 봅니다", "Run saved strategies side by side in a virtual account")}><Flag size={15} aria-hidden />{t("모의 경주", "Paper race")}</Link></Button>
            <Button asChild><Link href="/strategies/new"><Plus size={15} aria-hidden />{t("새 전략", "New strategy")}</Link></Button>
          </>
        )} />

      {data && rows.length > 0 && (
        <div className="flex flex-wrap items-center gap-2">
          <Input type="search" className="w-56" aria-label={t("전략 검색", "Search strategies")} placeholder={t("이름·종목 코드 검색", "Name or ticker")}
            value={query} onChange={(event) => setQuery(event.target.value)} />
          <Select className="w-auto" aria-label={t("판정으로 거르기", "Filter by verdict")} value={verdictFilter}
            onChange={(event) => setVerdictFilter(event.target.value as VerdictKey | "all")}>
            <option value="all">{t("모든 판정", "Any verdict")}</option>
            {VERDICT_KEYS.filter((key) => count(key) > 0 || key === verdictFilter).map((key) => <option key={key} value={key}>{`${copy.verdict[key]} (${count(key)})`}</option>)}
          </Select>
          <Select className="w-auto" aria-label={t("상태로 거르기", "Filter by state")} value={stateFilter}
            onChange={(event) => setStateFilter(event.target.value as StateFilter)}>
            {STATE_FILTERS.map((key) => <option key={key} value={key}>{copy.state[key]}</option>)}
          </Select>
          {filtered && <Button variant="ghost" onClick={clearFilters}>{t("필터 지우기", "Clear filters")}</Button>}
          <div className="ml-auto flex items-center gap-2">
            {chosen.length > 0 && (
              <>
                <span className="sl-tabular text-xs text-muted-foreground" role="status">{t(`${chosen.length}/${MAX_COMPARED} 선택`, `${chosen.length}/${MAX_COMPARED} picked`)}</span>
                <Button variant="ghost" onClick={() => setSelected([])}>{t("선택 해제", "Clear")}</Button>
              </>
            )}
            {chosen.length >= 2
              ? <Button asChild variant="secondary"><Link href={`/strategies/compare?ids=${chosen.map(encodeURIComponent).join(",")}`}>{t("비교", "Compare")}</Link></Button>
              : <Button variant="secondary" disabled title={t("검증한 전략을 2개 이상 고르세요", "Pick two or more tested strategies")}>{t("비교", "Compare")}</Button>}
          </div>
        </div>
      )}

      {notice && (
        <Alert role={notice.failed ? "alert" : "status"} tone={notice.failed ? "error" : "success"}>
          {notice.text}{" "}
          {notice.id && <Link href={href(notice.id)} className="underline underline-offset-2">{t("사본 열기", "Open the copy")}</Link>}
        </Alert>
      )}

      {/* Eleven columns, so tighter than the shared table to fit beside an open pane. */}
      <section className="overflow-x-auto rounded-lg border border-border bg-surface min-[760px]:[&_:is(th,td)]:px-2">
        {data && staleRead.map(({ resource, retry }, index) => resource.kind === "stale"
          ? <StaleNotice key={index} loadedAt={resource.loadedAt} error={resource.error} onRetry={() => void retry()} />
          : resource.kind === "error"
            ? (
              <Alert key={index} role="alert" tone="warning" className="m-2 flex items-center justify-between gap-2">
                <span>{index === 0
                  ? t("일정을 읽지 못해 실행 상태를 알 수 없습니다.", "Schedules could not be read, so running state is unknown.")
                  : t("검증 결과를 읽지 못해 판정을 알 수 없습니다.", "Test results could not be read, so verdicts are unknown.")} {resource.error}</span>
                <Button size="sm" variant="outline" onClick={() => void retry()}>{t("다시 시도", "Retry")}</Button>
              </Alert>
            ) : null)}
        <ResourceView resource={strategies.resource} label={t("전략", "strategies")} onRetry={() => void strategies.refresh()}>
          {() => rows.length === 0 ? (
            <EmptyState title={t("저장한 전략이 없습니다", "No saved strategies")}
              detail={t("규칙을 만들어 저장하면 여기에서 검증하고 운용할 수 있습니다.", "Save a rule to test and run it from here.")}
              action={<Button asChild size="sm" variant="outline"><Link href="/strategies/new">{t("새 전략", "New strategy")}</Link></Button>} />
          ) : (
            <DataTable label={t("저장한 전략", "Saved strategies")} rows={shown} columns={columns} rowKey={(row) => row.id}
              defaultSort={{ id: "verdict", direction: "asc" }} onRowOpen={(row) => router.push(href(row.id))}
              empty={<EmptyState title={t("조건에 맞는 전략이 없습니다", "No strategy matches")}
                action={<Button size="sm" variant="outline" onClick={clearFilters}>{t("필터 지우기", "Clear filters")}</Button>} />} />
          )}
        </ResourceView>
      </section>

      {rows.length > 0 && (
        <p className="text-xs text-muted-foreground">
          {t("연수익은 비용을 뺀 검증 기간의 연환산 값입니다. ‘같은 비중 대비’는 전략이 평균적으로 투자한 만큼만 사서 계속 들고 있었을 때와의 차이, ‘전액 보유 대비’는 계좌 전부로 사서 들고 있었을 때와의 차이입니다.",
            "Yearly is the tested period’s annual return after costs. “vs matched” compares with buying and holding the share the strategy invested on average; “vs all-in” with holding the whole account.")}
        </p>
      )}

      {deleting && (
        <StrategyDeleteDialog key={deleting.id} target={deleting} onClose={() => setDeleting(null)}
          onDeleted={({ id, name }) => {
            setSelected((ids) => ids.filter((other) => other !== id));
            setNotice({ text: t(`‘${name}’ 전략을 삭제했습니다.`, `Deleted “${name}”.`) });
            void refresh();
          }} />
      )}
    </div>
  );
}
