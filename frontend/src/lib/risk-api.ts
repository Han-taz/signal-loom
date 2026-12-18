import type { z } from "zod";

import { ApiRequestError, type FetchLike } from "@/lib/api";
import {
  LossBudgetRecommendationSchema,
  LossBudgetRequestSchema,
  RiskLimitsResponseSchema,
  RiskLimitsUpdateRequestSchema,
  RiskXRayPreviewRequestSchema,
  RiskXRayPreviewResponseSchema,
  RiskXRayReportSchema,
  type LossBudgetRecommendation,
  type LossBudgetRequest,
  type RiskLimitsResponse,
  type RiskLimitsUpdateRequest,
  type RiskXRayPreviewRequest,
  type RiskXRayPreviewResponse,
  type RiskXRayReport,
} from "@/lib/risk-schemas";
import {
  AccountSnapshotSchema,
  ApiErrorBodySchema,
  type AccountSnapshot,
  type Currency,
} from "@/lib/schemas";

export class RiskApiClient {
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

  getRiskXRay(signal?: AbortSignal): Promise<RiskXRayReport> {
    return this.request("/api/v1/risk/xray", RiskXRayReportSchema, {
      method: "GET",
      signal,
    });
  }

  previewOrderRisk(
    payload: RiskXRayPreviewRequest,
    signal?: AbortSignal,
  ): Promise<RiskXRayPreviewResponse> {
    const validated = RiskXRayPreviewRequestSchema.parse(payload);
    return this.request("/api/v1/risk/xray/preview", RiskXRayPreviewResponseSchema, {
      method: "POST",
      body: JSON.stringify(validated),
      signal,
    });
  }

  calculateLossBudget(
    payload: LossBudgetRequest,
    signal?: AbortSignal,
  ): Promise<LossBudgetRecommendation> {
    const validated = LossBudgetRequestSchema.parse(payload);
    return this.request("/api/v1/risk/xray/budget", LossBudgetRecommendationSchema, {
      method: "POST",
      body: JSON.stringify(validated),
      signal,
    });
  }

  getRiskLimits(signal?: AbortSignal): Promise<RiskLimitsResponse> {
    return this.request("/api/v1/risk/limits", RiskLimitsResponseSchema, {
      method: "GET",
      signal,
    });
  }

  updateRiskLimits(
    payload: RiskLimitsUpdateRequest,
    signal?: AbortSignal,
  ): Promise<RiskLimitsResponse> {
    const validated = RiskLimitsUpdateRequestSchema.parse(payload);
    return this.request("/api/v1/risk/limits", RiskLimitsResponseSchema, {
      method: "POST",
      body: JSON.stringify(validated),
      signal,
    });
  }

  resetRiskLimits(
    reason = "reset-to-defaults",
    signal?: AbortSignal,
  ): Promise<RiskLimitsResponse> {
    return this.request("/api/v1/risk/limits/reset", RiskLimitsResponseSchema, {
      method: "POST",
      body: JSON.stringify({ reason }),
      signal,
    });
  }

  resetAccountHwm(
    currency: Currency,
    reason: string,
    signal?: AbortSignal,
  ): Promise<AccountSnapshot> {
    return this.request("/api/v1/risk/hwm/reset", AccountSnapshotSchema, {
      method: "POST",
      body: JSON.stringify({ currency, reason }),
      signal,
    });
  }
}

const defaultRiskClient = new RiskApiClient();

export function fetchRiskXRay(
  signal?: AbortSignal,
  client: RiskApiClient = defaultRiskClient,
): Promise<RiskXRayReport> {
  return client.getRiskXRay(signal);
}

export function previewOrderRisk(
  payload: RiskXRayPreviewRequest,
  signal?: AbortSignal,
  client: RiskApiClient = defaultRiskClient,
): Promise<RiskXRayPreviewResponse> {
  return client.previewOrderRisk(payload, signal);
}

export function calculateLossBudget(
  payload: LossBudgetRequest,
  signal?: AbortSignal,
  client: RiskApiClient = defaultRiskClient,
): Promise<LossBudgetRecommendation> {
  return client.calculateLossBudget(payload, signal);
}

export function fetchRiskLimits(
  signal?: AbortSignal,
  client: RiskApiClient = defaultRiskClient,
): Promise<RiskLimitsResponse> {
  return client.getRiskLimits(signal);
}

export function updateRiskLimits(
  payload: RiskLimitsUpdateRequest,
  signal?: AbortSignal,
  client: RiskApiClient = defaultRiskClient,
): Promise<RiskLimitsResponse> {
  return client.updateRiskLimits(payload, signal);
}

export function resetRiskLimits(
  reason = "reset-to-defaults",
  signal?: AbortSignal,
  client: RiskApiClient = defaultRiskClient,
): Promise<RiskLimitsResponse> {
  return client.resetRiskLimits(reason, signal);
}

export function resetAccountHwm(
  currency: Currency,
  reason: string,
  signal?: AbortSignal,
  client: RiskApiClient = defaultRiskClient,
): Promise<AccountSnapshot> {
  return client.resetAccountHwm(currency, reason, signal);
}
