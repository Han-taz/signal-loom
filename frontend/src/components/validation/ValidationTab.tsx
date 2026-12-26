"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useRouter } from "next/navigation";

import { useTrading } from "@/components/frame/trading";
import { useWorkbench } from "@/components/frame/workbench";
import { OneShareNotice } from "@/components/strategy/OneShareNotice";
import type { StrategyTabProps } from "@/components/strategy/strategy-tabs";
import { AssumptionsBar } from "@/components/validation/AssumptionsBar";
import { quickFix } from "@/components/validation/fixes";
import { GridTests } from "@/components/validation/GridTests";
import { HistoryLoader } from "@/components/validation/HistoryLoader";
import { JobProgress } from "@/components/validation/JobProgress";
import { CurveSection, HeadlineNumbers, SeenUnseen, type CurveState } from "@/components/validation/ResultSummary";
import { MonthlyReturns, MoreStatistics, TradeDistribution, TradeList } from "@/components/validation/TradeDetails";
import { TrustTests } from "@/components/validation/TrustTests";
import { useBackfill } from "@/components/validation/use-backfill";
import { useQuantJob } from "@/components/validation/use-quant-job";
import { HoldingPlanFacts, VerdictPanel } from "@/components/validation/VerdictPanel";
import { Alert, Button, ErrorState, LoadingState, StaleNotice, StateBadge } from "@/components/ui";
import { useCopy } from "@/design-system/i18n";
import { ApiRequestError } from "@/lib/api";
import { getQuantJob, getVerdict, type QuantCheck, type RunSettings, type StrategyVerdict, type ValidationResult, type ValidationSummary, type VerdictView } from "@/lib/quant";
import { checkText, checkTitle, failureText, warningText, type NextStep } from "@/lib/quant-text";
import { followsTrend } from "@/lib/rule-traits";
import { staleReason } from "@/lib/stale-verdict";
import { symbolsOf } from "@/lib/rule-outline";
import type { SymbolId } from "@/lib/schemas";
import { parseSymbolKey, symbolKey } from "@/lib/symbols";
import { usePolledResource } from "@/lib/trading/resource";
import { docFromGraph } from "@/lib/workflow-editor";
import { describeFailure } from "@/lib/plain-error";

/** 검증: is this strategy better than luck, and why. */
export function ValidationTab(props: StrategyTabProps) {
  const { client } = useTrading();
  const t = useCopy();
  const { workflowId, revision } = props;
  const load = useCallback((signal: AbortSignal) => revision > 0 ? getVerdict(client, workflowId, signal) : Promise.resolve(null), [client, revision, workflowId]);
  const { resource, refresh } = usePolledResource(load, 0);
  switch (resource.kind) {
    case "loading": return <LoadingState title={t("검증 결과를 불러오는 중", "Loading the test result")} />;
    case "error": return <ErrorState title={t("검증 결과를 읽지 못했습니다", "Could not read the test result")} detail={resource.error} onRetry={() => void refresh()} />;
    case "stale":
    case "ready":
      return (
        <>
          {resource.kind === "stale" && <StaleNotice loadedAt={resource.loadedAt} error={resource.error} onRetry={() => void refresh()} />}
          <Validation {...props} view={resource.data} readVerdict={() => void refresh()} />
        </>
      );
  }
}

/** A result on screen: the verdict of the saved rule, or a what-if that stands beside it. */
type Shown = { kind: "verdict"; verdict: StrategyVerdict } | { kind: "what_if"; result: ValidationResult };

function Validation({ workflowId, graph, revision, dirty, errorCount, save, edit, showRule, view, readVerdict }: StrategyTabProps & { view: VerdictView | null; readVerdict: () => void }) {
  const { client } = useTrading();
  const t = useCopy();
  const router = useRouter();
  const verdict = view?.verdict ?? null;
  const jobOf = (kind: "validation" | "parameter_plane" | "walk_forward") => view?.recent_jobs.find((job) => job.kind === kind);

  // A what-if from an earlier visit waits behind the verdict. One that ends here comes to the front.
  const [preferWhatIf, setPreferWhatIf] = useState(false);
  const ended = useCallback(() => {
    setPreferWhatIf(true);
    readVerdict();
  }, [readVerdict]);
  // The newest validation is either the one behind the verdict, one still running, one that failed, or a what-if.
  const newest = jobOf("validation");
  const run = useQuantJob(client, newest && newest.job_id !== verdict?.job_id ? newest.job_id : null, ended);
  const { askAgent } = useWorkbench();
  const [refusal, setRefusal] = useState<string | null>(null);
  const [missing, setMissing] = useState<{ symbols: SymbolId[]; settings: RunSettings } | null>(null);
  const [saving, setSaving] = useState(false);
  const [showOld, setShowOld] = useState(false);

  const start = useCallback(async (settings: RunSettings) => {
    setRefusal(null);
    setMissing(null);
    setPreferWhatIf(true);
    try {
      if (dirty) {
        setSaving(true);
        if (!(await save())) return;
      }
      await run.start({ kind: "validation", workflow_id: workflowId, settings });
    } catch (error) {
      const symbols = error instanceof ApiRequestError && error.code === "history_not_loaded" && Array.isArray(error.detail)
        ? error.detail.flatMap((key) => parseSymbolKey(key) ?? []) : [];
      if (symbols.length > 0) setMissing({ symbols, settings });
      else setRefusal(failureText(error, t));
    } finally {
      setSaving(false);
    }
  }, [dirty, run, save, t, workflowId]);

  const traded = new Set(graph ? symbolsOf(docFromGraph(graph).nodes).map(symbolKey) : []);
  const hasFund = graph !== null && (missing?.symbols ?? []).some((symbol) => !traded.has(symbolKey(symbol)));

  const pending = useRef<RunSettings>({});
  pending.current = missing?.settings ?? {};
  const backfill = useBackfill(client, workflowId, () => void start(pending.current));

  const finished = run.view.kind === "done" && run.view.job.result?.kind === "validation" ? run.view.job : null;
  const whatIf = finished?.what_if && finished.result?.kind === "validation" ? finished.result : null;
  const current = view?.status === "current" && !dirty;
  const outdated = dirty ? t("아직 저장하지 않은 규칙은 검증하지 않았습니다.", "The unsaved rule has not been tested.") : staleReason(view?.revision, verdict?.revision, t);
  const shown: Shown | null = whatIf && !dirty && (preferWhatIf || !current) ? { kind: "what_if", result: whatIf }
    : verdict && (current || showOld) ? { kind: "verdict", verdict } : null;

  const busy = saving || run.view.kind === "active" || run.view.kind === "starting";
  const blocked = !graph || errorCount > 0;
  const button = dirty ? t("저장하고 검증", "Save and test") : verdict ? t("다시 검증", "Test again") : t("검증 시작", "Start the test");
  const summary = shown?.kind === "verdict" ? shown.verdict.summary : shown?.result.summary ?? null;

  const curve = useCurve(verdict && shown?.kind === "verdict" ? verdict.job_id : null, finished?.job_id === verdict?.job_id && finished?.result?.kind === "validation" ? finished.result : null);
  const state: CurveState = shown?.kind === "what_if" ? { kind: "ready", result: shown.result } : curve;

  const onStep = (step: NextStep) => {
    if (step === "rule") showRule();
    else if (step === "race") router.push("/strategies/race");
    else if (step === "history") setMissing({ symbols: summary?.assumptions.symbols.map(({ symbol }) => symbol) ?? [], settings: {} });
    else document.getElementById(step)?.scrollIntoView({ behavior: "smooth", block: "start" });
  };
  // The rule on screen is the tested one only while the result is current.
  const trend = graph !== null && shown !== null && (shown.kind === "what_if" || current) && followsTrend(graph);
  const ask = (check: QuantCheck) => askAgent({
    prompt: t(
    `‘${graph?.name ?? workflowId}’ 전략이 검증의 ‘${checkTitle(check.name, t)}’ 검사를 통과하지 못했어. ${checkText(check, t, trend)} 규칙을 어떻게 고치면 좋을지 이유와 함께 제안해 줘.`,
    `The strategy “${graph?.name ?? workflowId}” did not pass the “${checkTitle(check.name, t)}” check. ${checkText(check, t, trend)} Suggest how to change the rule, and why.`),
    selection: { kind: "check", id: check.name.slice(0, 64), label: checkTitle(check.name, t) },
  });

  return (
    <div className="flex h-full min-h-0 flex-col bg-surface">
      {/* The assumptions sit below the scrolling part, so they never cover a control. */}
      <div className="min-h-0 flex-1 overflow-auto"><div className="sl-screen">
        {graph && <OneShareNotice nodes={graph.nodes} />}
        {(busy || run.view.kind === "ended") && (
          <section className="rounded-lg border border-border bg-surface p-3">
            {saving ? <p role="status" className="text-sm">{t("규칙을 저장하는 중", "Saving the rule")}</p> : <JobProgress view={run.view} name={t("검증", "Test")} onCancel={run.cancel} />}
          </section>
        )}
        {(missing || backfill.view.kind === "active" || backfill.view.kind === "failed") && (
          <section className="rounded-lg border border-border bg-surface p-3" data-testid="history-loader">
            <HistoryLoader symbols={missing?.symbols ?? []} hasFund={hasFund} backfill={backfill} />
          </section>
        )}
        {refusal && <Alert role="alert" tone="error">{t("검증할 수 없습니다", "Cannot test this")}: {refusal}</Alert>}

        {!shown && !busy && (
          <section className="space-y-2 rounded-lg border border-border bg-surface p-4">
            <div className="flex flex-wrap items-center gap-2">
              <StateBadge tone={verdict ? "waiting" : "off"}>{verdict ? t("다시 검증 필요", "Test again") : t("검증 전", "Not tested")}</StateBadge>
              <h2 className="text-lg font-semibold">{verdict ? t("지난 결과 뒤로 바뀐 것이 있습니다", "Something changed since the last result") : t("이 전략이 운보다 나은지 아직 모릅니다", "Nobody knows yet whether this beats luck")}</h2>
            </div>
            {verdict && <p className="max-w-3xl text-sm" data-testid="stale-why">{outdated}</p>}
            <p className="max-w-3xl text-sm text-muted-foreground">{t(
              "최근 10년의 실제 일봉으로 비용을 빼고 거래시킨 뒤, 무작위로 산 결과, 그냥 보유한 결과, 규칙이 본 적 없는 마지막 30%와 비교합니다.",
              "It trades ten years of real daily prices after costs, then compares the result with buying at random, with holding, and with the last 30% that the rule never saw.")}</p>
            <div className="flex flex-wrap items-center gap-3">
              <Button data-testid="start-validation" disabled={blocked} onClick={() => void start({})}>{button}</Button>
              {blocked && <span className="text-xs text-warning-text">{t("규칙에 고칠 점이 있어 검증할 수 없습니다.", "The rule has something to fix first.")} <button type="button" className="underline" onClick={() => showRule()}>{t("규칙 열기", "Open the rule")}</button></span>}
              {verdict && <Button variant="ghost" onClick={() => setShowOld(true)}>{t(`지난 결과 보기 (버전 ${verdict.revision})`, `Show the last result (version ${verdict.revision})`)}</Button>}
            </div>
          </section>
        )}
        {!shown && busy && <p className="py-6 text-center text-sm text-muted-foreground">{t("검사가 끝나면 이 자리에 판정이 나옵니다.", "The verdict appears here when the checks are done.")}</p>}

        {shown && summary && <>
          {shown.kind === "what_if" ? (
            <div role="note" className="flex flex-wrap items-center gap-x-3 gap-y-1 rounded-md border border-border-strong bg-surface px-3 py-2 text-sm" data-testid="what-if">
              <span><strong className="font-semibold">{t("가정을 바꿔 본 결과입니다.", "This is a what-if.")}</strong> {t("전략의 판정이 아니며, 목록과 운용에도 쓰지 않습니다.", "It is not the strategy's verdict and is not used in the list or when it runs.")}</span>
              {verdict && <Button size="sm" variant="outline" className="ml-auto" onClick={() => setPreferWhatIf(false)}>{t("판정으로 돌아가기", "Back to the verdict")}</Button>}
              {!verdict && <Button size="sm" variant="outline" className="ml-auto" disabled={busy} onClick={() => void start({})}>{t("기본 가정으로 검증", "Test with defaults")}</Button>}
            </div>
          ) : !current && (
            <Alert role="status" tone="info" className="flex flex-wrap items-center gap-2" data-testid="stale-verdict">
              {`${outdated} ${t(`아래는 그 전 결과입니다(버전 ${shown.verdict.revision}).`, `Below is the result from before (version ${shown.verdict.revision}).`)}`}
              <Button size="sm" variant="outline" className="ml-auto" disabled={blocked || busy} onClick={() => void start({})}>{button}</Button>
            </Alert>
          )}
          {shown.kind === "verdict" && whatIf && current && <button type="button" className="justify-self-start text-xs underline underline-offset-2" onClick={() => setPreferWhatIf(true)}>{t("가정을 바꿔 본 결과 보기", "Show the what-if result")}</button>}
          <Result shown={shown} trend={trend} summary={summary} state={state} onStep={onStep} onAsk={ask}
            fix={(check) => graph && current ? quickFix(check, graph, edit, showRule, t) : null}
            grids={shown.kind === "verdict" && current && graph && revision > 0 ? (
              <GridTests key={shown.verdict.job_id} workflowId={workflowId} graph={graph} lastDay={shown.verdict.summary.assumptions.last_day} sensitivity={shown.verdict.checks.find(({ name }) => name === "sensitivity")}
                mapJobId={jobOf("parameter_plane")?.job_id ?? null} walkJobId={jobOf("walk_forward")?.job_id ?? null} onMapped={readVerdict} />
            ) : <p className="border-t border-border pt-3 text-sm text-muted-foreground">{t("값 민감도와 구간별 시험은 지금 규칙의 판정이 있을 때 실행할 수 있습니다.", "The sensitivity map and the rolling test need a verdict for the current rule.")}</p>} />
        </>}
      </div></div>
      <AssumptionsBar assumptions={summary?.assumptions ?? null} whatIf={shown?.kind === "what_if"} busy={busy || blocked} onRun={(settings) => void start(settings)} />
    </div>
  );
}

interface ResultProps {
  shown: Shown;
  trend: boolean;
  summary: ValidationSummary;
  state: CurveState;
  onStep: (step: NextStep) => void;
  onAsk: (check: QuantCheck) => void;
  fix: (check: QuantCheck) => { label: string; apply: () => void } | null;
  grids: React.ReactNode;
}

function Result({ shown, trend, summary, state, onStep, onAsk, fix, grids }: ResultProps) {
  const t = useCopy();
  const checks = shown.kind === "verdict" ? shown.verdict.checks : summary.checks;
  const result = state.kind === "ready" ? state.result : null;
  return (
    <>
      <div className="grid gap-x-6 gap-y-4 @3xl:grid-cols-[minmax(0,3fr)_minmax(0,2fr)]">
        <VerdictPanel overall={shown.kind === "verdict" ? shown.verdict.overall : null} checks={checks} trend={trend} canLoadMore={summary.warnings.includes("history_incomplete")} onStep={onStep} onAsk={onAsk} fix={fix}>
          {summary.holding_plan && <HoldingPlanFacts plan={summary.holding_plan} currency={summary.assumptions.currency} sessions={summary.assumptions.sessions} />}
        </VerdictPanel>
        <div className="space-y-3">
          <SeenUnseen summary={summary} usage={shown.kind === "verdict" ? shown.verdict : null} />
          {summary.warnings.length > 0 && (
            <ul className="space-y-1 text-xs" data-testid="warnings" aria-label={t("읽을 때 주의할 점", "Read with care")}>
              {summary.warnings.map((code) => <li key={code} className={code === "zero_cost" || code === "survivorship" ? "text-warning-text" : "text-muted-foreground"}>{warningText(code, t)}
                {code === "history_incomplete" && <button type="button" className="ml-1 underline underline-offset-2" onClick={() => onStep("history")}>{t("불러오기", "Load them")}</button>}</li>)}
            </ul>
          )}
        </div>
      </div>
      <HeadlineNumbers summary={summary} rejections={result?.rejections ?? null} />
      <CurveSection state={state} summary={summary} />
      {result && <>
        <TrustTests result={result} checks={checks}>{grids}</TrustTests>
        <div className="grid gap-x-8 gap-y-6 border-t border-border pt-4 @5xl:grid-cols-2">
          <MonthlyReturns monthly={result.monthly} />
          <TradeDistribution result={result} />
        </div>
        <TradeList result={result} />
        <MoreStatistics performance={result.performance} />
      </>}
    </>
  );
}

/** Curves and trades of the job behind the verdict. They are too large to come with it. */
function useCurve(jobId: string | null, known: ValidationResult | null): CurveState {
  const { client } = useTrading();
  const t = useCopy();
  const [read, setRead] = useState<{ jobId: string; result: ValidationResult | null; message: string } | null>(null);
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    if (!jobId || known) return;
    const controller = new AbortController();
    setRead(null);
    getQuantJob(client, jobId, controller.signal).then(
      ({ result }) => setRead({ jobId, result: result?.kind === "validation" ? result : null, message: "" }),
      (error: unknown) => {
        if (controller.signal.aborted) return;
        const gone = error instanceof ApiRequestError && error.status === 404;
        setRead({ jobId, result: null, message: gone ? t("오래된 결과라 곡선이 지워졌습니다. 다시 검증하면 나옵니다.", "The curves of this old result were deleted. Test again to see them.") : describeFailure(error) });
      });
    return () => controller.abort();
  }, [attempt, client, jobId, known, t]);
  return useMemo<CurveState>(() => {
    if (known) return { kind: "ready", result: known };
    if (!read || read.jobId !== jobId) return { kind: "loading" };
    return read.result ? { kind: "ready", result: read.result } : { kind: "missing", message: read.message, onRetry: () => setAttempt((count) => count + 1) };
  }, [jobId, known, read]);
}
