import type { z } from "zod";

import { ApiRequestError, type FetchLike } from "@/lib/api";
import { ApiErrorBodySchema } from "@/lib/schemas";
import {
  MacroEventCreateRequestSchema,
  MacroEventSchema,
  MacroEventToggleRequestSchema,
  NullableSleepMorningDigestSchema,
  SleepModeConfigUpdateSchema,
  SleepModeStatusResponseSchema,
  SleepMorningDigestSchema,
  type MacroEvent,
  type MacroEventCreateRequest,
  type MacroEventToggleRequest,
  type SleepModeConfigUpdate,
  type SleepModeStatusResponse,
  type SleepMorningDigest,
} from "@/lib/sleep-schemas";

const BASE_PATH = "/api/v1/risk/sleep-mode";

export interface SleepApiOptions {
  baseUrl?: string;
  fetchImpl?: FetchLike;
  signal?: AbortSignal;
}

function resolveBaseUrl(baseUrl?: string): string {
  const raw = baseUrl ?? process.env.NEXT_PUBLIC_API_BASE_URL ?? "";
  return raw.replace(/\/+$/, "");
}

function resolveFetch(fetchImpl?: FetchLike): FetchLike {
  return fetchImpl ?? ((input, init) => fetch(input, init));
}

async function requestValidated<T>(
  path: string,
  schema: z.ZodType<T, z.ZodTypeDef, unknown>,
  init: RequestInit | undefined,
  options?: SleepApiOptions,
): Promise<T> {
  const response = await resolveFetch(options?.fetchImpl)(
    `${resolveBaseUrl(options?.baseUrl)}${path}`,
    {
      ...init,
      signal: options?.signal ?? init?.signal,
      headers: {
        "content-type": "application/json",
        ...(init?.headers ?? {}),
      },
    },
  );

  const rawText = await response.text();
  let parsedJson: unknown = null;
  if (rawText.length > 0) {
    try {
      parsedJson = JSON.parse(rawText);
    } catch {
      throw new ApiRequestError(
        response.status,
        "invalid_json",
        `Backend returned non-JSON response (HTTP ${response.status})`,
      );
    }
  }

  if (!response.ok) {
    const errParsed = ApiErrorBodySchema.safeParse(parsedJson);
    if (errParsed.success) {
      throw new ApiRequestError(
        response.status,
        errParsed.data.code,
        errParsed.data.message,
        errParsed.data.detail ?? null,
      );
    }
    const detailText =
      typeof parsedJson === "object" &&
      parsedJson !== null &&
      "detail" in parsedJson &&
      typeof (parsedJson as { detail?: unknown }).detail === "string"
        ? (parsedJson as { detail: string }).detail
        : null;
    throw new ApiRequestError(
      response.status,
      "http_error",
      detailText ?? `Request failed with HTTP ${response.status}`,
      detailText,
    );
  }

  const validated = schema.safeParse(parsedJson);
  if (!validated.success) {
    throw new ApiRequestError(
      response.status,
      "schema_validation_failed",
      `Wire payload validation failed for ${path}: ${validated.error.issues[0]?.message ?? "invalid shape"}`,
    );
  }
  return validated.data;
}

export function getSleepModeStatus(
  options?: SleepApiOptions,
): Promise<SleepModeStatusResponse> {
  return requestValidated(BASE_PATH, SleepModeStatusResponseSchema, { method: "GET" }, options);
}

export function updateSleepModeConfig(
  payload: SleepModeConfigUpdate,
  options?: SleepApiOptions,
): Promise<SleepModeStatusResponse> {
  const checked = SleepModeConfigUpdateSchema.parse(payload);
  return requestValidated(
    BASE_PATH,
    SleepModeStatusResponseSchema,
    { method: "POST", body: JSON.stringify(checked) },
    options,
  );
}

export function createMacroEvent(
  payload: MacroEventCreateRequest,
  options?: SleepApiOptions,
): Promise<MacroEvent> {
  const checked = MacroEventCreateRequestSchema.parse(payload);
  return requestValidated(
    `${BASE_PATH}/events`,
    MacroEventSchema,
    { method: "POST", body: JSON.stringify(checked) },
    options,
  );
}

export function toggleMacroEvent(
  payload: MacroEventToggleRequest,
  options?: SleepApiOptions,
): Promise<MacroEvent> {
  const checked = MacroEventToggleRequestSchema.parse(payload);
  return requestValidated(
    `${BASE_PATH}/events`,
    MacroEventSchema,
    { method: "POST", body: JSON.stringify(checked) },
    options,
  );
}

export async function deleteMacroEvent(
  eventId: string,
  options?: SleepApiOptions,
): Promise<void> {
  const response = await resolveFetch(options?.fetchImpl)(
    `${resolveBaseUrl(options?.baseUrl)}${BASE_PATH}/events/${encodeURIComponent(eventId)}`,
    {
      method: "DELETE",
      signal: options?.signal,
      headers: { "content-type": "application/json" },
    },
  );
  if (!response.ok) {
    const rawText = await response.text();
    let detail: string | null = null;
    if (rawText.length > 0) {
      try {
        const parsed = JSON.parse(rawText) as { detail?: unknown; message?: unknown };
        if (typeof parsed.detail === "string") {
          detail = parsed.detail;
        } else if (typeof parsed.message === "string") {
          detail = parsed.message;
        }
      } catch {
        detail = rawText;
      }
    }
    throw new ApiRequestError(
      response.status,
      "http_error",
      detail ?? `Failed to delete macro event (HTTP ${response.status})`,
      detail,
    );
  }
}

export function getLatestSleepDigest(
  options?: SleepApiOptions,
): Promise<SleepMorningDigest | null> {
  return requestValidated(
    `${BASE_PATH}/digest/latest`,
    NullableSleepMorningDigestSchema,
    { method: "GET" },
    options,
  );
}

export function runSleepDigestNow(
  options?: SleepApiOptions,
): Promise<SleepMorningDigest> {
  return requestValidated(
    `${BASE_PATH}/digest/run-now`,
    SleepMorningDigestSchema,
    { method: "POST" },
    options,
  );
}
