"use client";

import { ChevronLeft, MoreHorizontal, Redo2, Save, Undo2 } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { TabStrip } from "@/components/frame/TabStrip";
import { useTrading } from "@/components/frame/trading";
import { useWorkbench } from "@/components/frame/workbench";
import { AI_PROVIDERS_CHANGED_EVENT } from "@/components/settings/AIProvidersPanel";
import { NameNotice } from "@/components/strategy/NameNotice";
import { RuleEditor } from "@/components/strategy/RuleEditor";
import { RunTab } from "@/components/strategy/RunTab";
import { SaveProblemAlert, UnsavedChangesDialog } from "@/components/strategy/SavePrompts";
import type { StrategyTabProps } from "@/components/strategy/strategy-tabs";
import { TestTab } from "@/components/strategy/TestTab";
import { useDraft } from "@/components/strategy/use-draft";
import { useEditorBridge } from "@/components/strategy/use-editor-bridge";
import { useRulePreview } from "@/components/strategy/use-rule-preview";
import { useRuleView } from "@/components/strategy/use-rule-view";
import { useLeaveWarning, useWorkflowDocument } from "@/components/strategy/use-workflow-document";
import { useEditorShortcuts, useWorkflowEditor } from "@/components/strategy/use-workflow-editor";
import { ConfirmDialog, Alert, Button, Input, Menu, Select, StateBadge } from "@/components/ui";
import { useCopy, useI18n } from "@/design-system/i18n";
import { describeFailure } from "@/lib/plain-error";
import { symbolText } from "@/lib/rule-text";
import { symbolCode } from "@/lib/symbols";
import { symbolsOf } from "@/lib/rule-outline";
import { stopTroubles } from "@/components/today/attention";
import { takeStrategyDraft, useStrategyDraft } from "@/lib/strategy-editor-bridge";
import { buildBlockCatalog } from "@/lib/workflow-blocks";
import { contentKey, revisionOf, type EditorDoc } from "@/lib/workflow-editor";
import { flowToWorkflowGraph } from "@/lib/workflow-graph";
import { ExecutionPolicySchema, type LlmModelsResponse, type NodeTypeDescriptor, type StrategySchedule, type WorkflowGraph } from "@/lib/workflow-schemas";

export const STRATEGY_TABS = ["rule", "test", "run"] as const;
export type StrategyTab = (typeof STRATEGY_TABS)[number];

interface StrategyEditorProps {
  graph: WorkflowGraph;
  /** The stored revision `graph` came from, or 0 for a new strategy. */
  revision: number;
  initialTab?: string;
  /** Takes over a whole strategy that another screen hands to a new one, as one undo step. */
  takesHandover?: boolean;
}

/** Without one of these the rule cannot trade, so there is nothing to count. */
const ORDERING = new Set(["order_intent", "rebalance_allocator", "universe_rank"]);

function graphOf(doc: EditorDoc): WorkflowGraph | null {
  try {
    return flowToWorkflowGraph(doc.meta, doc.nodes, doc.edges);
  } catch {
    return null;
  }
}

/** One strategy, three tabs: 규칙, 검증, 운용. All of them work on the same unsaved document. */
export function StrategyEditor({ graph: opened, revision, initialTab, takesHandover = false }: StrategyEditorProps) {
  const { client } = useTrading();
  const { setDockHeld } = useWorkbench();
  const { locale, messages } = useI18n();
  const ko = locale === "ko";
  const t = useCopy();
  const router = useRouter();
  const [tab, setTab] = useState<StrategyTab>(STRATEGY_TABS.find((id) => id === initialTab) ?? "rule");
  const [nodeTypes, setNodeTypes] = useState<NodeTypeDescriptor[]>([]);
  const [workflows, setWorkflows] = useState<WorkflowGraph[]>([]);
  const [schedules, setSchedules] = useState<StrategySchedule[]>([]);
  const [llmModels, setLlmModels] = useState<LlmModelsResponse | null>(null);
  const [readFailure, setReadFailure] = useState<string | null>(null);
  const [tools, setTools] = useState<HTMLDivElement | null>(null);
  const [deleting, setDeleting] = useState(false);

  const editor = useWorkflowEditor(opened, revision);
  const { doc, edit, selectNode, undo, redo } = editor;

  const refresh = useCallback(async () => {
    const [types, saved, plans] = await Promise.allSettled([client.listWorkflowNodeTypes(), client.listWorkflows(), client.listSchedules()]);
    if (types.status === "fulfilled") setNodeTypes(types.value);
    if (saved.status === "fulfilled") setWorkflows(saved.value);
    if (plans.status === "fulfilled") setSchedules(plans.value);
    const failed = [types, saved, plans].find((result) => result.status === "rejected");
    setReadFailure(failed?.status === "rejected" ? describeFailure(failed.reason) : null);
  }, [client]);
  const refreshModels = useCallback((fresh: boolean) => {
    // Without a list the model name can still be typed.
    client.listLlmModels(fresh).then(setLlmModels, () => undefined);
  }, [client]);
  useEffect(() => {
    void refresh();
    refreshModels(false);
    const onProviders = () => refreshModels(true);
    window.addEventListener(AI_PROVIDERS_CHANGED_EVENT, onProviders);
    return () => window.removeEventListener(AI_PROVIDERS_CHANGED_EVENT, onProviders);
  }, [refresh, refreshModels]);

  const file = useWorkflowDocument(client, editor, refresh);
  const saved = revisionOf(doc) > 0;
  const graph = useMemo(() => graphOf(doc), [doc]);
  const draft = useDraft(editor, graph, file.dirty || !saved);
  useLeaveWarning((file.dirty || !saved) && !draft.safe, t("저장하지 않은 변경이 있습니다. 이 화면을 떠날까요?", "You have unsaved changes. Leave this page?"));
  // A new strategy opens where the work starts, not at the top of the page.
  const screen = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!takesHandover) return;
    const find = (what: string) => screen.current?.querySelector<HTMLElement>(what);
    (find("[data-testid=no-entry] button") ?? find(".react-flow__node"))?.focus({ preventScroll: true });
  }, [takesHandover]);
  const handed = useStrategyDraft();
  const { replace } = editor;
  useEffect(() => {
    const next = takesHandover && handed ? takeStrategyDraft() : null;
    if (next) replace(next, 0);
  }, [handed, replace, takesHandover]);

  const catalog = useMemo(() => buildBlockCatalog(nodeTypes), [nodeTypes]);
  const offered = useMemo(() => [...catalog.values()].filter(({ type }) => !nodeTypes.length || nodeTypes.some((item) => item.type === type)), [catalog, nodeTypes]);
  const [counting, setCounting] = useState(true);
  const preview = useRulePreview(graph, counting && tab === "rule" && doc.nodes.some(({ data }) => ORDERING.has(data.nodeType)));
  const serverIssues = useMemo(() => file.problem?.kind === "rejected" ? file.problem.issues : undefined, [file.problem]);
  const view = useRuleView({ doc, catalog, preview: preview.state, serverIssues });
  const errors = view.issues.filter(({ severity }) => severity === "error");
  useEffect(() => setCounting(errors.length === 0), [errors.length]);
  const { proposal, closeProposal } = useEditorBridge(editor, graph, file.dirty || !saved, view);
  const proposedView = useRuleView({ doc: proposal?.doc ?? doc, catalog, changes: proposal?.changes });

  // The rule needs the height, so the dock waits at its bar on this tab.
  useEffect(() => {
    setDockHeld(tab === "rule");
    return () => setDockHeld(false);
  }, [setDockHeld, tab]);

  const path = `/strategies/${encodeURIComponent(doc.meta.id.trim())}`;
  const query = tab === "rule" ? "" : `?tab=${tab}`;
  useEffect(() => {
    // A new strategy gets its own address once it exists, without losing the undo history.
    if (saved || tab !== "rule" || window.location.search.includes("tab=")) {
      window.history.replaceState(null, "", `${saved ? path : window.location.pathname}${query}`);
    }
  }, [path, query, saved, tab]);

  const [blockedSave, setBlockedSave] = useState<string | null>(null);
  const key = contentKey(doc);
  const { save: store } = file;
  const save = useCallback(async (): Promise<boolean> => {
    const [first] = errors;
    if (first) {
      setBlockedSave(key);
      setTab("rule");
      if (first.nodeId) selectNode(first.nodeId);
      return false;
    }
    setBlockedSave(null);
    return store();
  }, [errors, key, selectNode, store]);
  useEditorShortcuts(!file.waiting && !proposal, { undo, redo, save: useCallback(() => void save(), [save]) });

  const changeMeta = (changes: Partial<EditorDoc["meta"]>) =>
    edit((current) => ({ ...current, meta: { ...current.meta, ...changes } }), { tag: Object.keys(changes).join() });

  const takenNames = useMemo(() => new Set(workflows.filter(({ id }) => id !== doc.meta.id.trim()).map(({ name }) => name)), [doc.meta.id, workflows]);
  const stockNames = useMemo(() => [...view.names.values(), ...symbolsOf(doc.nodes).map((symbol) => symbolText(symbol, view.names, ko))], [doc.nodes, ko, view.names]);
  const own = schedules.filter(({ workflow_id }) => saved && workflow_id === doc.meta.id.trim());
  const running = own.find(({ enabled }) => enabled);
  const symbols = symbolsOf(doc.nodes);
  const universe = symbols.length === 0 ? null : `${symbolText(symbols[0]!, view.names, ko)}${symbols.length > 1 ? t(` 외 ${symbols.length - 1}`, ` +${symbols.length - 1}`) : ""}`;
  const labels: Record<StrategyTab, string> = { rule: t("규칙", "Rule"), test: t("검증", "Test"), run: t("운용", "Run") };
  const tabProps: StrategyTabProps = {
    workflowId: doc.meta.id.trim(), graph, revision: revisionOf(doc), dirty: file.dirty || !saved, errorCount: errors.length, save, edit, refresh,
    showRule: (nodeId) => { setTab("rule"); if (nodeId) selectNode(nodeId); },
  };

  return (
    <div ref={screen} className="sl-strategy flex h-full min-h-0 flex-col">
      <header className="z-10 shrink-0 border-b border-border bg-surface">
        <div className="flex min-h-11 flex-wrap items-center gap-x-2 gap-y-1 px-2 py-1">
          <Link href="/strategies" aria-label={t("전략 목록", "All strategies")} className="grid size-7 shrink-0 place-items-center rounded-md text-muted-foreground hover:bg-surface-elevated">
            <ChevronLeft size={17} aria-hidden />
          </Link>
          <h1 className="min-w-24 max-w-md flex-1 basis-40">
            <span className="sr-only">{doc.meta.name}</span>
            <input aria-label={t("전략 이름", "Strategy name")} value={doc.meta.name} maxLength={128} onChange={({ target }) => changeMeta({ name: target.value })} readOnly={proposal !== null}
              className="h-8 w-full truncate rounded-md border border-transparent bg-transparent px-1.5 text-base font-semibold hover:border-border focus-visible:border-ring focus-visible:outline-none" />
          </h1>
          {universe && <span className="max-w-40 truncate text-xs text-muted-foreground max-[759px]:hidden" title={symbols.map((symbol) => symbolCode(symbol, locale)).join(", ")}>{universe}</span>}
          <span className="max-[759px]:hidden">{running
            ? <StateBadge tone={running.last_error || stopTroubles(running).length > 0 ? "problem" : "ok"}>{running.last_error ? t("마지막 실행 오류", "Last run failed") : stopTroubles(running).length > 0 ? t("매도 확인 필요", "Check sales") : t("모의 운용 중", "Running on paper")}</StateBadge>
            : <StateBadge tone="off">{own.length ? t("멈춤", "Paused") : t("운용 안 함", "Not running")}</StateBadge>}</span>
          <label className="flex items-center gap-1 text-xs text-muted-foreground"><span className="sr-only">{t("주문 권한", "Order permission")}</span>
            <Select className="h-7 w-auto pr-1 text-xs" value={doc.meta.execution_policy} disabled={proposal !== null} onChange={({ target }) => changeMeta({ execution_policy: ExecutionPolicySchema.parse(target.value) })}>
              {ExecutionPolicySchema.options.map((policy) => <option key={policy} value={policy}>{messages.autopilot.policies[policy]}</option>)}
            </Select>
          </label>
          <span className="ml-auto flex items-center gap-1">
            <span data-testid="save-state" role="status" className={file.dirty || !saved ? "mr-1 text-xs font-medium text-warning-text" : "mr-1 text-xs text-muted-foreground"}>
              {file.saving ? t("저장하는 중", "Saving") : file.dirty || !saved ? t("저장 안 됨", "Unsaved") : t("저장됨", "Saved")}
            </span>
            <Button size="sm" variant="ghost" className="w-7 px-0" aria-label={t("되돌리기", "Undo")} title={t("되돌리기 (⌘Z)", "Undo (⌘Z)")} disabled={!editor.canUndo || proposal !== null} onClick={undo}><Undo2 size={15} aria-hidden /></Button>
            <Button size="sm" variant="ghost" className="w-7 px-0" aria-label={t("다시 하기", "Redo")} title={t("다시 하기 (⌘⇧Z)", "Redo (⌘⇧Z)")} disabled={!editor.canRedo || proposal !== null} onClick={redo}><Redo2 size={15} aria-hidden /></Button>
            <Button size="sm" data-testid="save-workflow-btn" disabled={file.saving || proposal !== null || (saved && !file.dirty)} title={t("저장 (⌘S)", "Save (⌘S)")} onClick={() => void save()}><Save size={14} aria-hidden />{t("저장", "Save")}</Button>
            <Menu align="end" name={t("전략 정보와 삭제", "Details and delete")} label={<MoreHorizontal size={15} aria-hidden />} className="w-80 space-y-3">
              {(closeMenu) => <>
                <label className="block text-xs text-muted-foreground">{t("설명", "Description")}
                  <Input className="mt-1" value={doc.meta.description} maxLength={1000} onChange={({ target }) => changeMeta({ description: target.value })} />
                </label>
                <label className="block text-xs text-muted-foreground">{t("전략 ID (저장할 때 쓰는 이름)", "Strategy ID (used when saving)")}
                  <Input className="mt-1" value={doc.meta.id} maxLength={64} onChange={({ target }) => changeMeta({ id: target.value })} />
                </label>
                <div className="flex justify-between">
                  <Button size="sm" variant="outline" disabled={!graph || file.saving} onClick={() => { closeMenu(); void file.saveCopy(workflows.map(({ id }) => id), t("(사본)", "(copy)")); }}>{t("사본으로 저장", "Save as a copy")}</Button>
                  <Button size="sm" variant="outline" disabled={!saved} onClick={() => { closeMenu(); setDeleting(true); }}>{t("전략 삭제", "Delete strategy")}</Button>
                </div>
              </>}
            </Menu>
          </span>
        </div>
        <div className="flex h-9 items-stretch gap-3 px-1 max-[759px]:h-11">
          <TabStrip idPrefix="strategy" label={t("전략 화면", "Strategy views")} tabs={STRATEGY_TABS.map((id) => ({ id, label: labels[id] }))} active={tab} onSelect={setTab} />
          <div ref={setTools} hidden={tab !== "rule"} className="flex min-w-0 flex-1 items-center gap-1" />
        </div>
      </header>
      {!proposal && <NameNotice doc={doc} graph={graph} stocks={stockNames} taken={takenNames} onChange={changeMeta} />}
      {file.renamed && (
        <p role="status" className="shrink-0 border-b border-border bg-surface-elevated px-3 py-1 text-xs">{t(`같은 이름이 있어 ‘${file.renamed}’로 저장했습니다.`, `The name was taken, so it was saved as “${file.renamed}”.`)}</p>
      )}
      {draft.restored && (
        <div role="status" data-testid="draft-restored" className="flex shrink-0 flex-wrap items-center gap-2 border-b border-border bg-surface-elevated px-3 py-1 text-xs">
          <span>{t(`저장하지 않은 편집을 되살렸습니다 (${new Date(draft.restored.at).toLocaleString("ko-KR", { dateStyle: "short", timeStyle: "short" })}).`, `Your unsaved edits are back (${new Date(draft.restored.at).toLocaleString("en-US", { dateStyle: "short", timeStyle: "short" })}).`)}
            {draft.restored.outdated && ` ${t("그 뒤 이 전략이 다른 곳에서 저장되었습니다. 저장할 때 어느 쪽을 남길지 묻습니다.", "The strategy was saved elsewhere since. Saving will ask which one to keep.")}`}</span>
          <Button size="sm" variant="outline" onClick={draft.discardRestored}>{t("저장된 버전으로", "Use the saved version")}</Button>
        </div>
      )}
      {(readFailure || file.problem || blockedSave === key) && (
        <div className="shrink-0 space-y-2 border-b border-border bg-surface p-2">
          {readFailure && <Alert role="alert" tone="error" className="flex items-center gap-2 py-1 text-xs">{t("블록 목록이나 일정을 읽지 못했습니다. 편집은 계속할 수 있습니다.", "Could not read the block list or schedules. You can keep editing.")} ({readFailure})
            <button type="button" className="ml-auto shrink-0 underline underline-offset-2" onClick={() => void refresh()}>{t("다시 시도", "Retry")}</button></Alert>}
          {file.problem && <SaveProblemAlert problem={file.problem} name={doc.meta.name} busy={file.saving} onSelect={(id) => { setTab("rule"); selectNode(id); }}
            onOpenTheirs={() => void file.openSaved(doc.meta.id.trim())} onSaveCopy={() => void file.saveCopy(workflows.map(({ id }) => id), t("(사본)", "(copy)"))} onOverwrite={() => void file.overwrite()} />}
          {blockedSave === key && errors.length > 0 && <Alert role="alert" tone="error" className="py-1 text-xs">{t(`고칠 점이 ${errors.length}개 있어 저장하지 않았습니다. 규칙에 표시했습니다.`, `Not saved: ${errors.length} to fix. They are marked in the rule.`)}</Alert>}
        </div>
      )}
      {STRATEGY_TABS.map((id) => (
        <div key={id} role="tabpanel" id={`strategy-panel-${id}`} aria-labelledby={`strategy-tab-${id}`} hidden={tab !== id} className={id === "rule" ? "min-h-0 flex-1" : "min-h-0 flex-1 overflow-auto"}>
          {id === "rule" ? (
            <RuleEditor tools={tools} editor={editor} view={proposal ? proposedView : view} preview={preview} offered={offered} llmModels={llmModels} onRefreshModels={() => refreshModels(true)}
              proposed={proposal !== null} onCloseProposal={closeProposal} active={tab === "rule"} />
          ) : tab !== id ? null : id === "test" ? <TestTab {...tabProps} /> : <RunTab {...tabProps} />}
        </div>
      ))}
      <UnsavedChangesDialog open={file.waiting} saving={file.saving} onSettle={file.settle} onSave={() => void save().then((stored) => file.settle(stored))} />
      <ConfirmDialog open={deleting} onOpenChange={setDeleting} title={t(`‘${doc.meta.name}’ 전략을 삭제할까요?`, `Delete “${doc.meta.name}”?`)} confirmLabel={t("삭제", "Delete")}
        description={t("저장한 규칙이 사라지고 되돌릴 수 없습니다. 이미 낸 주문과 보유 종목은 그대로입니다. 운용 중이면 먼저 멈춰야 합니다.", "The saved rule is gone for good. Orders and holdings stay. A running strategy has to be paused first.")}
        onConfirm={async () => {
          await client.deleteWorkflow(doc.meta.id.trim());
          file.markClean();
          router.push("/strategies");
        }} />
    </div>
  );
}
