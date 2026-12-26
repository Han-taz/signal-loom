/**
 * The only way for code outside the rule editor to read the open strategy, show a proposed
 * version of it on the graph and the outline, and put one on the canvas. Nothing here saves,
 * enables or orders anything.
 */
import { useSyncExternalStore } from "react";

import type { LocalizedText } from "@/lib/workflow-blocks";
import type { WorkflowGraph } from "@/lib/workflow-schemas";

export interface OpenStrategy {
  readonly workflowId: string;
  readonly name: string;
  /** What is on the canvas now. Null while it cannot be written as a graph, for example with no blocks. */
  readonly graph: WorkflowGraph | null;
  /** Same content, same key. Undo back to an earlier state brings its key back. */
  readonly key: string;
  /** The stored revision being edited. 0 when it was never saved. */
  readonly revision: number;
  readonly dirty: boolean;
  /** The block selected in either view, ready for the chip of the agent input. */
  readonly selection: { readonly nodeId: string; readonly label: LocalizedText } | null;
  /** The proposal shown now. Null after an edit, an apply or a close. */
  readonly previewId: string | null;
}

export interface StrategyProposal {
  /** Any stable id, such as the change set id with the chosen change ids. */
  readonly id: string;
  readonly graph: WorkflowGraph;
  /** `OpenStrategy.key` when the proposal was requested. A different canvas refuses the proposal. */
  readonly baseKey: string;
}

export type BridgeRefusal = "no_editor" | "other_strategy" | "canvas_changed" | "raises_permission";
export type BridgeResult =
  | { readonly ok: true; readonly key: string }
  | { readonly ok: false; readonly reason: BridgeRefusal; readonly message: LocalizedText };

/** Implemented by the mounted editor. */
export interface StrategyEditorCommands {
  preview(proposal: StrategyProposal): BridgeResult;
  clearPreview(): void;
  apply(proposal: StrategyProposal): BridgeResult;
  selectNode(nodeId: string): void;
}

const NO_EDITOR: BridgeResult = {
  ok: false, reason: "no_editor",
  message: { ko: "열려 있는 전략이 없습니다. 전략을 먼저 여세요.", en: "No strategy is open. Open one first." },
};

let open: OpenStrategy | null = null;
let commands: StrategyEditorCommands | null = null;
let draft: WorkflowGraph | null = null;
const listeners = new Set<() => void>();

function subscribe(listener: () => void): () => void {
  listeners.add(listener);
  return () => listeners.delete(listener);
}
const notify = () => listeners.forEach((listener) => listener());

export const getOpenStrategy = (): OpenStrategy | null => open;

/** The open strategy, or null on screens without an editor. */
export function useOpenStrategy(): OpenStrategy | null {
  return useSyncExternalStore(subscribe, getOpenStrategy, () => null);
}

/** Shows `graph` over the canvas and the outline, with what it adds, changes and removes. */
export const previewProposal = (proposal: StrategyProposal): BridgeResult => commands?.preview(proposal) ?? NO_EDITOR;
export const clearProposalPreview = (): void => commands?.clearPreview();
/** Puts `graph` on the canvas as one undo step. The user still has to save it. */
export const applyProposal = (proposal: StrategyProposal): BridgeResult => commands?.apply(proposal) ?? NO_EDITOR;
/** Selects a block in both views and scrolls to it. */
export const selectStrategyNode = (nodeId: string): void => commands?.selectNode(nodeId);

/** Hands a whole new strategy to `/strategies/new`. Call it, then go there. Nothing is saved. */
export function openStrategyDraft(graph: WorkflowGraph): void {
  draft = graph;
  notify();
}
export const peekStrategyDraft = (): WorkflowGraph | null => draft;
export function useStrategyDraft(): WorkflowGraph | null {
  return useSyncExternalStore(subscribe, peekStrategyDraft, () => null);
}
export function takeStrategyDraft(): WorkflowGraph | null {
  const taken = draft;
  draft = null;
  return taken;
}

/** For the editor only. Returns the function that detaches it. */
export function attachStrategyEditor(editor: StrategyEditorCommands): () => void {
  commands = editor;
  return () => {
    if (commands !== editor) return;
    commands = null;
    publishOpenStrategy(null);
  };
}

/** For the editor only. */
export function publishOpenStrategy(next: OpenStrategy | null): void {
  open = next;
  notify();
}
