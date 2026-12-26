import { z } from "zod";

import {
  A2UIEnvelopeSchema, CopilotStoredMessageSchema, CopilotThreadDetailSchema, OrderDraftPayloadSchema, ToolCallTraceSchema,
  WorkflowGraphDiffSchema,
} from "@/lib/a2ui-schemas";
import { DecimalStringSchema, SymbolSchema } from "@/lib/schemas";
import { WorkflowGraphSchema } from "@/lib/workflow-schemas";

/** What the user is pointing at, shown as a chip in front of the question. */
export interface AgentSelection {
  kind: "symbol" | "condition" | "strategy" | "check" | "order";
  /** 1 to 64 characters. */
  id: string;
  label: string;
}

export const WebSourceSchema = z.object({
  title: z.string(),
  /** Goes into a link, so anything but a web address is refused. */
  url: z.string().regex(/^https?:\/\//i),
  source: z.string(),
  snippet: z.string().default(""),
  date: z.string().nullable(),
  /** `seen` is when the provider found the article, `updated` the day the page last changed. */
  date_kind: z.enum(["published", "seen", "updated"]),
  provider: z.enum(["ai", "gdelt", "tavily"]),
});
export type WebSource = z.infer<typeof WebSourceSchema>;

export const ProposedChangeSchema = z.object({
  change_id: z.string(),
  /** The user's words. */
  request: z.string(),
  /** What the card does, read by the server from the strategy before and after it. Empty in old chats. */
  title_ko: z.string().default(""),
  title_en: z.string().default(""),
  /** What changes along with it. */
  also_ko: z.array(z.string()).default([]),
  also_en: z.array(z.string()).default([]),
  /** Changes that must be applied before this one, or together with it. */
  requires: z.array(z.string()),
  summary_ko: z.array(z.string()),
  summary_en: z.array(z.string()),
  node_ids: z.array(z.string()),
  dropped: z.boolean(),
});
export type ProposedChange = z.infer<typeof ProposedChangeSchema>;

export const ChangeSetSchema = z.object({
  change_set_id: z.string(),
  workflow_id: z.string(),
  base_hash: z.string(),
  expires_at_utc: z.string(),
  changes: z.array(ProposedChangeSchema),
});
export type ChangeSet = z.infer<typeof ChangeSetSchema>;

export const ChangeSelectionSchema = z.object({
  graph: WorkflowGraphSchema,
  diff: WorkflowGraphDiffSchema,
  applied: z.array(z.string()),
  change_set: ChangeSetSchema,
  /** The whole rule after this choice, in sentences. */
  rule_ko: z.array(z.string()).default([]),
  rule_en: z.array(z.string()).default([]),
});
export type ChangeSelection = z.infer<typeof ChangeSelectionSchema>;

export const ActionProposalSchema = z.object({
  proposal_id: z.string(),
  tool: z.string(),
  summary_ko: z.string(),
  summary_en: z.string(),
  reason: z.string(),
  expires_at_utc: z.string(),
});
export type ActionProposal = z.infer<typeof ActionProposalSchema>;

export const ActionOutcomeSchema = z.object({
  tool: z.string(),
  ok: z.boolean(),
  summary_ko: z.string(),
  summary_en: z.string(),
  result_id: z.string().nullable(),
  error: z.string().nullable(),
});
export type ActionOutcome = z.infer<typeof ActionOutcomeSchema>;

export const AgentExtrasSchema = z.object({
  change_set: ChangeSetSchema.nullable().default(null),
  not_understood: z.array(z.object({ text: z.string(), reason: z.string() })).default([]),
  // One malformed source, or one with an unsafe address, must not cost the whole answer.
  web_sources: z.array(z.unknown()).default([]).transform((items) => items.flatMap((item) => WebSourceSchema.safeParse(item).data ?? [])),
  action_proposals: z.array(ActionProposalSchema).default([]),
  actions: z.array(ActionOutcomeSchema).default([]),
});
export type AgentExtras = z.infer<typeof AgentExtrasSchema>;
export const NO_EXTRAS: AgentExtras = AgentExtrasSchema.parse({});

export const AgentAnswerSchema = z.object({
  turn_id: z.string(),
  thread_id: z.string().nullable(),
  intent: z.string(),
  reply_text: z.string(),
  surfaces: z.array(A2UIEnvelopeSchema).default([]),
  suggestions: z.array(z.string()).default([]),
  tool_calls: z.array(ToolCallTraceSchema).default([]),
  order_draft: OrderDraftPayloadSchema.nullable().default(null),
  extras: AgentExtrasSchema.default({}),
  llm_used: z.boolean().default(false),
  model_used: z.string().nullable().default(null),
});
export type AgentAnswer = z.infer<typeof AgentAnswerSchema>;

export const AgentStepSchema = z.object({
  step: z.number().int(),
  tool: z.string(),
  label_ko: z.string(),
  label_en: z.string(),
  state: z.enum(["running", "done", "failed"]),
  summary: z.string().default(""),
});
export type AgentStep = z.infer<typeof AgentStepSchema>;

const GlossaryWordSchema = z.object({ name: z.string(), means: z.string(), says: z.array(z.string()), example: z.string() });
export const GlossarySchema = z.object({
  frames: z.array(z.object({ form: z.string(), example: z.string(), means: z.string() })),
  groups: z.array(z.object({ title: z.string(), words: z.array(GlossaryWordSchema) })),
});
export type Glossary = z.infer<typeof GlossarySchema>;

/** The records of `/copilot/stream` that the pane reads. Others repeat what `done` holds. */
export const AgentStreamRecordSchema = z.discriminatedUnion("type", [
  AgentStepSchema.extend({ type: z.literal("step") }),
  AgentAnswerSchema.extend({ type: z.literal("done") }),
  z.object({ type: z.literal("error"), code: z.string(), message: z.string() }),
]);

export const AgentThreadSchema = CopilotThreadDetailSchema.extend({
  messages: z.array(CopilotStoredMessageSchema.extend({
    extras: AgentExtrasSchema.default({}),
    /** IDs in `extras` that can still be accepted. */
    open_proposal_ids: z.array(z.string()).default([]),
  })),
});
export type AgentThread = z.infer<typeof AgentThreadSchema>;

export const SearchProviderIdSchema = z.enum(["ai", "gdelt", "tavily"]);
export type SearchProviderId = z.infer<typeof SearchProviderIdSchema>;

export const SearchStatusSchema = z.object({
  connected: z.boolean(),
  active_provider: SearchProviderIdSchema.nullable(),
  how_to_connect_ko: z.string(),
  how_to_connect_en: z.string(),
  providers: z.array(z.object({
    id: SearchProviderIdSchema,
    label: z.string(),
    needs_key: z.boolean(),
    configured: z.boolean(),
    signup_url: z.string().nullable(),
    terms_url: z.string(),
    limits_ko: z.string(),
    limits_en: z.string(),
    recommended: z.boolean().default(false),
    fallback: z.boolean().default(false),
  })),
});
export type SearchStatus = z.infer<typeof SearchStatusSchema>;

export const SearchTestSchema = z.object({
  ok: z.boolean(), provider: SearchProviderIdSchema, latency_ms: z.number(), results: z.array(WebSourceSchema), error: z.string().nullable(),
  error_ko: z.string().nullable().default(null),
});
export type SearchTest = z.infer<typeof SearchTestSchema>;

export const WatchConditionSchema = z.discriminatedUnion("kind", [
  z.object({ kind: z.literal("price"), symbol: SymbolSchema, operator: z.enum(["gte", "lte"]), price: DecimalStringSchema }),
  z.object({
    kind: z.literal("time"), at: z.string().regex(/^\d{2}:\d{2}$/), timezone: z.enum(["Asia/Seoul", "America/New_York"]), repeat: z.enum(["once", "daily"]),
  }),
]);
export type WatchCondition = z.infer<typeof WatchConditionSchema>;

export const WatchSchema = z.object({
  watch_id: z.string(),
  condition: WatchConditionSchema,
  note: z.string(),
  status: z.enum(["active", "triggered", "expired"]),
  created_by: z.enum(["user", "agent"]),
  created_at_utc: z.string(),
  expires_at_utc: z.string(),
  next_due_at_utc: z.string().nullable(),
  last_checked_at_utc: z.string().nullable(),
  last_error: z.string().nullable(),
  last_triggered_at_utc: z.string().nullable(),
  last_price: DecimalStringSchema.nullable(),
  /** `handed_over` means the notifier took it, not that it arrived. */
  notice: z.enum(["none", "pending", "handed_over", "no_channel"]),
});
export type Watch = z.infer<typeof WatchSchema>;
export const WatchListSchema = z.object({ watches: z.array(WatchSchema), active_count: z.number().int(), active_limit: z.number().int() });
export type WatchList = z.infer<typeof WatchListSchema>;
export interface WatchRequest { condition: WatchCondition; note: string; expires_in_days?: number }
