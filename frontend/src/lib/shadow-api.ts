import type { z } from "zod";

import { ApiRequestError, type FetchLike } from "@/lib/api";
import { ApiErrorBodySchema, type Currency, type SymbolId } from "@/lib/schemas";
import {
  PromoteShadowEntryResponseSchema,
  ShadowArenaListSchema,
  ShadowEntryViewSchema,
  ShadowLeaderboardResponseSchema,
  TickShadowArenaResponseSchema,
  type GraduationGatePolicy,
  type PromoteShadowEntryRequest,
  type PromoteShadowEntryResponse,
  type ShadowArena,
  type ShadowEntryView,
  type ShadowLeaderboardResponse,
  type TickShadowArenaResponse,
} from "@/lib/shadow-schemas";

export interface CreateShadowArenaPayload {
  arena_id?: string;
  name?: string;
  description?: string;
  currency?: Currency;
  initial_cash_krw?: string;
  initial_cash_usd?: string;
  benchmark_symbol?: SymbolId | null;
  tick_interval_seconds?: number;
  policy?: Partial<GraduationGatePolicy>;
  workflow_ids?: string[];
  starter_preset?: "kr_samsung_race";
}

export class ShadowArenaApiClient {
  private readonly baseUrl: string;
  private readonly fetchImpl: FetchLike;

  constructor(baseUrl?: string, fetchImpl?: FetchLike) {
    const raw = baseUrl ?? process.env.NEXT_PUBLIC_API_BASE_URL ?? "";
    this.baseUrl = raw.replace(/\/+$/, "");
    this.fetchImpl = fetchImpl ?? ((input, init) => fetch(input, init));
  }

  private async request<T>(
    path: string,
    schema: z.ZodType<T, z.ZodTypeDef, unknown>,
    init?: RequestInit,
  ): Promise<T> {
    const response = await this.fetchImpl(`${this.baseUrl}${path}`, {
      ...init,
      headers: {
        "content-type": "application/json",
        ...(init?.headers ?? {}),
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

  listArenas(signal?: AbortSignal): Promise<ShadowArena[]> {
    return this.request("/api/v1/shadow/arenas", ShadowArenaListSchema, {
      method: "GET",
      signal,
    });
  }

  createArena(
    payload: CreateShadowArenaPayload,
    signal?: AbortSignal,
  ): Promise<ShadowLeaderboardResponse> {
    return this.request("/api/v1/shadow/arenas", ShadowLeaderboardResponseSchema, {
      method: "POST",
      body: JSON.stringify(payload),
      signal,
    });
  }

  getLeaderboard(arenaId: string, signal?: AbortSignal): Promise<ShadowLeaderboardResponse> {
    return this.request(
      `/api/v1/shadow/arenas/${encodeURIComponent(arenaId)}`,
      ShadowLeaderboardResponseSchema,
      { method: "GET", signal },
    );
  }

  enrollWorkflow(
    arenaId: string,
    workflowId: string,
    signal?: AbortSignal,
  ): Promise<ShadowEntryView> {
    return this.request(
      `/api/v1/shadow/arenas/${encodeURIComponent(arenaId)}/entries`,
      ShadowEntryViewSchema,
      {
        method: "POST",
        body: JSON.stringify({ workflow_id: workflowId }),
        signal,
      },
    );
  }

  withdrawEntry(entryId: string, signal?: AbortSignal): Promise<ShadowEntryView> {
    return this.request(
      `/api/v1/shadow/entries/${encodeURIComponent(entryId)}`,
      ShadowEntryViewSchema,
      { method: "DELETE", signal },
    );
  }

  forkEntry(entryId: string, signal?: AbortSignal): Promise<ShadowEntryView> {
    return this.request(
      `/api/v1/shadow/entries/${encodeURIComponent(entryId)}/fork`,
      ShadowEntryViewSchema,
      { method: "POST", signal },
    );
  }

  tickArena(
    arenaId: string,
    options: { force_market_hours?: boolean; as_of_utc?: string } = {},
    signal?: AbortSignal,
  ): Promise<TickShadowArenaResponse> {
    return this.request(
      `/api/v1/shadow/arenas/${encodeURIComponent(arenaId)}/tick`,
      TickShadowArenaResponseSchema,
      {
        method: "POST",
        body: JSON.stringify({
          force_market_hours: options.force_market_hours ?? false,
          ...(options.as_of_utc ? { as_of_utc: options.as_of_utc } : {}),
        }),
        signal,
      },
    );
  }

  promoteEntry(
    entryId: string,
    payload: PromoteShadowEntryRequest,
    signal?: AbortSignal,
  ): Promise<PromoteShadowEntryResponse> {
    return this.request(
      `/api/v1/shadow/entries/${encodeURIComponent(entryId)}/promote`,
      PromoteShadowEntryResponseSchema,
      {
        method: "POST",
        body: JSON.stringify(payload),
        signal,
      },
    );
  }
}

export const defaultShadowApi = new ShadowArenaApiClient();
