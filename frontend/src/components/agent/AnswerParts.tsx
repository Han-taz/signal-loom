"use client";

import { Check, ChevronRight, ExternalLink, LoaderCircle, TriangleAlert } from "lucide-react";
import { useState } from "react";

import { useTrading } from "@/components/frame/trading";
import { useWorkbench } from "@/components/frame/workbench";
import { Button, StateBadge } from "@/components/ui";
import { useCopy, useI18n } from "@/design-system/i18n";
import type { OrderDraftPayload } from "@/lib/a2ui-schemas";
import { acceptProposal, discardProposal } from "@/lib/agent-api";
import type { ActionOutcome, ActionProposal, AgentExtras, WebSource } from "@/lib/agent-schemas";
import { ApiRequestError } from "@/lib/api";
import { formatAmount, multiplyDecimal } from "@/lib/format";
import { DecimalStringSchema } from "@/lib/schemas";
import { describeFailure } from "@/lib/plain-error";

export interface StepLine { key: string | number; ko: string; en: string; state: "running" | "done" | "failed"; summary: string }

export function StepList({ steps }: { steps: readonly StepLine[] }) {
  const { locale } = useI18n();
  const t = useCopy();
  return (
    <ol className="space-y-1 text-xs" aria-label={t("진행 단계", "Steps")}>
      {steps.map(({ key, ko, en, state, summary }) => (
        <li key={key} className="flex items-start gap-1.5">
          {state === "running" ? <LoaderCircle size={13} className="mt-px shrink-0 animate-spin" aria-label={t("진행 중", "Running")} />
            : state === "done" ? <Check size={13} className="mt-px shrink-0 text-success-text" aria-label={t("완료", "Done")} />
              : <TriangleAlert size={13} className="mt-px shrink-0 text-warning-text" aria-label={t("실패", "Failed")} />}
          <span className="min-w-0 break-words"><span className="font-medium">{locale === "ko" ? ko : en}</span>{summary && <span className="text-muted-foreground"> {summary}</span>}</span>
        </li>
      ))}
    </ol>
  );
}

/** What the answer rests on. Folded, because most answers are read without it. */
export function StepSummary({ steps }: { steps: readonly StepLine[] }) {
  const [open, setOpen] = useState(false);
  const { locale } = useI18n();
  const t = useCopy();
  if (steps.length === 0) return null;
  const failed = steps.filter(({ state }) => state === "failed").length;
  return (
    <div className="text-xs">
      <button type="button" aria-expanded={open} onClick={() => setOpen((current) => !current)} className="flex w-full min-w-0 items-center gap-1 rounded-sm text-left text-muted-foreground hover:text-foreground">
        <ChevronRight size={13} aria-hidden className={`shrink-0 ${open ? "rotate-90" : ""}`} />
        <span className="shrink-0">{t(`확인한 자료 ${steps.length}건`, `${steps.length} lookups`)}{failed > 0 && t(` (실패 ${failed})`, ` (${failed} failed)`)}</span>
        {!open && <span className="truncate">· {[...new Set(steps.map(({ ko, en }) => (locale === "ko" ? ko : en)))].join(", ")}</span>}
      </button>
      {open && <div className="mt-1.5 pl-4"><StepList steps={steps} /></div>}
    </div>
  );
}

/** Pages the answer used. The provider's own date kind is named, because "found" is not "published". */
export function SourceList({ sources }: { sources: readonly WebSource[] }) {
  const { locale } = useI18n();
  const t = useCopy();
  if (sources.length === 0) return null;
  const day = { year: "numeric", month: "2-digit", day: "2-digit" } as const;
  const when = (date: string, kind: WebSource["date_kind"]) => {
    // The AI connection says only how many days ago, so a time would be invented.
    if (kind === "updated") return `${new Date(date).toLocaleDateString(locale, day)} ${t("갱신", "updated")}`;
    const time = new Date(date).toLocaleString(locale, { ...day, hour: "2-digit", minute: "2-digit", hourCycle: "h23" });
    return `${time} ${kind === "seen" ? t("수집", "found") : t("발행", "published")}`;
  };
  return (
    <section aria-label={t("출처", "Sources")} className="space-y-1.5 rounded-md border border-border p-2.5 text-xs">
      <h4 className="font-semibold">{t(`출처 ${sources.length}건`, `${sources.length} sources`)}</h4>
      <ol className="space-y-1.5">
        {sources.map(({ url, title, source, date, date_kind }) => (
          <li key={url}>
            <a href={url} target="_blank" rel="noopener noreferrer nofollow" className="font-medium break-words underline underline-offset-2">
              {title || source}<ExternalLink size={11} aria-hidden className="ml-0.5 inline align-baseline" /><span className="sr-only"> ({t("새 창", "new window")})</span>
            </a>
            <p className="sl-tabular text-muted-foreground">
              {source} · {date === null ? t("날짜 모름", "date unknown") : when(date, date_kind)}
            </p>
          </li>
        ))}
      </ol>
      {sources.some(({ provider }) => provider === "gdelt") && (
        <p className="text-muted-foreground">{t("뉴스 자료: ", "News data: ")}<a href="https://www.gdeltproject.org/" target="_blank" rel="noopener noreferrer" className="underline underline-offset-2">The GDELT Project</a></p>
      )}
    </section>
  );
}

export function NotUnderstood({ items }: { items: AgentExtras["not_understood"] }) {
  const t = useCopy();
  if (items.length === 0) return null;
  return (
    <section aria-label={t("처리하지 못한 부분", "Not handled")} className="space-y-1 rounded-md border border-warning-border bg-warning-surface p-2.5 text-xs">
      <h4 className="flex items-center gap-1 font-semibold text-warning-text"><TriangleAlert size={13} aria-hidden />{t("처리하지 못한 부분", "Not handled")}</h4>
      <ul className="space-y-1">
        {items.map(({ text, reason }, index) => <li key={index} className="break-words"><span className="font-medium">“{text}”</span> {reason}</li>)}
      </ul>
    </section>
  );
}

const summaryOf = (item: { summary_ko: string; summary_en: string }, locale: string) => (locale === "ko" ? item.summary_ko : item.summary_en);

export function OutcomeList({ outcomes, onShowWatches }: { outcomes: readonly ActionOutcome[]; onShowWatches: () => void }) {
  const { locale } = useI18n();
  const t = useCopy();
  if (outcomes.length === 0) return null;
  return (
    <ul aria-label={t("실행한 일", "Actions taken")} className="space-y-1 text-xs">
      {outcomes.map((outcome, index) => (
        <li key={outcome.result_id ?? index} className="flex flex-wrap items-center gap-1.5 rounded-md border border-border px-2.5 py-1.5">
          <StateBadge tone={outcome.ok ? "ok" : "problem"}>{outcome.ok ? t("완료", "Done") : t("실패", "Failed")}</StateBadge>
          <span className="min-w-0 break-words">{summaryOf(outcome, locale)}{outcome.error && ` (${outcome.error})`}</span>
          <button type="button" className="ml-auto underline underline-offset-2" onClick={onShowWatches}>{t("감시 보기", "Alerts")}</button>
        </li>
      ))}
    </ul>
  );
}

type Decision = "open" | "working" | "done" | "discarded" | "gone";
/** Keeps decisions when the user opens another chat and comes back. */
const decisions = new Map<string, Decision>();

/** Something the agent wants to start after it read web text. Nothing runs until the user accepts. */
export function ActionProposalCard({ proposal, usable, onStarted }: { proposal: ActionProposal; usable: boolean; onStarted: () => void }) {
  const { client } = useTrading();
  const { locale } = useI18n();
  const t = useCopy();
  const id = proposal.proposal_id;
  const [state, setStateValue] = useState<Decision>(() => decisions.get(id) ?? (usable && Date.parse(proposal.expires_at_utc) > Date.now() ? "open" : "gone"));
  const [failure, setFailure] = useState<string | null>(null);
  const setState = (next: Decision) => { decisions.set(id, next); setStateValue(next); };

  async function decide(accept: boolean) {
    setStateValue("working");
    setFailure(null);
    try {
      if (!accept) {
        await discardProposal(client, id);
        setState("discarded");
        return;
      }
      const outcome = await acceptProposal(client, id);
      setState(outcome.ok ? "done" : "open");
      if (outcome.ok) onStarted();
      else setFailure(outcome.error ?? t("시작하지 못했습니다.", "It could not start."));
    } catch (error) {
      if (error instanceof ApiRequestError && error.status === 404) setState("gone");
      else {
        // The answer was lost, so the list is read again in case the action did start.
        setState("open");
        setFailure(describeFailure(error));
        onStarted();
      }
    }
  }
  return (
    <section aria-label={t("실행 제안", "Suggested action")} data-testid="action-proposal" className="space-y-1.5 rounded-md border border-border-strong p-2.5 text-xs">
      <p className="text-[13px] font-medium break-words">{summaryOf(proposal, locale)}</p>
      {state === "open" || state === "working" ? (
        <>
          <p className="text-muted-foreground">{t("웹 글을 읽은 대화라 바로 시작하지 않았습니다.", "Not started, because this chat read text from the web.")}</p>
          <div className="flex gap-1.5">
            <Button size="sm" disabled={state === "working"} onClick={() => void decide(true)}>{t("적용", "Apply")}</Button>
            <Button size="sm" variant="outline" disabled={state === "working"} onClick={() => void decide(false)}>{t("버리기", "Discard")}</Button>
          </div>
        </>
      ) : state === "done" ? <StateBadge tone="ok">{t("적용됨", "Applied")}</StateBadge>
        : state === "discarded" ? <StateBadge tone="off">{t("버림", "Discarded")}</StateBadge>
          : <p className="text-muted-foreground">{t("이미 처리했거나 시간이 지난 제안입니다.", "Already handled, or expired.")}</p>}
      {failure && <p role="alert" className="text-warning-text">{failure}</p>}
    </section>
  );
}

/** Fills the one order ticket. The user reads it there and submits it there. */
export function OrderDraftCard({ draft }: { draft: OrderDraftPayload }) {
  const { openTicket } = useWorkbench();
  const { locale, messages } = useI18n();
  const t = useCopy();
  const priced = DecimalStringSchema.safeParse(draft.limit_price).success;
  return (
    <section aria-label={t("주문 초안", "Order draft")} data-testid="order-draft" className="space-y-1.5 rounded-md border border-border-strong p-2.5 text-xs">
      <p className="text-[13px] font-medium">{draft.name} {messages.orderSide[draft.side]} {draft.quantity}{t("주", " shares")}</p>
      <p className="sl-tabular text-muted-foreground">
        {messages.orderKind[draft.order_kind]} {priced ? <>{formatAmount(draft.limit_price, draft.currency, locale)} · {t("약", "about")} {formatAmount(multiplyDecimal(draft.limit_price, draft.quantity), draft.currency, locale)}</>
          : t("현재가를 읽지 못해 가격이 비어 있습니다", "No quote, so the price is empty")}
      </p>
      <Button size="sm" onClick={() => openTicket({
        symbol: { exchange: draft.exchange, ticker: draft.ticker }, name: draft.name, side: draft.side, quantity: draft.quantity,
        orderKind: draft.order_kind, limitPrice: priced ? draft.limit_price : undefined, priceAsOf: draft.quote_as_of_utc,
      })}>{t("주문서에 채우기", "Fill the ticket")}</Button>
      <p className="text-muted-foreground">{t("주문은 주문서에서 직접 보냅니다.", "You send the order from the ticket.")}</p>
    </section>
  );
}
