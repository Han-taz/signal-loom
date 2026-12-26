import { z } from "zod";

import { requestJson, sendJson } from "@/lib/http";

export const SearchProviderIdSchema = z.enum(["ai", "gdelt", "tavily"]);
export type SearchProviderId = z.infer<typeof SearchProviderIdSchema>;

export const SearchSetupSchema = z.object({
  connected: z.boolean(),
  active_provider: SearchProviderIdSchema.nullable(),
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
    /** Takes over when the active provider fails. */
    fallback: z.boolean().default(false),
    /** The AI connection only: what searches now, and what else the gateway offers. */
    model: z.string().nullable().default(null),
    models: z.array(z.string()).default([]),
  })),
});
export type SearchSetup = z.infer<typeof SearchSetupSchema>;

const SearchTestSchema = z.object({
  ok: z.boolean(),
  provider: SearchProviderIdSchema,
  latency_ms: z.number(),
  error: z.string().nullable(),
  error_ko: z.string().nullable().default(null),
  model: z.string().nullable().default(null),
  results: z.array(z.object({
    title: z.string(), url: z.string().url(), source: z.string(),
    date: z.string().nullable(), date_kind: z.enum(["published", "seen", "updated"]),
  })),
});
export type SearchTest = z.infer<typeof SearchTestSchema>;

/** An empty key deletes the stored one. A null provider turns search off and keeps the key. */
export interface SearchSetupPatch { provider: SearchProviderId | null; api_key?: string; model?: string }

export const getSearchSetup = (signal?: AbortSignal): Promise<SearchSetup> => requestJson("/agent/search", SearchSetupSchema, { signal });
export const saveSearchSetup = (patch: SearchSetupPatch): Promise<SearchSetup> => requestJson("/agent/search", SearchSetupSchema, sendJson("PUT", patch));
export const testSearch = (body: { provider: SearchProviderId; api_key?: string; model?: string }): Promise<SearchTest> =>
  requestJson("/agent/search/test", SearchTestSchema, sendJson("POST", body));
