"use client";

import {
  Background,
  Controls,
  MiniMap,
  Panel,
  ReactFlow,
  type Connection,
  type EdgeChangeset,
  type FinalConnectionState,
  type NodeTypes,
  type ReactFlowInstance,
} from "@xyflow/react";
import { useEffect, useMemo, useRef, useState } from "react";

import { CanvasContext, StrategyNodeCard, type CanvasContextValue } from "@/components/studio/StrategyNodeCard";
import type { WorkflowEditor } from "@/components/studio/use-workflow-editor";
import { Alert } from "@/components/ui";
import { useI18n } from "@/design-system/i18n";
import { localized, type LocalizedText } from "@/lib/workflow-blocks";
import type { StrategyFlowNode } from "@/lib/workflow-graph";
import {
  canvasEdges,
  connect,
  connectionProblem,
  removalProblem,
  removeCanvasEdges,
  removeNodes,
  type CanvasEdge,
  type Link,
} from "@/lib/workflow-editor";

const NODE_TYPES: NodeTypes = { strategyNode: StrategyNodeCard };
const DELETE_KEYS = ["Backspace", "Delete"];
const FIT = { padding: "6%", maxZoom: 1.15 } as const;
// A whole strategy is illegible at phone width, so a phone opens on its first blocks.
const leftmost = (nodes: readonly StrategyFlowNode[]) => [...nodes].sort((a, b) => a.position.x - b.position.x).slice(0, 2);

interface WorkflowCanvasProps extends CanvasContextValue {
  editor: WorkflowEditor;
  onNodeOpen: () => void;
}

function linkFrom({ source, target, targetHandle }: Connection | CanvasEdge): Link {
  return { source, target, port: targetHandle ?? "" };
}

export function WorkflowCanvas({ editor, onNodeOpen, catalog, issues, onAddAfter, canAddAfter }: WorkflowCanvasProps) {
  const { locale } = useI18n();
  const { doc, view, edit, onNodesChange, selectNode } = editor;
  const [selectedEdges, setSelectedEdges] = useState<ReadonlySet<string>>(new Set());
  const [refusal, setRefusal] = useState<LocalizedText | null>(null);
  const context = useMemo(
    () => ({ catalog, issues, onAddAfter, canAddAfter }),
    [catalog, issues, onAddAfter, canAddAfter],
  );
  const flow = useRef<ReactFlowInstance<StrategyFlowNode, CanvasEdge> | null>(null);
  const count = doc.nodes.length;
  const shown = useRef(count);
  useEffect(() => {
    // A block can land outside the visible area, so bring everything into view.
    if (count > shown.current) void flow.current?.fitView({ ...FIT, duration: 250 });
    shown.current = count;
  }, [count]);
  const nodes = useMemo(() => [...doc.nodes], [doc.nodes]);
  const edges = useMemo(
    (): CanvasEdge[] => canvasEdges(doc, catalog).map((edge) => ({ ...edge, selected: selectedEdges.has(edge.id) })),
    [doc, catalog, selectedEdges],
  );

  function onEdgesChange(changes: EdgeChangeset<CanvasEdge>) {
    const selections = changes.getByType("select");
    if (!selections.length) return;
    setSelectedEdges((previous) => {
      const next = new Set(previous);
      for (const { id, selected } of selections) {
        if (selected) next.add(id);
        else next.delete(id);
      }
      return next;
    });
  }

  function onConnectEnd(_event: MouseEvent | TouchEvent, state: FinalConnectionState) {
    const { fromHandle, toHandle, isValid } = state;
    if (isValid !== false || !fromHandle || !toHandle) return;
    const [from, to] = fromHandle.type === "source" ? [fromHandle, toHandle] : [toHandle, fromHandle];
    if (from.type !== "source" || to.type !== "target") return;
    setRefusal(connectionProblem(doc, catalog, { source: from.nodeId, target: to.nodeId, port: to.id ?? "" }));
  }

  return (
    <CanvasContext.Provider value={context}>
      <div data-testid="strategy-flow-canvas" className="sl-flow-surface w-full overflow-hidden rounded-lg bg-canvas">
        <ReactFlow key={view} nodes={nodes} edges={edges} nodeTypes={NODE_TYPES}
          onNodesChange={onNodesChange} onEdgesChange={onEdgesChange}
          isValidConnection={(connection) => !connectionProblem(doc, catalog, linkFrom(connection))}
          onConnectStart={() => setRefusal(null)}
          onConnect={(connection) => edit((current) => connect(current, catalog, linkFrom(connection)))}
          onConnectEnd={onConnectEnd}
          deleteKeyCode={DELETE_KEYS}
          // The editor deletes instead, so references and lines change in one undoable step.
          onBeforeDelete={async (removed) => {
            const ids = removed.nodes.map(({ id }) => id);
            const lines = removed.edges.filter(({ id, source, target }) =>
              selectedEdges.has(id) && !ids.includes(source) && !ids.includes(target));
            const problem = removalProblem(removeCanvasEdges(doc, catalog, lines), catalog, ids);
            setRefusal(problem);
            if (!problem) edit((current) => removeNodes(removeCanvasEdges(current, catalog, lines), catalog, ids));
            return false;
          }}
          onNodeClick={(_, node) => { selectNode(node.id); onNodeOpen(); }}
          connectionRadius={32}
          onInit={(instance) => { flow.current = instance; }}
          minZoom={0.2} fitView
          fitViewOptions={window.innerWidth < 640 ? { ...FIT, nodes: leftmost(nodes) } : FIT}>
          {/* Inside the canvas, so a refused drag never shifts the page under the pointer. */}
          {refusal && <Panel position="top-center" className="max-w-[80%]">
            <Alert role="status" tone="warning" data-testid="connection-refused">{localized(refusal, locale === "ko")}</Alert>
          </Panel>}
          <Background gap={18} size={1} />
          <Controls />
          <MiniMap pannable zoomable />
        </ReactFlow>
      </div>
    </CanvasContext.Provider>
  );
}
