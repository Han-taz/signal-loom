"use client";

import { useCallback, useEffect, useRef, useState } from "react";

import type { WorkflowEditor } from "@/components/strategy/use-workflow-editor";
import { ApiRequestError, type SignalLoomApiClient } from "@/lib/api";
import { describeFailure, pageLocale } from "@/lib/plain-error";
import { contentKey, docFromGraph, revisionOf, type EditorDoc } from "@/lib/workflow-editor";
import { flowToWorkflowGraph } from "@/lib/workflow-graph";
import type { WorkflowGraph } from "@/lib/workflow-schemas";
import type { Issue } from "@/lib/workflow-validate";

export type SaveProblem =
  | { readonly kind: "conflict"; readonly id: string; readonly known: boolean }
  | { readonly kind: "rejected"; readonly issues: readonly Issue[] }
  | { readonly kind: "failed"; readonly code: string | null; readonly reasons: readonly string[] };

function problemFrom(error: unknown, id: string, known: boolean): SaveProblem {
  if (!(error instanceof ApiRequestError)) {
    return { kind: "failed", code: null, reasons: [describeFailure(error)] };
  }
  if (error.code === "workflow_revision_conflict") return { kind: "conflict", id, known };
  if (error.issues.length) {
    return {
      kind: "rejected",
      issues: error.issues.map(({ node_id, message_ko, message_en }) =>
        ({ nodeId: node_id, severity: "error", text: { ko: message_ko, en: message_en } })),
    };
  }
  const detail = typeof error.detail === "string" ? [error.detail] : error.detail ?? [];
  return { kind: "failed", code: error.code, reasons: detail.length && pageLocale() === "en" ? detail : [describeFailure(error)] };
}

/**
 * Opens and saves the strategy in the editor. Saves are conditional on the revision
 * the document on screen was opened or saved at, so another tab's or the Copilot's save is never overwritten
 * without the user choosing to.
 */
export function useWorkflowDocument(client: SignalLoomApiClient, editor: WorkflowEditor, onStored: () => Promise<void>) {
  const { doc, edit, replace, markStored } = editor;
  const key = contentKey(doc);
  const [cleanKey, setCleanKey] = useState(key);
  const [saving, setSaving] = useState(false);
  const [saved, setSaved] = useState<{ key: string; id: string; renamed: string | null } | null>(null);
  const [problem, setProblem] = useState<SaveProblem | null>(null);
  const [waiting, setWaiting] = useState<{ run: () => void } | null>(null);
  const opening = useRef<AbortController | null>(null);
  const saveInFlight = useRef(false);
  useEffect(() => () => opening.current?.abort(), []);

  const dirty = key !== cleanKey;

  const store = useCallback(async (target: EditorDoc, revision?: number): Promise<boolean> => {
    if (saveInFlight.current) return false;
    saveInFlight.current = true;
    const id = target.meta.id.trim();
    const known = revisionOf(target);
    const expected = revision ?? known;
    setSaving(true);
    setProblem(null);
    setSaved(null);
    try {
      const graph = flowToWorkflowGraph(target.meta, target.nodes, target.edges);
      const stored = await client.saveWorkflow(graph, undefined, expected);
      markStored(stored.id, known, expected + 1);
      // The server numbers a name that another strategy has. That is no edit of the user's to undo.
      const renamed = stored.name === graph.name ? null : stored.name;
      const now = renamed === null ? target : { ...target, meta: { ...target.meta, name: renamed } };
      if (renamed !== null) edit((current) => ({ ...current, meta: { ...current.meta, name: renamed } }), { tag: "name" });
      setCleanKey(contentKey(now));
      setSaved({ key: contentKey(now), id: stored.id, renamed });
      await onStored();
      return true;
    } catch (error) {
      setProblem(problemFrom(error, id, expected > 0));
      return false;
    } finally {
      saveInFlight.current = false;
      setSaving(false);
    }
  }, [client, edit, markStored, onStored]);

  const openGraph = useCallback((graph: WorkflowGraph, revision = 0) => {
    opening.current?.abort();
    replace(graph, revision);
    setCleanKey(contentKey(docFromGraph(graph)));
    setProblem(null);
    setSaved(null);
  }, [replace]);

  const openSaved = useCallback(async (id: string): Promise<WorkflowGraph | null> => {
    opening.current?.abort();
    const controller = new AbortController();
    opening.current = controller;
    const { signal } = controller;
    setProblem(null);
    try {
      // Revision first: if someone saves in between, our next save conflicts instead of overwriting.
      const { revision } = await client.getWorkflowDependencies(id, signal);
      const graph = await client.getWorkflow(id, signal);
      if (signal.aborted) return null;
      openGraph(graph, revision ?? 0);
      return graph;
    } catch (error) {
      if (!signal.aborted) setProblem(problemFrom(error, id, true));
      return null;
    }
  }, [client, openGraph]);

  const overwrite = useCallback(async () => {
    const id = doc.meta.id.trim();
    try {
      const { revision } = await client.getWorkflowDependencies(id);
      await store(doc, revision ?? 0);
    } catch (error) {
      setProblem(problemFrom(error, id, true));
    }
  }, [client, doc, store]);

  const saveCopy = useCallback(async (takenIds: readonly string[], suffix: string) => {
    const base = doc.meta.id.trim().slice(0, 55);
    let count = 2;
    while (takenIds.includes(`${base}-${count}`)) count += 1;
    const copy: EditorDoc = {
      ...doc,
      meta: { ...doc.meta, id: `${base}-${count}`, name: `${doc.meta.name.trim().slice(0, 110)} ${suffix}` },
    };
    edit(() => copy);
    await store(copy);
  }, [doc, edit, store]);

  /** Runs `run` at once, or after the user decides about unsaved changes. */
  const guard = useCallback((run: () => void) => {
    if (dirty) setWaiting({ run });
    else run();
  }, [dirty]);

  return {
    dirty, saving, problem, saved: saved?.key === key ? saved.id : null, renamed: saved?.key === key ? saved.renamed : null,
    save: () => store(doc), openGraph, openSaved, overwrite, saveCopy, guard,
    waiting: waiting !== null,
    settle: (proceed: boolean) => {
      setWaiting(null);
      if (proceed) waiting?.run();
    },
    markClean: () => setCleanKey(key),
  };
}

const LEAVE_EVENT = "signalloom:leave";

/** Asks the open screen before code navigates away. Links are asked by the click listener below. */
export function mayLeave(): boolean {
  return window.dispatchEvent(new Event(LEAVE_EVENT, { cancelable: true }));
}

/** Warns before a reload or an in-app link throws away unsaved changes. */
export function useLeaveWarning(active: boolean, message: string) {
  useEffect(() => {
    if (!active) return;
    const onUnload = (event: BeforeUnloadEvent) => event.preventDefault();
    const onClick = (event: MouseEvent) => {
      const link = event.target instanceof Element ? event.target.closest("a[href]") : null;
      if (!(link instanceof HTMLAnchorElement) || link.target === "_blank" || event.metaKey || event.ctrlKey || event.shiftKey) return;
      if (link.origin === window.location.origin && link.pathname === window.location.pathname) return;
      if (!window.confirm(message)) {
        event.preventDefault();
        event.stopPropagation();
      }
    };
    const onLeave = (event: Event) => {
      if (!window.confirm(message)) event.preventDefault();
    };
    window.addEventListener(LEAVE_EVENT, onLeave);
    window.addEventListener("beforeunload", onUnload);
    document.addEventListener("click", onClick, true);
    return () => {
      window.removeEventListener(LEAVE_EVENT, onLeave);
      window.removeEventListener("beforeunload", onUnload);
      document.removeEventListener("click", onClick, true);
    };
  }, [active, message]);
}
