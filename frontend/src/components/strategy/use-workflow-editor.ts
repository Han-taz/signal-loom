"use client";

import { useCallback, useEffect, useMemo, useReducer } from "react";

import { openDoc } from "@/lib/rule-layout";
import { contentKey, revisionOf, type EditorDoc } from "@/lib/workflow-editor";
import type { WorkflowGraph } from "@/lib/workflow-schemas";

const HISTORY_LIMIT = 100;
const TYPING_PAUSE_MS = 1_000;

interface Snapshot extends EditorDoc {
  /** Changes when another picture is shown, so the graph goes back to its start. */
  readonly view: number;
}

interface EditorState {
  readonly past: readonly Snapshot[];
  readonly present: Snapshot;
  readonly future: readonly Snapshot[];
  readonly selectedIds: readonly string[];
  readonly views: number;
  /** The last edit, kept while following keystrokes in the same field should join it. */
  readonly burst: { readonly tag: string; readonly at: number } | null;
}

export interface EditOptions {
  /** Consecutive edits with the same tag become one undo step. */
  tag?: string;
  select?: string | readonly string[] | null;
  /** Go back to the start of the graph after a change that moves everything. */
  refit?: boolean;
}

type Action =
  | { kind: "edit"; change: (doc: EditorDoc) => EditorDoc; options: EditOptions; at: number }
  | { kind: "select"; ids: readonly string[] }
  | { kind: "stored"; id: string; from: number | null; to: number }
  | { kind: "undo" }
  | { kind: "redo" };

function push(state: EditorState, present: Snapshot): EditorState {
  return { ...state, past: [...state.past, state.present].slice(-HISTORY_LIMIT), present, future: [] };
}

function select(state: EditorState, ids: readonly string[]): EditorState {
  const selectedIds = ids.filter((id) => state.present.nodes.some((node) => node.id === id));
  return selectedIds.join("\n") === state.selectedIds.join("\n") ? state : { ...state, selectedIds };
}

function reduce(state: EditorState, action: Action): EditorState {
  switch (action.kind) {
    case "edit": {
      const { change, options: { tag, select: selection, refit }, at } = action;
      const changed = change(state.present);
      const wanted = selection === undefined ? state.selectedIds : typeof selection === "string" ? [selection] : selection ?? [];
      if (contentKey(changed) === contentKey(state.present) && changed.arranged === state.present.arranged && !refit) return select(state, wanted);
      const views = refit ? state.views + 1 : state.views;
      const present = { ...changed, view: refit ? views : state.present.view };
      const joins = tag !== undefined && state.burst?.tag === tag && at - state.burst.at < TYPING_PAUSE_MS;
      const next = joins ? { ...state, present, future: [] } : push(state, present);
      return select({ ...next, views, burst: tag === undefined ? null : { tag, at } }, wanted);
    }
    case "select":
      return select(state, action.ids);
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
      return select({ ...state, past: state.past.slice(0, -1), present: previous, future: [state.present, ...state.future], burst: null }, state.selectedIds);
    }
    case "redo": {
      const [following, ...future] = state.future;
      if (!following) return state;
      return select({ ...state, past: [...state.past, state.present], present: following, future, burst: null }, state.selectedIds);
    }
  }
}

interface Opening { readonly graph: WorkflowGraph; readonly revision: number }

function initialState({ graph, revision }: Opening): EditorState {
  const stored = revision > 0 ? { id: graph.id, revision } : undefined;
  return { past: [], present: { ...openDoc(graph), stored, view: 0 }, future: [], selectedIds: [], views: 0, burst: null };
}

/** `revision` is the stored one that `graph` came from, or 0 for a strategy that was never saved. */
export function useWorkflowEditor(graph: WorkflowGraph, revision = 0) {
  const [state, dispatch] = useReducer(reduce, { graph, revision }, initialState);

  const edit = useCallback((change: (doc: EditorDoc) => EditorDoc, options: EditOptions = {}) => {
    dispatch({ kind: "edit", change, options, at: Date.now() });
  }, []);
  /**
   * Replaces the whole strategy. Undo brings the previous one back. Give `revision` when the
   * graph was opened; without it the graph counts as an edit of the strategy on screen.
   */
  const replace = useCallback((graph: WorkflowGraph, revision?: number) => {
    edit((current) => {
      const opened = openDoc(graph);
      if (revision !== undefined) return { ...opened, stored: { id: graph.id, revision } };
      // A placement the user made survives an edit that brings no new block.
      const known = new Set(current.nodes.map(({ id }) => id));
      const arranged = current.arranged === true && graph.nodes.every(({ id }) => known.has(id));
      return { ...opened, arranged, stored: current.stored };
    }, revision === undefined ? {} : { select: null, refit: true });
  }, [edit]);
  /** Records that revision `from` (null for any) of a workflow is now stored as revision `to`. */
  const markStored = useCallback((id: string, from: number | null, to: number) => dispatch({ kind: "stored", id, from, to }), []);
  const selectNodes = useCallback((ids: readonly string[]) => dispatch({ kind: "select", ids }), []);
  const selectNode = useCallback((id: string | null) => dispatch({ kind: "select", ids: id === null ? [] : [id] }), []);
  const undo = useCallback(() => dispatch({ kind: "undo" }), []);
  const redo = useCallback(() => dispatch({ kind: "redo" }), []);

  return useMemo(() => ({
    doc: state.present,
    view: state.present.view,
    selectedIds: state.selectedIds,
    selectedId: state.selectedIds.at(-1) ?? null,
    canUndo: state.past.length > 0,
    canRedo: state.future.length > 0,
    edit, replace, markStored, selectNode, selectNodes, undo, redo,
  }), [state, edit, replace, markStored, selectNode, selectNodes, undo, redo]);
}

export type WorkflowEditor = ReturnType<typeof useWorkflowEditor>;

const TEXT_INPUTS = new Set(["text", "number", "search", "email", "url", "tel", "password"]);

/** Text fields keep the browser's own undo, copy and delete. */
export function isTyping(target: EventTarget | null): boolean {
  if (target instanceof HTMLInputElement) return TEXT_INPUTS.has(target.type);
  return target instanceof HTMLTextAreaElement || target instanceof HTMLSelectElement || (target instanceof HTMLElement && target.isContentEditable);
}

export function useEditorShortcuts(
  enabled: boolean,
  { undo, redo, save }: { undo: () => void; redo: () => void; save: () => void },
) {
  useEffect(() => {
    if (!enabled) return;
    function onKeyDown(event: KeyboardEvent) {
      if (!(event.metaKey || event.ctrlKey) || event.altKey) return;
      const key = event.key.toLowerCase();
      const run = key === "s" && !event.shiftKey ? save
        : isTyping(event.target) ? null
          : key === "z" ? (event.shiftKey ? redo : undo)
            : key === "y" && !event.shiftKey ? redo : null;
      if (!run) return;
      event.preventDefault();
      run();
    }
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [enabled, undo, redo, save]);
}
