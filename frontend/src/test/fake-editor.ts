import {
  attachStrategyEditor, publishOpenStrategy, type BridgeResult, type StrategyProposal,
} from "@/lib/strategy-editor-bridge";
import type { WorkflowGraph } from "@/lib/workflow-schemas";

/** The smallest editor that keeps the promises of `strategy-editor-bridge.ts`: one key per content, one undo step per apply. */
export function openFakeEditor(first: WorkflowGraph, selectedNode: string | null = null) {
  let past: WorkflowGraph[] = [];
  let graph = first;
  let previewId: string | null = null;
  const shown: { preview: WorkflowGraph | null } = { preview: null };
  const keyOf = (item: WorkflowGraph) => JSON.stringify(item);
  function publish() {
    if (previewId === null) shown.preview = null;
    const node = graph.nodes.find(({ id }) => id === selectedNode);
    publishOpenStrategy({
      workflowId: graph.id, name: graph.name, graph, key: keyOf(graph), revision: 1, dirty: past.length > 0, previewId,
      selection: node ? { nodeId: node.id, label: { ko: "손절·익절 가드", en: "Guard" } } : null,
    });
  }
  function check({ graph: next, baseKey }: StrategyProposal): BridgeResult | null {
    if (next.id !== graph.id) return { ok: false, reason: "other_strategy", message: { ko: "다른 전략입니다.", en: "Another strategy." } };
    if (baseKey !== keyOf(graph)) return { ok: false, reason: "canvas_changed", message: { ko: "그사이 전략이 바뀌었습니다.", en: "The canvas changed." } };
    return null;
  }
  function put(next: WorkflowGraph) {
    past = [...past, graph];
    graph = next;
    previewId = null;
    publish();
  }
  const detach = attachStrategyEditor({
    preview(proposal) {
      const refused = check(proposal);
      if (refused) return refused;
      previewId = proposal.id;
      shown.preview = proposal.graph;
      publish();
      return { ok: true, key: keyOf(graph) };
    },
    clearPreview() { previewId = null; publish(); },
    apply(proposal) {
      const refused = check(proposal);
      if (refused) return refused;
      put(proposal.graph);
      return { ok: true, key: keyOf(graph) };
    },
    selectNode() {},
  });
  publish();
  return {
    detach,
    canvas: () => graph,
    preview: () => shown.preview,
    /** What the user does in the editor, not the agent. */
    edit: (change: Partial<WorkflowGraph>) => put({ ...graph, ...change }),
    undo() {
      const previous = past.at(-1);
      if (!previous) return;
      past = past.slice(0, -1);
      graph = previous;
      previewId = null;
      publish();
    },
  };
}
