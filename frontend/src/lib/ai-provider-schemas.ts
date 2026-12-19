import { z } from "zod";

export const AIProviderIdSchema = z.enum([
  "codex",
  "openai",
  "gemini",
  "anthropic",
  "deepseek",
  "glm",
  "ollama",
  "local_openai",
  "litellm",
]);
export type AIProviderId = z.infer<typeof AIProviderIdSchema>;

export const ProviderAuthKindSchema = z.enum(["oauth_device", "api_key", "local_server"]);
export type ProviderAuthKind = z.infer<typeof ProviderAuthKindSchema>;

export const ConfiguredViaSchema = z.enum(["oauth", "token_path", "stored", "env"]);
export type ConfiguredVia = z.infer<typeof ConfiguredViaSchema>;

export const ProviderModelInfoSchema = z.object({
  provider: AIProviderIdSchema,
  model: z.string().min(1),
  ref: z.string().min(3),
  label: z.string().min(1),
});
export type ProviderModelInfo = z.infer<typeof ProviderModelInfoSchema>;

export const ProviderStatusPublicSchema = z.object({
  id: AIProviderIdSchema,
  label: z.string(),
  auth_kind: ProviderAuthKindSchema,
  configured: z.boolean(),
  configured_via: ConfiguredViaSchema.nullable().optional(),
  base_url: z.string().nullable().optional(),
  default_base_url: z.string().default(""),
  token_path: z.string().nullable().optional(),
  default_token_path: z.string().nullable().optional(),
  account: z.string().nullable().optional(),
  models: z.array(ProviderModelInfoSchema).default([]),
  models_error: z.string().nullable().optional(),
});
export type ProviderStatusPublic = z.infer<typeof ProviderStatusPublicSchema>;

export const AIProvidersOverviewSchema = z.object({
  default_model: z.string().nullable().optional(),
  providers: z.array(ProviderStatusPublicSchema).default([]),
});
export type AIProvidersOverview = z.infer<typeof AIProvidersOverviewSchema>;

export interface ProviderCredentialsPatch {
  api_key?: string;
  token_path?: string;
  base_url?: string;
}

export const ProviderConnectionTestResultSchema = z.object({
  ok: z.boolean(),
  provider: AIProviderIdSchema,
  tested_model: z.string(),
  model_count: z.number().int().nonnegative(),
  latency_ms: z.number().int().nonnegative(),
  models: z.array(ProviderModelInfoSchema).default([]),
});
export type ProviderConnectionTestResult = z.infer<
  typeof ProviderConnectionTestResultSchema
>;

export const AISettingsPublicSchema = z.object({
  default_model: z.string().nullable().optional(),
});
export type AISettingsPublic = z.infer<typeof AISettingsPublicSchema>;

export const CodexDevicePendingSchema = z.object({
  state: z.literal("pending"),
  verification_url: z.string().min(1),
  user_code: z.string().min(1),
  expires_at_utc: z.string().min(1),
  interval_seconds: z.number().int().positive(),
});
export type CodexDevicePending = z.infer<typeof CodexDevicePendingSchema>;

export const CodexDeviceFailureSchema = z.object({
  state: z.literal("failed"),
  reason: z.enum(["expired", "rejected", "error"]),
  message: z.string(),
});
export type CodexDeviceFailure = z.infer<typeof CodexDeviceFailureSchema>;

export const CodexSignedInInfoSchema = z.object({
  account: z.string().nullable().optional(),
  expires_at_utc: z.string().nullable().optional(),
});
export type CodexSignedInInfo = z.infer<typeof CodexSignedInInfoSchema>;

export const CodexDeviceStatusSchema = z.object({
  signed_in: CodexSignedInInfoSchema.nullable().optional(),
  flow: z.union([CodexDevicePendingSchema, CodexDeviceFailureSchema]).nullable().optional(),
});
export type CodexDeviceStatus = z.infer<typeof CodexDeviceStatusSchema>;
