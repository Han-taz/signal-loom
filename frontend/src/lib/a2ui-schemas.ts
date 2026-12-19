import { z } from "zod";

import { ExchangeSchema } from "@/lib/schemas";
import { ExecutionPolicySchema, WorkflowGraphSchema } from "@/lib/workflow-schemas";

export const A2UIComponentNodeSchema = z.object({
  id: z.string().min(1),
  component: z.string().min(1),
  children: z.array(z.string()).default([]),
  props: z.record(z.unknown()).default({}),
});
export type A2UIComponentNode = z.infer<typeof A2UIComponentNodeSchema>;

export const A2UIEnvelopeSchema = z.object({
  version: z.literal("1.0"),
  createSurface: z
    .object({
      surfaceId: z.string().min(1),
      catalogId: z.string().min(1),
      sendDataModel: z.literal(false).default(false),
    })
    .nullable()
    .optional(),
  updateComponents: z
    .object({
      surfaceId: z.string().min(1),
      components: z.array(A2UIComponentNodeSchema),
    })
    .nullable()
    .optional(),
  updateDataModel: z
    .object({
      surfaceId: z.string().min(1),
      path: z.string().default("/"),
      value: z.record(z.unknown()).default({}),
    })
    .nullable()
    .optional(),
  deleteSurface: z
    .object({
      surfaceId: z.string().min(1),
    })
    .nullable()
    .optional(),
});
export type A2UIEnvelope = z.infer<typeof A2UIEnvelopeSchema>;

export const WorkflowGraphDiffSchema = z.object({
  base_hash: z.string(),
  candidate_hash: z.string(),
  added_nodes: z.array(z.string()).default([]),
  removed_nodes: z.array(z.string()).default([]),
  added_edges: z.array(z.string()).default([]),
  removed_edges: z.array(z.string()).default([]),
  policy_before: ExecutionPolicySchema,
  policy_after: ExecutionPolicySchema,
  name_changed: z.boolean().default(false),
  summary_ko: z.array(z.string()).default([]),
  summary_en: z.array(z.string()).default([]),
});
export type WorkflowGraphDiff = z.infer<typeof WorkflowGraphDiffSchema>;

export const OrderDraftPayloadSchema = z.object({
  exchange: ExchangeSchema,
  ticker: z.string().min(1),
  name: z.string(),
  side: z.enum(["buy", "sell"]).default("buy"),
  order_kind: z.enum(["limit", "market"]).default("limit"),
  quantity: z.string().min(1),
  limit_price: z.string().default(""),
  currency: z.enum(["KRW", "USD"]).default("KRW"),
  estimated_total: z.string().default(""),
  quote_as_of_utc: z.string().nullable().optional(),
});
export type OrderDraftPayload = z.infer<typeof OrderDraftPayloadSchema>;

export const ToolCallTraceSchema = z.object({
  tool: z.string(),
  label_ko: z.string(),
  label_en: z.string(),
  arguments: z.record(z.string(), z.unknown()).default({}),
  ok: z.boolean().default(true),
  summary: z.string().default(""),
  latency_ms: z.number().int().default(0),
});
export type ToolCallTrace = z.infer<typeof ToolCallTraceSchema>;

export const CopilotTurnResponseSchema = z.object({
  turn_id: z.string(),
  thread_id: z.string().nullable().optional(),
  intent: z.string(),
  reply_text: z.string(),
  surfaces: z.array(A2UIEnvelopeSchema).default([]),
  suggestions: z.array(z.string()).default([]),
  tool_calls: z.array(ToolCallTraceSchema).default([]),
  skills_used: z.array(z.string()).default([]),
  proposal_id: z.string().nullable().optional(),
  proposal_signature: z.string().nullable().optional(),
  candidate_graph: WorkflowGraphSchema.nullable().optional(),
  diff: WorkflowGraphDiffSchema.nullable().optional(),
  order_draft: OrderDraftPayloadSchema.nullable().optional(),
  delete_target_id: z.string().nullable().optional(),
  llm_used: z.boolean().default(false),
  model_used: z.string().nullable().optional(),
});
export type CopilotTurnResponse = z.infer<typeof CopilotTurnResponseSchema>;

export const CopilotActionResponseSchema = z.object({
  ok: z.boolean(),
  action_name: z.string(),
  thread_id: z.string().nullable().optional(),
  reply_text: z.string(),
  surfaces: z.array(A2UIEnvelopeSchema).default([]),
  applied_graph: WorkflowGraphSchema.nullable().optional(),
  candidate_graph: WorkflowGraphSchema.nullable().optional(),
  proposal_id: z.string().nullable().optional(),
  proposal_signature: z.string().nullable().optional(),
  diff: WorkflowGraphDiffSchema.nullable().optional(),
  order_draft: OrderDraftPayloadSchema.nullable().optional(),
  deleted_workflow_id: z.string().nullable().optional(),
});
export type CopilotActionResponse = z.infer<typeof CopilotActionResponseSchema>;

export const CopilotThreadSummarySchema = z.object({
  thread_id: z.string(),
  title: z.string(),
  model: z.string().nullable().optional(),
  page: z.string().default("/"),
  message_count: z.number().int().default(0),
  last_message_preview: z.string().default(""),
  created_at_utc: z.string(),
  updated_at_utc: z.string(),
});
export type CopilotThreadSummary = z.infer<typeof CopilotThreadSummarySchema>;
export const CopilotThreadSummaryListSchema = z.array(CopilotThreadSummarySchema);

export const CopilotStoredMessageSchema = z.object({
  message_id: z.string(),
  seq: z.number().int(),
  role: z.enum(["user", "assistant"]),
  text: z.string(),
  intent: z.string().nullable().optional(),
  model_used: z.string().nullable().optional(),
  surfaces: z.array(A2UIEnvelopeSchema).default([]),
  suggestions: z.array(z.string()).default([]),
  tool_calls: z.array(ToolCallTraceSchema).default([]),
  skills_used: z.array(z.string()).default([]),
  order_draft: OrderDraftPayloadSchema.nullable().optional(),
  proposal_id: z.string().nullable().optional(),
  proposal_expired: z.boolean().default(false),
  created_at_utc: z.string(),
});
export type CopilotStoredMessage = z.infer<typeof CopilotStoredMessageSchema>;

export const CopilotThreadDetailSchema = z.object({
  thread_id: z.string(),
  title: z.string(),
  model: z.string().nullable().optional(),
  page: z.string().default("/"),
  created_at_utc: z.string(),
  updated_at_utc: z.string(),
  messages: z.array(CopilotStoredMessageSchema).default([]),
});
export type CopilotThreadDetail = z.infer<typeof CopilotThreadDetailSchema>;

export const CopilotThreadDeleteResponseSchema = z.object({
  deleted: z.boolean(),
  thread_id: z.string(),
});

export interface A2UISurfaceState {
  surfaceId: string;
  catalogId: string;
  components: Record<string, A2UIComponentNode>;
  dataModel: Record<string, unknown>;
}

/** Pure reducer applying a batch of A2UI v1.0 envelopes to surface state. */
export function applyA2UIEnvelopes(
  prev: Record<string, A2UISurfaceState>,
  envelopes: readonly A2UIEnvelope[],
): Record<string, A2UISurfaceState> {
  const next = { ...prev };
  for (const env of envelopes) {
    if (env.createSurface) {
      const { surfaceId, catalogId } = env.createSurface;
      next[surfaceId] = {
        surfaceId,
        catalogId,
        components: next[surfaceId]?.components ?? {},
        dataModel: next[surfaceId]?.dataModel ?? {},
      };
    } else if (env.updateComponents) {
      const { surfaceId, components } = env.updateComponents;
      const cur = next[surfaceId] ?? {
        surfaceId,
        catalogId: "signalloom.v1",
        components: {},
        dataModel: {},
      };
      const merged = { ...cur.components };
      for (const comp of components) {
        merged[comp.id] = comp;
      }
      next[surfaceId] = { ...cur, components: merged };
    } else if (env.updateDataModel) {
      const { surfaceId, value } = env.updateDataModel;
      const cur = next[surfaceId] ?? {
        surfaceId,
        catalogId: "signalloom.v1",
        components: {},
        dataModel: {},
      };
      next[surfaceId] = {
        ...cur,
        dataModel: { ...cur.dataModel, ...value },
      };
    } else if (env.deleteSurface) {
      delete next[env.deleteSurface.surfaceId];
    }
  }
  return next;
}
