/** Reads a sentence as a strategy. Contract: docs/subsystems/workflow-engine.md#strategy-sentences. */
import { z } from "zod";

import type { SignalLoomApiClient } from "@/lib/api";
import { WorkflowGraphSchema } from "@/lib/workflow-schemas";

const RuleSectionSchema = z.enum(["universe", "entry", "exit", "size", "run"]);

/** How a sentence was read: what each part became, what was left out and what was assumed. */
export const SentenceUnderstandingSchema = z.object({
  clauses: z.array(z.object({ text: z.string(), section: RuleSectionSchema, meaning_ko: z.string() })),
  not_understood: z.array(z.string()),
  /** Why, and a wording that works, for the parts whose reason is known. */
  reasons: z.array(z.object({ text: z.string(), reason_ko: z.string(), instead_ko: z.string() })).default([]),
  assumptions: z.array(z.object({ section: RuleSectionSchema, text_ko: z.string() })),
  missing: z.array(z.enum(["universe", "entry"])),
});
export type SentenceUnderstanding = z.infer<typeof SentenceUnderstandingSchema>;

export const ReadSentenceSchema = z.object({
  /** Null when the sentence is not enough for a strategy. `understanding.missing` says why. */
  graph: WorkflowGraphSchema.nullable().default(null),
  understanding: SentenceUnderstandingSchema.nullable().default(null),
  /** Whole sentences that the server read once and can build. */
  suggestions: z.array(z.object({ label_ko: z.string(), prompt: z.string() })).default([]),
});
export type ReadSentence = z.infer<typeof ReadSentenceSchema>;

export function readSentence(client: SignalLoomApiClient, prompt: string, signal?: AbortSignal): Promise<ReadSentence> {
  return client.request("/api/v1/strategy-dna/compile", ReadSentenceSchema, { method: "POST", body: JSON.stringify({ prompt }), signal });
}
