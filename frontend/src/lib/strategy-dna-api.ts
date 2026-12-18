import type { z } from "zod";

import { ApiRequestError, type FetchLike } from "@/lib/api";
import { ApiErrorBodySchema } from "@/lib/schemas";
import {
  RobustnessReportSchema,
  StrategyDnaCompileResponseSchema,
  type RobustnessReport,
  type StrategyDnaCompileRequest,
  type StrategyDnaCompileResponse,
  type StrategyDnaRefineRequest,
  type StrategyDnaVerifyRequest,
} from "@/lib/strategy-dna-schemas";

export interface StrategyDnaApiOptions {
  baseUrl?: string;
  fetchImpl?: FetchLike;
  signal?: AbortSignal;
}

function resolveBaseUrl(override?: string): string {
  const raw = override ?? process.env.NEXT_PUBLIC_API_BASE_URL ?? "";
  return raw.replace(/\/+$/, "");
}

async function postDna<T>(
  path: string,
  payload: unknown,
  schema: z.ZodType<T, z.ZodTypeDef, unknown>,
  options?: StrategyDnaApiOptions,
): Promise<T> {
  const fetchImpl: FetchLike =
    options?.fetchImpl ?? ((input, init) => fetch(input, init));
  const response = await fetchImpl(`${resolveBaseUrl(options?.baseUrl)}${path}`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify(payload),
    signal: options?.signal,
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
    const detail =
      typeof parsedJson === "object" &&
      parsedJson !== null &&
      "detail" in parsedJson &&
      typeof (parsedJson as { detail: unknown }).detail === "string"
        ? (parsedJson as { detail: string }).detail
        : null;
    throw new ApiRequestError(
      response.status,
      "http_error",
      detail ?? `Request failed with HTTP ${response.status}`,
      detail,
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

export function compileStrategyDna(
  request: StrategyDnaCompileRequest,
  options?: StrategyDnaApiOptions,
): Promise<StrategyDnaCompileResponse> {
  return postDna(
    "/api/v1/strategy-dna/compile",
    request,
    StrategyDnaCompileResponseSchema,
    options,
  );
}

export function refineStrategyDna(
  request: StrategyDnaRefineRequest,
  options?: StrategyDnaApiOptions,
): Promise<StrategyDnaCompileResponse> {
  return postDna(
    "/api/v1/strategy-dna/refine",
    request,
    StrategyDnaCompileResponseSchema,
    options,
  );
}

export function verifyStrategyDna(
  request: StrategyDnaVerifyRequest,
  options?: StrategyDnaApiOptions,
): Promise<RobustnessReport> {
  return postDna(
    "/api/v1/strategy-dna/verify",
    request,
    RobustnessReportSchema,
    options,
  );
}
