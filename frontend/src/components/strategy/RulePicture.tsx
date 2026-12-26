"use client";

import { useMemo, useState, type ReactNode } from "react";

import { FaceSwitch, type Face } from "@/components/strategy/FaceSwitch";
import type { GraphActions } from "@/components/strategy/RuleBlock";
import { RuleGraph } from "@/components/strategy/RuleGraph";
import { RuleOutline } from "@/components/strategy/RuleOutline";
import { useRulePreview } from "@/components/strategy/use-rule-preview";
import { useRuleView } from "@/components/strategy/use-rule-view";
import { openDoc } from "@/lib/rule-layout";
import { BUILTIN_BLOCKS } from "@/lib/workflow-blocks";
import type { WorkflowGraph } from "@/lib/workflow-schemas";

const nothing = () => undefined;
const READ_ONLY: GraphActions = {
  catalog: BUILTIN_BLOCKS, readOnly: true, onChange: nothing, onSelect: nothing, onSettings: nothing, onAddAfter: nothing, onConnectFrom: nothing,
  onDuplicate: nothing, onRemove: nothing, onKeepWhenFalse: nothing, onAddEntry: nothing, onSell: nothing, canFollow: () => false, refusal: () => null,
};

/** A strategy to look at: the same graph and sentences as the editor, without the editing. */
export function RulePicture({ graph, initialFace, action }: { graph: WorkflowGraph; initialFace: Face; action: ReactNode }) {
  const doc = useMemo(() => openDoc(graph), [graph]);
  const preview = useRulePreview(graph, true);
  const view = useRuleView({ doc, catalog: BUILTIN_BLOCKS, preview: preview.state });
  const [face, setFace] = useState<Face>(initialFace);
  const [selected, setSelected] = useState<readonly string[]>([]);
  return (
    <div className="sl-strategy flex h-full min-h-0 flex-col">
      <div className="flex min-h-11 shrink-0 items-center gap-2 border-b border-border bg-surface px-3">
        <h2 className="min-w-0 flex-1 truncate text-sm font-semibold" title={graph.name}>{graph.name}</h2>
        <span className="sl-rule-switch"><FaceSwitch face={face} onChange={setFace} /></span>
        {action}
      </div>
      <div className="sl-rule-tab" data-face={face}>
        <div className="sl-rule-body">
          <div className="sl-rule-graph-pane"><RuleGraph view={view} actions={READ_ONLY} selectedIds={selected} onSelect={setSelected} viewKey={graph.id} /></div>
          <div className="sl-rule-outline-pane"><RuleOutline view={view} selectedIds={selected} onSelect={(id) => setSelected([id])} /></div>
        </div>
      </div>
    </div>
  );
}
