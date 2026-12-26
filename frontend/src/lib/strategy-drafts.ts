/** Unsaved work on a strategy, kept in this browser so a reload or a closed tab does not lose it. */
import { z } from "zod";

import { WorkflowGraphSchema } from "@/lib/workflow-schemas";

const DraftSchema = z.object({
  graph: WorkflowGraphSchema,
  /** The stored revision that was being edited. 0 for a new strategy. */
  revision: z.number().int().nonnegative(),
  at: z.string(),
});
export type StrategyDraft = z.infer<typeof DraftSchema>;

/** The place of a strategy that was never saved. */
export const NEW_DRAFT = "::new";
const keyOf = (slot: string) => `signalloom.draft.${slot}`;

export function readDraft(slot: string): StrategyDraft | null {
  try {
    const raw = window.localStorage.getItem(keyOf(slot));
    return raw === null ? null : DraftSchema.safeParse(JSON.parse(raw)).data ?? null;
  } catch {
    return null;
  }
}

/** False when the browser refused, so the caller has to warn before the work is lost. */
export function writeDraft(slot: string, draft: Omit<StrategyDraft, "at">): boolean {
  try {
    window.localStorage.setItem(keyOf(slot), JSON.stringify({ ...draft, at: new Date().toISOString() }));
    return true;
  } catch {
    return false;
  }
}

export function dropDraft(slot: string): void {
  try {
    window.localStorage.removeItem(keyOf(slot));
  } catch {
    // Nothing was stored either.
  }
}
