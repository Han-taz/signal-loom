"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { blockLabel, compareDocs, type ComparedDoc, type RuleView } from "@/components/strategy/use-rule-view";
import type { WorkflowEditor } from "@/components/strategy/use-workflow-editor";
import { attachStrategyEditor, publishOpenStrategy, type BridgeResult, type StrategyProposal } from "@/lib/strategy-editor-bridge";
import { openDoc } from "@/lib/rule-layout";
import { contentKey, revisionOf } from "@/lib/workflow-editor";
import { WorkflowGraphSchema, type ExecutionPolicy, type WorkflowGraph } from "@/lib/workflow-schemas";

const RANK: Readonly<Record<ExecutionPolicy, number>> = { DRY_RUN: 0, APPROVAL_REQUIRED: 1, AUTO: 2 };

export interface ShownProposal extends ComparedDoc { readonly id: string; readonly key: string }

/** Lets the agent pane read the strategy, preview a proposal on it, and apply one as a single undo step. */
export function useEditorBridge(editor: WorkflowEditor, graph: WorkflowGraph | null, dirty: boolean, view: RuleView) {
  const { doc, replace, selectNode, selectedId } = editor;
  const key = useMemo(() => contentKey(doc), [doc]);
  const [shown, setShown] = useState<ShownProposal | null>(null);
  // Any change to the strategy makes a proposal for the old one meaningless.
  const proposal = shown?.key === key ? shown : null;
  const close = useCallback(() => setShown(null), []);

  const now = useRef({ doc, key });
  now.current = { doc, key };
  const refusalOf = useCallback(({ graph: next, baseKey }: StrategyProposal): BridgeResult | null => {
    const { doc: current, key: currentKey } = now.current;
    if (next.id !== current.meta.id.trim()) {
      return { ok: false, reason: "other_strategy", message: { ko: "다른 전략의 제안입니다. 그 전략을 먼저 여세요.", en: "This proposal is for another strategy. Open that one first." } };
    }
    if (baseKey !== currentKey) {
      return { ok: false, reason: "canvas_changed", message: { ko: "제안을 받은 뒤 규칙이 바뀌었습니다. 다시 요청하세요.", en: "The rule changed after this proposal. Ask again." } };
    }
    if (RANK[next.execution_policy] > RANK[current.meta.execution_policy]) {
      return { ok: false, reason: "raises_permission", message: { ko: "AI는 주문 권한을 올릴 수 없습니다. 권한은 직접 바꾸세요.", en: "AI cannot raise the order permission. Change it yourself." } };
    }
    return null;
  }, []);

  useEffect(() => attachStrategyEditor({
    preview(next) {
      const refused = refusalOf(next);
      if (refused) return refused;
      const { doc: current, key: currentKey } = now.current;
      setShown({ id: next.id, key: currentKey, ...compareDocs(current, openDoc(WorkflowGraphSchema.parse(next.graph))) });
      return { ok: true, key: currentKey };
    },
    clearPreview: close,
    apply(next) {
      const refused = refusalOf(next);
      if (refused) return refused;
      const parsed = WorkflowGraphSchema.parse(next.graph);
      setShown(null);
      replace(parsed);
      return { ok: true, key: contentKey(openDoc(parsed)) };
    },
    selectNode,
  }), [close, refusalOf, replace, selectNode]);

  const label = selectedId === null ? null : blockLabel(view.blocks.get(selectedId), selectedId);
  const revision = revisionOf(doc);
  const previewId = proposal?.id ?? null;
  const { id, name } = doc.meta;
  useEffect(() => {
    publishOpenStrategy({
      workflowId: id.trim(), name, graph, key, revision, dirty, previewId,
      selection: selectedId === null || label === null ? null : { nodeId: selectedId, label: { ko: label, en: label } },
    });
  }, [dirty, graph, id, key, label, name, previewId, revision, selectedId]);

  return { proposal, closeProposal: close };
}
