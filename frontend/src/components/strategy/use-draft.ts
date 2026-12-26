"use client";

import { useEffect, useRef, useState } from "react";

import type { WorkflowEditor } from "@/components/strategy/use-workflow-editor";
import { openDoc } from "@/lib/rule-layout";
import { dropDraft, NEW_DRAFT, readDraft, writeDraft } from "@/lib/strategy-drafts";
import { contentKey, revisionOf } from "@/lib/workflow-editor";
import type { WorkflowGraph } from "@/lib/workflow-schemas";

const PAUSE_MS = 300;

/**
 * Keeps unsaved work in the browser and brings it back when the strategy is opened again.
 * `safe` is false while the browser refuses to keep it, so leaving has to warn.
 */
export function useDraft(editor: WorkflowEditor, graph: WorkflowGraph | null, unsaved: boolean) {
  const { doc, replace, undo } = editor;
  const revision = revisionOf(doc);
  const slot = revision > 0 ? doc.meta.id.trim() : NEW_DRAFT;
  const [safe, setSafe] = useState(true);
  /** What was on screen right after unsaved work came back. */
  const [restored, setRestored] = useState<{ key: string; at: string; outdated: boolean } | null>(null);

  const looked = useRef(false);
  useEffect(() => {
    if (looked.current) return;
    looked.current = true;
    const draft = slot === NEW_DRAFT ? null : readDraft(slot);
    if (!draft) return;
    const key = contentKey(openDoc(draft.graph));
    if (key === contentKey(doc)) return;
    // The revision it was based on comes along, so a save over somebody else's version still asks.
    replace(draft.graph, draft.revision);
    setRestored({ key, at: draft.at, outdated: draft.revision !== revision });
  }, [doc, replace, revision, slot]);

  // A strategy gets its own place once it is saved, and the shared one is free again.
  const before = useRef(slot);
  useEffect(() => {
    if (before.current !== slot) dropDraft(before.current);
    before.current = slot;
    if (!unsaved) {
      dropDraft(slot);
      return;
    }
    if (!graph) return;
    const keep = () => setSafe(writeDraft(slot, { graph, revision }));
    const timer = window.setTimeout(keep, PAUSE_MS);
    window.addEventListener("pagehide", keep);
    return () => {
      window.clearTimeout(timer);
      window.removeEventListener("pagehide", keep);
    };
  }, [graph, revision, slot, unsaved]);

  return {
    safe,
    restored: restored?.key === contentKey(doc) ? restored : null,
    /** Goes back to the saved version. Redo still brings the work back. */
    discardRestored: undo,
  };
}
