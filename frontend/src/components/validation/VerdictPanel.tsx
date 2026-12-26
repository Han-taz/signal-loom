"use client";

import { Check, CircleDashed, CircleHelp, LoaderCircle, TriangleAlert, X } from "lucide-react";
import type { ReactNode } from "react";

import { Button, StateBadge, type StateTone } from "@/components/ui";
import { useCopy, useI18n } from "@/design-system/i18n";
import { formatAmount, percent, signedPercent } from "@/lib/format";
import type { HoldingPlan, Overall, QuantCheck, QuantStat } from "@/lib/quant";
import type { Currency } from "@/lib/schemas";
import { checkText, checkTitle, concentrationSentence, fallText, luckSentence, missingText, nextStep, OVERALL, type NextStep } from "@/lib/quant-text";

const OVERALL_TONE: Record<Overall, StateTone> = {
  paper_ready: "ok", review: "problem", not_enough_evidence: "waiting", holding_plan: "off", checking: "running", unknown: "problem",
};
const CHECK_LOOK: Record<QuantCheck["status"], { icon: typeof Check; ko: string; en: string; className: string }> = {
  pass: { icon: Check, ko: "통과", en: "Passed", className: "text-success-text" },
  weak: { icon: TriangleAlert, ko: "약함", en: "Weak", className: "text-warning-text" },
  fail: { icon: X, ko: "실패", en: "Failed", className: "text-warning-text" },
  not_enough_data: { icon: CircleHelp, ko: "자료 부족", en: "Too little data", className: "text-muted-foreground" },
  not_applicable: { icon: CircleDashed, ko: "해당 없음", en: "Does not apply", className: "text-muted-foreground" },
  not_run: { icon: CircleDashed, ko: "안 해 봄", en: "Not run", className: "text-muted-foreground" },
  running: { icon: LoaderCircle, ko: "확인 중", en: "Running", className: "text-muted-foreground" },
  unknown: { icon: CircleHelp, ko: "알 수 없음", en: "Unknown", className: "text-warning-text" },
};
const STEP_LABEL: Record<NextStep, [ko: string, en: string]> = {
  rule: ["규칙 열기", "Open the rule"], map: ["지도 보기", "See the map"], walk: ["구간별 시험", "Rolling test"],
  history: ["시세 더 불러오기", "Load more prices"], race: ["모의 경주로", "Go to the race"],
};

export function OverallBadge({ overall }: { overall: Overall }) {
  const t = useCopy();
  return <StateBadge tone={OVERALL_TONE[overall]}>{t(OVERALL[overall].ko, OVERALL[overall].en)}</StateBadge>;
}

/** Icon and word for one check. Color is never the only sign. */
export function CheckStatus({ status }: { status: QuantCheck["status"] }) {
  const t = useCopy();
  const { icon: Icon, ko, en, className } = CHECK_LOOK[status];
  return (
    <span className={`inline-flex shrink-0 items-center gap-1 text-xs font-medium whitespace-nowrap ${className}`}>
      <Icon size={13} aria-hidden className={status === "running" ? "animate-spin" : undefined} />{t(ko, en)}
    </span>
  );
}

/** What a plan that only keeps fixed weights asks of its owner: the risk to bear and the cost of upkeep. */
export function HoldingPlanFacts({ plan, currency, sessions }: { plan: HoldingPlan; currency: Currency; sessions: number }) {
  const t = useCopy();
  const { locale } = useI18n();
  const text = (stat: QuantStat, format: (raw: string) => string) => stat.value === null ? missingText(stat.missing_reason, t) : format(stat.value);
  const facts: [string, string][] = [
    [t("가장 나빴던 12개월", "Worst 12 months"), text(plan.worst_12_months, (raw) => signedPercent(raw, 1))],
    [t("최대 낙폭", "Largest fall"), text(plan.max_drawdown, (raw) => fallText(raw))],
    [t("고점을 되찾기까지 가장 길었던 때", "Longest wait for a new high"), t(`${plan.longest_underwater_sessions}거래일`, `${plan.longest_underwater_sessions} sessions`)],
    [t("한 해 동안 흔들리는 폭", "Swings in a year"), text(plan.volatility, (raw) => percent(raw, 1))],
    [t("비중 조정", "Rebalances"), t(`${plan.rebalances}번`, String(plan.rebalances))],
    [t("낸 비용", "Costs paid"), `${formatAmount(plan.costs_paid, currency, locale)} (${t("연", "yearly")} ${text(plan.yearly_cost_rate, (raw) => percent(raw, 2))})`],
  ];
  return (
    <div data-testid="holding-plan">
      <dl className="sl-tabular grid gap-x-6 border-y border-border text-sm @2xl:grid-cols-2">
        {facts.map(([label, value]) => <div key={label} className="flex justify-between gap-3 py-1"><dt className="text-muted-foreground">{label}</dt><dd className="text-right font-medium">{value}</dd></div>)}
      </dl>
      <p className="mt-1 text-xs text-muted-foreground">{t(`거래일 ${sessions.toLocaleString("en-US")}일 기준`, `Over ${sessions.toLocaleString("en-US")} sessions`)}</p>
    </div>
  );
}

function overallReason(overall: Overall, checks: readonly QuantCheck[], t: ReturnType<typeof useCopy>): string {
  const failed = checks.filter(({ status }) => status === "fail").length;
  const weak = checks.filter(({ status }) => status === "weak").length;
  const isWeak = (wanted: string) => checks.some(({ name, status }) => name === wanted && status === "weak");
  const named = (status: QuantCheck["status"]) => checks.filter((check) => check.status === status).map(({ name }) => checkTitle(name, t)).join(", ");
  switch (overall) {
    case "paper_ready": return [
      weak > 0 ? t(`실패한 검사는 없고, 약한 검사가 ${weak}개 있습니다(${named("weak")}).`, `No check failed, and ${weak} came out weak (${named("weak")}).`) : t("실패하거나 약한 검사가 없습니다.", "No check failed or came out weak."),
      checks.some(({ status }) => status === "not_run") ? t(`아직 안 해 본 검사: ${named("not_run")}.`, `Not run yet: ${named("not_run")}.`) : "",
      t("앞으로도 번다는 뜻은 아니니 모의투자로 확인하세요.", "That is no promise about the future, so confirm it on paper."),
    ].filter(Boolean).join(" ");
    case "review": return failed === 0 && isWeak("luck")
      ? t("실패한 검사는 없지만, 운보다 낫다는 것이 확실하지 않으면 통과시키지 않습니다.", "Nothing failed, but a strategy does not pass until it is clearly better than luck.")
      : failed === 0 && isWeak("concentration") ? t("실패한 검사는 없지만, 이익의 절반 넘게 거래 1건에서 나오면 통과시키지 않습니다.", "Nothing failed, but a strategy does not pass when one trade made more than half of the profit.")
      : failed > 0 ? t(`검사 ${checks.length}개 중 ${failed}개에 실패했습니다.`, `It failed ${failed} of ${checks.length} checks.`) : t(`실패는 없지만 약한 검사가 ${weak}개라 믿기 이릅니다.`, `Nothing failed, but ${weak} weak checks are too many to rely on.`);
    case "not_enough_evidence": return !checks.some(({ name, status }) => name === "sample" && status === "fail")
      ? t(`판단할 수 없는 검사가 있어 판정을 미룹니다: ${named("not_enough_data") || named("not_run")}.`, `No verdict, because a check could not be judged: ${named("not_enough_data") || named("not_run")}.`)
      : t("좋다 나쁘다를 말할 만큼 거래나 기간이 쌓이지 않았습니다. 수익률이 좋아 보여도 믿지 마세요.", "There are too few trades or years to call it good or bad. Do not trust the return yet.");
    case "holding_plan": return t("전략 실력을 판정하지 않습니다. 모의투자로 시작할 수는 있습니다.", "No skill is judged. It can still run on paper.");
    case "checking": return t("검사가 끝나면 판정이 나옵니다.", "The verdict appears when the checks are done.");
    case "unknown": return t("서버가 보낸 판정을 이 화면이 모릅니다. 앱을 새로 고치세요.", "The server sent a verdict this screen does not know. Reload the app.");
  }
}

interface VerdictPanelProps {
  /** Null for a what-if, which has no verdict. */
  overall: Overall | null;
  checks: readonly QuantCheck[];
  /** The tested rule follows a trend. False when that is not known. */
  trend: boolean;
  canLoadMore: boolean;
  onStep: (step: NextStep) => void;
  onAsk: (check: QuantCheck) => void;
  /** A change to the rule that addresses this check, if there is one. */
  fix: (check: QuantCheck) => { label: string; apply: () => void } | null;
  children?: ReactNode;
}

/** The answer first: is it better than luck, what failed, and what to do about it. */
export function VerdictPanel({ overall, checks, trend, canLoadMore, onStep, onAsk, fix, children }: VerdictPanelProps) {
  const t = useCopy();
  const luck = luckSentence(checks.find(({ name }) => name === "luck"), t);
  const spread = checks.find(({ name }) => name === "concentration");
  const source = concentrationSentence(spread, t);
  // Nothing can be fixed about a plan that only holds, so its checks are facts and not a to-do list.
  const facts = overall === "holding_plan";
  const open = facts ? [] : checks.filter(({ status }) => ["fail", "weak", "not_enough_data", "unknown"].includes(status));
  const settled = checks.filter((check) => !open.includes(check));
  // Without enough trades every other check says the same thing, so the first one speaks for them.
  const thin = open.find(({ name, status }) => name === "sample" && status === "fail");
  const short = thin ? open.filter((check) => check === thin || check.status !== "not_enough_data") : open;
  return (
    <section aria-label={t("판정", "Verdict")} className="min-w-0 space-y-3">
      <div>
        <div className="flex flex-wrap items-center gap-x-2.5 gap-y-1">
          {overall ? <OverallBadge overall={overall} /> : <StateBadge tone="off">{t("가정을 바꾼 결과", "What-if")}</StateBadge>}
          <h2 className="text-xl font-semibold" data-testid="luck-answer">{luck.answer}</h2>
        </div>
        {source && <p className={`mt-1 text-base font-semibold ${spread?.status === "pass" ? "text-foreground" : "text-warning-text"}`} data-testid="profit-source">{source.answer}</p>}
        <p className="mt-1 text-sm" data-testid="luck-why">{luck.why}</p>
        {overall && <p className="mt-0.5 text-sm text-muted-foreground">{overallReason(overall, checks, t)}</p>}
      </div>
      {children}
      {short.length > 0 && (
        <ul className="divide-y divide-border border-y border-border" data-testid="open-checks">
          {[...short].sort((a, b) => Number(b.status === "fail") - Number(a.status === "fail")).map((check) => {
            const next = nextStep(check, canLoadMore, t);
            const quick = fix(check);
            return (
              <li key={check.name} className="grid grid-cols-[4.5rem_minmax(0,1fr)] gap-x-2 py-2">
                <span className="pt-0.5"><CheckStatus status={check.status} /></span>
                <div className="min-w-0 space-y-1">
                  <p className="text-sm"><span className="font-medium">{checkTitle(check.name, t)}</span> <span className="sl-tabular text-muted-foreground">{check.name === "luck" ? t("위에 적은 결과입니다.", "This is the result above.") : checkText(check, t, trend)}</span></p>
                  {next && (
                    <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-sm">
                      <span>{t("다음:", "Next:")} {next.text}</span>
                      {quick && <Button size="sm" variant="outline" onClick={quick.apply}>{quick.label}</Button>}
                      <Button size="sm" variant="outline" onClick={() => onStep(next.step)}>{t(...STEP_LABEL[next.step])}</Button>
                      <Button size="sm" variant="ghost" onClick={() => onAsk(check)}>{t("AI에게 묻기", "Ask the AI")}</Button>
                    </div>
                  )}
                </div>
              </li>
            );
          })}
        </ul>
      )}
      {short.length < open.length && <p className="text-xs text-muted-foreground">{t("거래가 충분히 쌓이기 전에는 나머지 검사도 판단할 수 없습니다.", "The other checks need enough trades first.")}</p>}
      {settled.length > 0 && (
        <details className="text-sm">
          <summary className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-muted-foreground">
            {facts ? <span>{t("검사 결과는 참고로만 보세요.", "Read the checks as facts, not as a verdict.")}</span> : settled.map((check) => <span key={check.name} className="inline-flex items-center gap-1"><CheckStatus status={check.status} /> {checkTitle(check.name, t)}</span>)}
            <span className="underline underline-offset-2">{t("이유 보기", "Show why")}</span>
          </summary>
          <ul className="mt-2 space-y-1.5">
            {settled.map((check) => <li key={check.name}>{facts && <><CheckStatus status={check.status} /> </>}<span className="font-medium">{checkTitle(check.name, t)}</span> <span className="sl-tabular text-muted-foreground">{checkText(check, t, trend)}</span></li>)}
          </ul>
        </details>
      )}
    </section>
  );
}
