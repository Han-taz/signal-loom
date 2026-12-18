import type { z } from "zod";

import { ApiRequestError, type FetchLike } from "@/lib/api";
import { ApiErrorBodySchema } from "@/lib/schemas";
import {
  DisclosureTimeMachineRequestSchema,
  DisclosureTimeMachineResultSchema,
  SmartMoneyFeedResponseSchema,
  type DisclosureTimeMachineRequest,
  type DisclosureTimeMachineResult,
  type SmartMoneyFeedResponse,
} from "@/lib/smart-money-schemas";

export interface SmartMoneyRequestOptions {
  baseUrl?: string;
  fetchImpl?: FetchLike;
  signal?: AbortSignal;
}

function resolveBaseUrl(baseUrl?: string): string {
  const raw = baseUrl ?? process.env.NEXT_PUBLIC_API_BASE_URL ?? "";
  return raw.replace(/\/+$/, "");
}

async function fetchValidated<T>(
  path: string,
  schema: z.ZodType<T, z.ZodTypeDef, unknown>,
  options?: SmartMoneyRequestOptions & { init?: RequestInit },
): Promise<T> {
  const fetchFn: FetchLike =
    options?.fetchImpl ?? ((input, init) => fetch(input, init));
  const url = `${resolveBaseUrl(options?.baseUrl)}${path}`;
  const response = await fetchFn(url, {
    ...options?.init,
    signal: options?.signal ?? options?.init?.signal,
    headers: {
      "content-type": "application/json",
      ...(options?.init?.headers ?? {}),
    },
  });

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
    throw new ApiRequestError(
      response.status,
      "http_error",
      `Request failed with HTTP ${response.status}`,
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

export interface ListForm4Options extends SmartMoneyRequestOptions {
  ticker?: string;
  minAmountUsd?: string;
  refresh?: boolean;
  limit?: number;
}

export function listForm4Buys(
  options?: ListForm4Options,
): Promise<SmartMoneyFeedResponse> {
  const qs = new URLSearchParams();
  if (options?.ticker?.trim()) {
    qs.set("ticker", options.ticker.trim().toUpperCase());
  }
  if (options?.minAmountUsd?.trim()) {
    qs.set("min_amount_usd", options.minAmountUsd.trim());
  } else {
    qs.set("min_amount_usd", "0");
  }
  if (options?.refresh) {
    qs.set("refresh", "true");
  }
  qs.set("limit", String(options?.limit ?? 40));

  return fetchValidated(
    `/api/v1/smart-money/form4?${qs.toString()}`,
    SmartMoneyFeedResponseSchema,
    {
      baseUrl: options?.baseUrl,
      fetchImpl: options?.fetchImpl,
      signal: options?.signal,
      init: { method: "GET" },
    },
  );
}

export interface ListOpenDartOptions extends SmartMoneyRequestOptions {
  ticker?: string;
  kind?: "all" | "major" | "insider";
  refresh?: boolean;
  includeSamples?: boolean;
  limit?: number;
}

export function listOpenDartFilings(
  options?: ListOpenDartOptions,
): Promise<SmartMoneyFeedResponse> {
  const qs = new URLSearchParams();
  if (options?.ticker?.trim()) {
    qs.set("ticker", options.ticker.trim().toUpperCase());
  }
  qs.set("kind", options?.kind ?? "all");
  if (options?.refresh) {
    qs.set("refresh", "true");
  }
  qs.set("include_samples", options?.includeSamples === false ? "false" : "true");
  qs.set("limit", String(options?.limit ?? 40));

  return fetchValidated(
    `/api/v1/smart-money/opendart?${qs.toString()}`,
    SmartMoneyFeedResponseSchema,
    {
      baseUrl: options?.baseUrl,
      fetchImpl: options?.fetchImpl,
      signal: options?.signal,
      init: { method: "GET" },
    },
  );
}

export function runDisclosureTimeMachine(
  payload: DisclosureTimeMachineRequest,
  options?: SmartMoneyRequestOptions,
): Promise<DisclosureTimeMachineResult> {
  const validated = DisclosureTimeMachineRequestSchema.parse(payload);
  return fetchValidated(
    "/api/v1/smart-money/time-machine",
    DisclosureTimeMachineResultSchema,
    {
      baseUrl: options?.baseUrl,
      fetchImpl: options?.fetchImpl,
      signal: options?.signal,
      init: {
        method: "POST",
        body: JSON.stringify(validated),
      },
    },
  );
}
