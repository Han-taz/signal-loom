"use client";

import type { NodeChangeset } from "@xyflow/react";
import { useCallback, useEffect, useMemo, useReducer } from "react";

import { contentKey, docFromGraph, revisionOf, type EditorDoc } from "@/lib/workflow-editor";
import type { StrategyFlowNode } from "@/lib/workflow-graph";
import type { WorkflowGraph } from "@/lib/workflow-schemas";

const HISTORY_LIMIT = 100;
const TYPING_PAUSE_MS = 1_000;

interface Snapshot extends EditorDoc {
  /** Changes when the whole picture is replaced, so the canvas remounts and refits. */
  readonly view: number;
}

interface EditorState {
  readonly past: readonly Snapshot[];
  readonly present: Snapshot;
  readonly future: readonly Snapshot[];
  readonly selectedId: string | null;
  readonly views: number;
  readonly dragging: boolean;
  /** The last edit, kept while following keystrokes in the same field should join it. */
  readonly burst: { readonly tag: string; readonly at: number } | null;
}

export interface EditOptions {
  /** Consecutive edits with the same tag become one undo step. */
  tag?: string;
  select?: string | null;
  /** Refit the canvas after a change that moves everything. */
  refit?: boolean;
}

type Action =
  | { kind: "edit"; change: (doc: EditorDoc) => EditorDoc; options: EditOptions; at: number }
  | { kind: "nodes"; changes: NodeChangeset<StrategyFlowNode>; at: number }
  | { kind: "select"; id: string | null }
  | { kind: "stored"; id: string; from: number | null; to: number }
  | { kind: "undo" }
  | { kind: "redo" };

function push(state: EditorState, present: Snapshot): EditorState {
  return { ...state, past: [...state.past, state.present].slice(-HISTORY_LIMIT), present, future: [] };
}

function select(state: EditorState, id: string | null): EditorState {
  const selectedId = state.present.nodes.some((node) => node.id === id) ? id : null;
  const nodes = state.present.nodes.map((node) =>
    Boolean(node.selected) === (node.id === selectedId) ? node : { ...node, selected: node.id === selectedId });
  return { ...state, selectedId, present: { ...state.present, nodes } };
}

/** Brings back a snapshot without the canvas flicker of losing measured sizes. */
function restore(state: EditorState, snapshot: Snapshot): EditorState {
  const measured = new Map(state.present.nodes.map((node) => [node.id, node.measured]));
  const nodes = snapshot.nodes.map((node) => ({ ...node, measured: measured.get(node.id) ?? node.measured }));
  return select({ ...state, present: { ...snapshot, nodes }, dragging: false, burst: null }, state.selectedId);
}

/** Keeps the settings form on the block the canvas shows as selected. */
function selectionAfter(state: EditorState, changes: NodeChangeset<StrategyFlowNode>): string | null {
  const selections = changes.getByType("select");
  const added = selections.filter(({ selected }) => selected).at(-1);
  if (added) return added.id;
  return selections.some(({ id }) => id === state.selectedId) ? null : state.selectedId;
}

function changeNodes(state: EditorState, changes: NodeChangeset<StrategyFlowNode>, at: number): EditorState {
  const nodes = changes.applyTo([...state.present.nodes]);
  const present = { ...state.present, nodes };
  const moves = changes.getByType("position");
  const moved = moves.some(({ id, position }) => {
    const before = state.present.nodes.find((node) => node.id === id)?.position;
    return position && before && (position.x !== before.x || position.y !== before.y);
  });
  const dragging = moves.length ? moves.some((change) => change.dragging) : state.dragging;
  const selectedId = selectionAfter(state, changes);
  if (!moved) return { ...state, present, dragging, selectedId };
  const joins = state.dragging || (state.burst?.tag === "move" && at - state.burst.at < TYPING_PAUSE_MS);
  const next = joins ? { ...state, present, future: [] } : push(state, present);
  // Arrow keys send single moves; a finished drag must not absorb the next one.
  return { ...next, dragging, selectedId, burst: state.dragging || dragging ? null : { tag: "move", at } };
}

function reduce(state: EditorState, action: Action): EditorState {
  switch (action.kind) {
    case "edit": {
      const { change, options: { tag, select: selection, refit }, at } = action;
      const changed = change(state.present);
      if (contentKey(changed) === contentKey(state.present) && !refit) {
        return selection === undefined ? state : select(state, selection);
      }
      const views = refit ? state.views + 1 : state.views;
      const present = { ...changed, view: refit ? views : state.present.view };
      const joins = tag !== undefined && state.burst?.tag === tag && at - state.burst.at < TYPING_PAUSE_MS;
      const next = joins ? { ...state, present, future: [] } : push(state, present);
      return select(
        { ...next, views, dragging: false, burst: tag === undefined ? null : { tag, at } },
        selection === undefined ? state.selectedId : selection,
      );
    }
    case "nodes":
      return changeNodes(state, action.changes, action.at);
    case "select":
      return select(state, action.id);
    case "stored": {
      const { id, from, to } = action;
      // Undo steps built on the same version stay saveable; copies opened from another version do not.
      const mark = (snapshot: Snapshot): Snapshot => snapshot.meta.id.trim() === id && (from === null || revisionOf(snapshot) === from)
        ? { ...snapshot, stored: { id, revision: to } } : snapshot;
      return { ...state, past: state.past.map(mark), present: mark(state.present), future: state.future.map(mark) };
    }
    case "undo": {
      const previous = state.past.at(-1);
      if (!previous) return state;
      return restore({ ...state, past: state.past.slice(0, -1), future: [state.present, ...state.future] }, previous);
    }
    case "redo": {
      const [following, ...future] = state.future;
      if (!following) return state;
      return restore({ ...state, past: [...state.past, state.present], future }, following);
    }
  }
}

function initialState(graph: WorkflowGraph): EditorState {
  const doc = docFromGraph(graph);
  return select({
    past: [], present: { ...doc, view: 0 }, future: [], selectedId: null, views: 0, dragging: false, burst: null,
  }, doc.nodes[0]?.id ?? null);
}

export function useWorkflowEditor(initialGraph: WorkflowGraph) {
  const [state, dispatch] = useReducer(reduce, initialGraph, initialState);

  const edit = useCallback((change: (doc: EditorDoc) => EditorDoc, options: EditOptions = {}) => {
    dispatch({ kind: "edit", change, options, at: Date.now() });
  }, []);
  /**
   * Replaces the whole strategy. Undo brings the previous one back. Give `revision` when the
   * graph was opened; without it the graph counts as an edit of the strategy on screen.
   */
  const replace = useCallback((graph: WorkflowGraph, revision?: number) => {
    edit((current) => ({
      ...docFromGraph(graph),
      stored: revision === undefined ? current.stored : { id: graph.id, revision },
    }), { select: graph.nodes[0]?.id ?? null, refit: true });
  }, [edit]);
  /** Records that revision `from` (null for any) of a workflow is now stored as revision `to`. */
  const markStored = useCallback((id: string, from: number | null, to: number) => dispatch({ kind: "stored", id, from, to }), []);
  const onNodesChange = useCallback((changes: NodeChangeset<StrategyFlowNode>) => {
    dispatch({ kind: "nodes", changes, at: Date.now() });
  }, []);
  const selectNode = useCallback((id: string | null) => dispatch({ kind: "select", id }), []);
  const undo = useCallback(() => dispatch({ kind: "undo" }), []);
  const redo = useCallback(() => dispatch({ kind: "redo" }), []);

  return useMemo(() => ({
    doc: state.present,
    view: state.present.view,
    selectedId: state.selectedId,
    canUndo: state.past.length > 0,
    canRedo: state.future.length > 0,
    edit, replace, markStored, onNodesChange, selectNode, undo, redo,
  }), [state, edit, replace, markStored, onNodesChange, selectNode, undo, redo]);
}

export type WorkflowEditor = ReturnType<typeof useWorkflowEditor>;

const TEXT_INPUTS = new Set(["text", "number", "search", "email", "url", "tel", "password"]);

/** Text fields keep the browser's own undo. */
function isTyping(target: EventTarget | null): boolean {
  if (target instanceof HTMLInputElement) return TEXT_INPUTS.has(target.type);
  return target instanceof HTMLTextAreaElement || (target instanceof HTMLElement && target.isContentEditable);
}

export function useEditorShortcuts(
  enabled: boolean,
  { undo, redo, duplicate }: { undo: () => void; redo: () => void; duplicate: () => void },
) {
  useEffect(() => {
    if (!enabled) return;
    function onKeyDown(event: KeyboardEvent) {
      if (!(event.metaKey || event.ctrlKey) || event.altKey || isTyping(event.target)) return;
      const key = event.key.toLowerCase();
      const run = key === "z" ? (event.shiftKey ? redo : undo)
        : key === "y" && !event.shiftKey ? redo
          : key === "d" && !event.shiftKey ? duplicate : null;
      if (!run) return;
      event.preventDefault();
      run();
    }
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [enabled, undo, redo, duplicate]);
}
