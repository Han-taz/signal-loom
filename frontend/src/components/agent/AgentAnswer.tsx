"use client";

import { Check, Copy } from "lucide-react";
import { useState } from "react";

import { AgentMarkdown } from "@/components/agent/AgentMarkdown";
import { AgentSurface } from "@/components/agent/AgentSurface";
import { ActionProposalCard, NotUnderstood, OrderDraftCard, OutcomeList, SourceList, StepSummary } from "@/components/agent/AnswerParts";
import { ChangeSetCard } from "@/components/agent/ChangeSetCard";
import type { AnswerMessage } from "@/components/agent/use-agent-chat";
import { useCopy, useI18n } from "@/design-system/i18n";
import type { A2UISurfaceState } from "@/lib/a2ui-schemas";
import { plainChanges } from "@/lib/plain-change";

interface AgentAnswerProps {
  message: AnswerMessage;
  /** Follow-up questions show under the newest answer only. */
  last: boolean;
  /** A later answer holds another proposal for the strategy. */
  replaced: boolean;
  busy: boolean;
  onAsk: (question: string) => void;
  onAlertsChanged: () => void;
  onShowAlerts: () => void;
  onSurface: (surface: A2UISurfaceState) => void;
  onAction: (surfaceId: string, componentId: string, name: string, context: Record<string, unknown>) => void;
}

export function AgentAnswer({ message, last, replaced, busy, onAsk, onAlertsChanged, onShowAlerts, onSurface, onAction }: AgentAnswerProps) {
  const { locale } = useI18n();
  const t = useCopy();
  const [copied, setCopied] = useState(false);
  const { extras, usable } = message;
  // The server also writes these into the text, for the next turn's model. The rows below say it better.
  const inRows = [...extras.action_proposals, ...extras.actions].flatMap(({ summary_ko, summary_en }) => [`> ${summary_ko}`, `> ${summary_en}`]);
  const text = message.text.split("\n").filter((line) => !inRows.some((row) => line.startsWith(row))).join("\n");
  const canUse = (id: string) => usable === null || usable.includes(id);

  async function copy() {
    try {
      await navigator.clipboard.writeText(message.text);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1500);
    } catch {
      // Without clipboard access the text can still be selected.
    }
  }

  return (
    <article className="group space-y-2" aria-label={t("답변", "Answer")}>
      <AgentMarkdown content={text} />
      <NotUnderstood items={extras.not_understood} />
      {extras.change_set && (
        <ChangeSetCard key={extras.change_set.change_set_id} changeSet={extras.change_set} replaced={replaced} canvas={message.canvas} usable={canUse(extras.change_set.change_set_id)}
          onAskAgain={() => onAsk(message.question)} />
      )}
      {extras.action_proposals.map((proposal) => (
        <ActionProposalCard key={proposal.proposal_id} proposal={proposal} usable={canUse(proposal.proposal_id)} onStarted={onAlertsChanged} />
      ))}
      <OutcomeList outcomes={extras.actions} onShowWatches={onShowAlerts} />
      {message.orderDraft && <OrderDraftCard draft={message.orderDraft} />}
      {/* The change rows replace the server's own card, which can only apply everything at once. */}
      {extras.change_set === null && Object.values(message.surfaces).map((surface) => (
        <AgentSurface key={surface.surfaceId} surface={surface} busy={busy} onChange={onSurface}
          onAction={(componentId, name, context) => onAction(surface.surfaceId, componentId, name, context)} />
      ))}
      <SourceList sources={extras.web_sources} />
      <StepSummary steps={message.steps.map((step, index) => ({
        key: index, ko: step.label_ko, en: step.label_en, state: step.ok ? "done" : "failed", summary: plainChanges([step.summary], locale === "ko")[0] ?? "",
      }))} />
      <div className="flex items-center gap-2 text-xs text-muted-foreground">
        <span className="truncate">{message.by?.kind === "rules" ? t("앱의 규칙으로 바로 답함", "Answered by the app's own rules") : message.by && <>{t("AI가 쓴 답이라 틀릴 수 있음", "Written by an AI, may be wrong")}{message.by.name && ` · ${message.by.name.split("/").pop()}`}</>}</span>
        <button type="button" aria-label={t("답변 복사", "Copy answer")} onClick={() => void copy()} className="ml-auto inline-flex h-6 items-center gap-1 rounded-sm px-1 hover:text-foreground">
          {copied ? <><Check size={12} aria-hidden />{t("복사됨", "Copied")}</> : <Copy size={12} aria-hidden />}
        </button>
      </div>
      {last && !busy && message.suggestions.length > 0 && (
        <ul aria-label={t("이어서 물어보기", "Follow-up questions")} className="space-y-1">
          {message.suggestions.map((suggestion) => (
            <li key={suggestion}><button type="button" onClick={() => onAsk(suggestion)} className="w-full rounded-md border border-border px-2.5 py-1.5 text-left text-xs hover:bg-surface-elevated">{suggestion}</button></li>
          ))}
        </ul>
      )}
    </article>
  );
}
