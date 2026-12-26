"use client";

import { Eye, EyeOff } from "lucide-react";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";

import type { CanvasRef } from "@/components/agent/use-agent-chat";
import { useTrading } from "@/components/frame/trading";
import { mayLeave } from "@/components/strategy/use-workflow-document";
import { Button, StateBadge } from "@/components/ui";
import { useCopy, useI18n } from "@/design-system/i18n";
import { dropChanges, selectChanges } from "@/lib/agent-api";
import type { ChangeSet, ProposedChange } from "@/lib/agent-schemas";
import { ApiRequestError } from "@/lib/api";
import { plainChanges } from "@/lib/plain-change";
import {
  applyProposal, clearProposalPreview, getOpenStrategy, previewProposal, selectStrategyNode, useOpenStrategy,
} from "@/lib/strategy-editor-bridge";
import { describeFailure } from "@/lib/plain-error";

interface Progress {
  set: ChangeSet;
  /** Which changes are in the canvas, by canvas key. Undo brings back an earlier key, and with it the earlier answer. */
  applied: Readonly<Record<string, readonly string[]>>;
  /** Canvases the server refused, because the user edited them by hand. */
  refused: readonly string[];
}

/** Kept outside the card, so opening another chat and coming back does not forget what was applied. */
const remembered = new Map<string, Progress>();

interface ChangeSetCardProps {
  changeSet: ChangeSet;
  /** A later answer proposes other changes, so these are only a record. */
  replaced: boolean;
  /** The canvas the question was asked on. Null for a saved chat and for a strategy that was not open. */
  canvas: CanvasRef | null;
  usable: boolean;
  onAskAgain: () => void;
}

/** One row per requested change. Applying puts it on the canvas as one undo step and saves nothing. */
export function ChangeSetCard({ changeSet, replaced, canvas, usable, onAskAgain }: ChangeSetCardProps) {
  const { client } = useTrading();
  const router = useRouter();
  const { locale } = useI18n();
  const ko = locale === "ko";
  const t = useCopy();
  const open = useOpenStrategy();
  const id = changeSet.change_set_id;
  const [progress, setProgressState] = useState<Progress>(() => remembered.get(id)
    ?? { set: changeSet, applied: canvas ? { [canvas.key]: [] } : {}, refused: [] });
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState<string | null>(null);
  /** The rule after the last choice, and the proposal it belongs to. */
  const [outcome, setOutcome] = useState<{ proposal: string; applied: boolean; rule: readonly string[] } | null>(null);
  const [expired, setExpired] = useState(() => !usable || Date.parse(changeSet.expires_at_utc) <= Date.now());

  function setProgress(change: (current: Progress) => Progress) {
    setProgressState((current) => {
      const next = change(current);
      remembered.set(id, next);
      return next;
    });
  }

  const { changes } = progress.set;
  const here = open?.workflowId === changeSet.workflow_id && open.graph !== null;
  const knownCanvas = here && open.key in progress.applied;
  const applied = new Set(here ? progress.applied[open.key] : []);
  const edited = here && (progress.refused.includes(open.key) || (!knownCanvas && Object.keys(progress.applied).length > 0));
  const actionable = here && !edited && !expired && !replaced;
  const left = changes.filter((change) => !change.dropped && !applied.has(change.change_id));
  const previewed = open?.previewId?.startsWith(`${id}:`) ? open.previewId.slice(id.length + 1).split("+") : [];

  /** The change with everything it needs, in the server's order. */
  function withNeeds(wanted: readonly string[]): string[] {
    const all = new Set(wanted);
    for (const change of [...changes].reverse()) if (all.has(change.change_id)) change.requires.forEach((need) => all.add(need));
    return changes.map(({ change_id }) => change_id).filter((item) => all.has(item) && !applied.has(item));
  }

  async function select(call: "preview" | "apply", wanted: readonly string[], quiet = false) {
    const target = getOpenStrategy();
    if (busy || !target?.graph) return;
    const ids = withNeeds(wanted);
    const proposal = `${id}:${ids.join("+")}`;
    setBusy(true);
    setFailure(null);
    try {
      const selection = await selectChanges(client, call, id, ids, target.graph);
      const result = (call === "apply" ? applyProposal : previewProposal)({ id: proposal, graph: selection.graph, baseKey: target.key });
      if (!result.ok) {
        if (!quiet) setFailure(ko ? result.message.ko : result.message.en);
        return;
      }
      setOutcome({ proposal, applied: call === "apply", rule: ko ? selection.rule_ko : selection.rule_en });
      if (call === "apply") {
        setProgress((current) => ({
          ...current, set: selection.change_set,
          applied: { ...current.applied, [target.key]: selection.applied.filter((item) => !ids.includes(item)), [result.key]: selection.applied },
        }));
      }
    } catch (error) {
      if (error instanceof ApiRequestError && error.status === 409) setProgress((current) => ({ ...current, refused: [...current.refused, target.key] }));
      else if (error instanceof ApiRequestError && error.status === 404) setExpired(true);
      else if (!quiet) setFailure(refusalText(error, ko));
    } finally {
      setBusy(false);
    }
  }

  async function drop(change: ProposedChange) {
    if (busy) return;
    setBusy(true);
    setFailure(null);
    if (previewed.length > 0) clearProposalPreview();
    try {
      const set = await dropChanges(client, id, [change.change_id]);
      setProgress((current) => ({ ...current, set }));
    } catch (error) {
      if (error instanceof ApiRequestError && error.status === 404) setExpired(true);
      else setFailure(refusalText(error, ko));
    } finally {
      setBusy(false);
    }
  }

  // A new proposal shows itself on the graph once. After that the user decides.
  const fresh = canvas !== null && !remembered.has(id);
  useEffect(() => {
    if (!fresh || !usable) return;
    remembered.set(id, progress);
    if (getOpenStrategy()?.key === canvas?.key) void select("preview", changes.map(({ change_id }) => change_id), true);
    // Runs for the arrival of this proposal only, so nothing else is listed.
  }, [id]);

  /** What the change does. A chat from before the server said so has only the request. */
  const title = (change: ProposedChange) => (ko ? change.title_ko : change.title_en) || (plainChanges([change.request], ko)[0] ?? change.request);
  const names = (items: readonly ProposedChange[]) => items.map(title).join(", ");
  const allPreviewed = left.length > 0 && left.every(({ change_id }) => previewed.includes(change_id));
  const shown = outcome && (outcome.applied || open?.previewId === outcome.proposal) ? outcome : null;

  return (
    <section aria-label={t("제안한 변경", "Proposed changes")} data-testid="change-set" className="rounded-md border border-border-strong">
      <header className="flex min-h-8 flex-wrap items-center gap-x-1.5 border-b border-border px-2.5 py-1">
        <h4 className="mr-auto text-xs font-semibold">{t(`전략 변경 제안 ${changes.length}건`, `${changes.length} proposed changes`)}</h4>
        {actionable && left.length > 0 && (
          <>
            <Button size="sm" variant="ghost" aria-pressed={allPreviewed} disabled={busy}
              onClick={() => (allPreviewed ? clearProposalPreview() : void select("preview", left.map(({ change_id }) => change_id)))}>
              {allPreviewed ? <EyeOff size={13} aria-hidden /> : <Eye size={13} aria-hidden />}{allPreviewed ? t("미리보기 끄기", "Stop preview") : t("미리보기", "Preview")}
            </Button>
            {left.length > 1 && <Button size="sm" variant="outline" disabled={busy} onClick={() => void select("apply", left.map(({ change_id }) => change_id))}>{t("모두 적용", "Apply all")}</Button>}
          </>
        )}
      </header>
      <ul className="divide-y divide-border">
        {changes.map((change) => {
          const isApplied = applied.has(change.change_id);
          const missing = changes.filter(({ change_id }) => change.requires.includes(change_id) && !applied.has(change_id));
          const leaning = changes.filter((other) => !other.dropped && !applied.has(other.change_id) && other.requires.includes(change.change_id));
          const also = ko ? change.also_ko : change.also_en;
          return (
            <li key={change.change_id} aria-label={title(change)} className="space-y-1 px-2.5 py-2">
              <div className="flex items-start gap-2">
                <p className={`min-w-0 flex-1 text-[13px] font-medium break-words ${change.dropped ? "text-muted-foreground line-through" : ""}`}>{title(change)}</p>
                {change.dropped ? <StateBadge tone="off">{t("버림", "Discarded")}</StateBadge> : isApplied && <StateBadge tone="ok">{t("적용됨", "Applied")}</StateBadge>}
              </div>
              {!change.dropped && (
                <>
                  {title(change) !== change.request && <p className="text-xs break-words text-muted-foreground">{t("요청한 말: ", "You said: ")}“{change.request}”</p>}
                  {also.length > 0 && (
                    <ul aria-label={t("함께 바뀌는 것", "Changes along with it")} className="space-y-0.5 text-xs text-muted-foreground">
                      {also.map((line) => <li key={line} className="break-words">{t("함께: ", "Also: ")}{line}</li>)}
                    </ul>
                  )}
                  {!isApplied && missing.length > 0 && <p className="text-xs">{t("먼저 필요한 변경: ", "Needs: ")}{names(missing)}</p>}
                  <div className="flex flex-wrap gap-1.5 pt-0.5">
                    {!isApplied && (
                      <>
                        <Button size="sm" disabled={!actionable || busy} onClick={() => void select("apply", [change.change_id])}>
                          {missing.length > 0 ? t("함께 적용", "Apply together") : t("적용", "Apply")}
                        </Button>
                        <Button size="sm" variant="outline" disabled={busy || expired} onClick={() => void drop(change)}>
                          {t("버리기", "Discard")}
                        </Button>
                      </>
                    )}
                    {here && change.node_ids[0] && (isApplied
                      ? <Button size="sm" variant="ghost" onClick={() => selectStrategyNode(change.node_ids[0]!)}>{t("위치 보기", "Show")}</Button>
                      : changes.length > 1 && <Button size="sm" variant="ghost" disabled={!actionable || busy} onClick={() => void select("preview", [change.change_id])}>{t("이것만 보기", "Preview this")}</Button>)}
                  </div>
                  {!isApplied && leaning.length > 0 && <p className="text-xs text-muted-foreground">{t(`버리면 함께 버려지는 변경: ${names(leaning)}`, `Discarding also discards: ${names(leaning)}`)}</p>}
                </>
              )}
            </li>
          );
        })}
      </ul>
      {shown && shown.rule.length > 0 && (
        <section aria-label={t("바뀐 뒤의 규칙", "The rule after the change")} data-testid="rule-after" className="border-t border-border px-2.5 py-1.5 text-xs">
          <h5 className="font-medium">{shown.applied ? t("적용한 뒤의 규칙", "The rule now")
            : previewed.length < left.length ? t(`보고 있는 ${previewed.length}건만 적용하면`, `If you apply only the ${previewed.length} shown`)
              : t("이대로 적용하면", "If you apply this")}</h5>
          <ul className="mt-0.5 space-y-0.5 text-muted-foreground">{shown.rule.map((line) => <li key={line} className="break-words">{line}</li>)}</ul>
        </section>
      )}
      <footer className="space-y-1.5 border-t border-border px-2.5 py-1.5 text-xs text-muted-foreground empty:hidden">
        {failure && <p role="alert" className="text-warning-text">{failure}</p>}
        {left.length > 0 && replaced ? (
          <p>{t("아래에 더 새로운 제안이 있습니다.", "There is a newer proposal below.")}</p>
        ) : left.length > 0 && expired ? (
          <p>{t("이 제안은 더 쓸 수 없습니다. 1시간이 지났거나 서버가 다시 시작됐습니다. ", "This proposal can no longer be used. An hour passed or the server restarted. ")}<AskAgain onClick={onAskAgain} /></p>
        ) : left.length > 0 && edited ? (
          <p>{t("제안을 받은 뒤 전략을 고쳐서 그대로 적용할 수 없습니다. ", "You edited the strategy after this proposal, so it no longer fits. ")}<AskAgain onClick={onAskAgain} /></p>
        ) : left.length > 0 && !here ? (
          <p>
            {t("이 변경은 저장된 전략에 대한 것입니다. ", "These changes belong to a saved strategy. ")}
            <button type="button" className="font-medium text-foreground underline underline-offset-2"
              onClick={() => { if (mayLeave()) router.push(`/strategies/${encodeURIComponent(changeSet.workflow_id)}`); }}>{t("전략 열기", "Open it")}</button>
          </p>
        ) : applied.size > 0 ? (
          <p>{t("아직 저장하지 않았습니다. 전략 화면의 되돌리기로 되돌릴 수 있습니다.", "Not saved yet. Undo in the strategy screen takes it back.")}</p>
        ) : null}
      </footer>
    </section>
  );
}

function AskAgain({ onClick }: { onClick: () => void }) {
  const t = useCopy();
  return <button type="button" className="font-medium text-foreground underline underline-offset-2" onClick={onClick}>{t("질문을 입력칸에 다시 넣기", "Put the question back")}</button>;
}

function refusalText(error: unknown, ko: boolean): string {
  const raw = error instanceof ApiRequestError && Array.isArray(error.detail) ? error.detail.join(" ") : "";
  if (!ko) return raw || describeFailure(error, "en");
  if (/already applied/.test(raw)) return "이미 적용된 변경입니다.";
  if (/was dropped/.test(raw)) return "이미 버린 변경입니다.";
  return `이 변경을 적용하지 못했습니다. ${describeFailure(error, "ko")}`;
}
