import type { z } from "zod";

import { ApiRequestError, type FetchLike } from "@/lib/api";
import {
  EvidenceSnapshotSchema,
  RadarBriefingDeliveryResultSchema,
  RadarBriefingResponseSchema,
  RadarScanTriggerResponseSchema,
  type EvidenceSnapshot,
  type RadarBriefingDeliveryResult,
  type RadarBriefingResponse,
  type RadarMarketFilter,
  type RadarScanScope,
  type RadarScanTriggerResponse,
  type RadarSignalKind,
} from "@/lib/radar-schemas";
import { ApiErrorBodySchema } from "@/lib/schemas";

export interface RadarRequestOptions {
  baseUrl?: string;
  fetchImpl?: FetchLike;
  signal?: AbortSignal;
}

function resolveBaseUrl(baseUrl?: string): string {
  const raw = baseUrl ?? process.env.NEXT_PUBLIC_API_BASE_URL ?? "";
  return raw.replace(/\/+$/, "");
}

async function radarRequest<T>(
  path: string,
  schema: z.ZodType<T, z.ZodTypeDef, unknown>,
  options?: RadarRequestOptions,
  init?: RequestInit,
): Promise<T> {
  const fetchFn: FetchLike =
    options?.fetchImpl ?? ((input, reqInit) => fetch(input, reqInit));
  const response = await fetchFn(`${resolveBaseUrl(options?.baseUrl)}${path}`, {
    ...init,
    signal: options?.signal ?? init?.signal,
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

export function getRadarBriefing(
  options?: RadarRequestOptions & {
    market?: RadarMarketFilter;
    signalKind?: RadarSignalKind;
    limit?: number;
  },
): Promise<RadarBriefingResponse> {
  const qs = new URLSearchParams();
  if (options?.market && options.market !== "all") {
    qs.set("market", options.market);
  }
  if (options?.signalKind) {
    qs.set("signal_kind", options.signalKind);
  }
  if (options?.limit !== undefined) {
    qs.set("limit", String(options.limit));
  }
  const suffix = qs.toString() ? `?${qs.toString()}` : "";
  return radarRequest(
    `/api/v1/radar/briefing${suffix}`,
    RadarBriefingResponseSchema,
    options,
    { method: "GET" },
  );
}

export function triggerRadarScan(
  options?: RadarRequestOptions & {
    scope?: RadarScanScope;
    refresh?: boolean;
  },
): Promise<RadarScanTriggerResponse> {
  return radarRequest(
    "/api/v1/radar/scan",
    RadarScanTriggerResponseSchema,
    options,
    {
      method: "POST",
      body: JSON.stringify({
        scope: options?.scope ?? "tier1",
        refresh: options?.refresh ?? false,
      }),
    },
  );
}

export function getEvidenceSnapshot(
  evidenceHash: string,
  options?: RadarRequestOptions,
): Promise<EvidenceSnapshot> {
  const encoded = encodeURIComponent(evidenceHash.trim());
  return radarRequest(
    `/api/v1/radar/evidence/${encoded}`,
    EvidenceSnapshotSchema,
    options,
    { method: "GET" },
  );
}

export function sendTestRadarBriefing(
  options?: RadarRequestOptions,
): Promise<RadarBriefingDeliveryResult> {
  return radarRequest(
    "/api/v1/radar/briefing/send-test",
    RadarBriefingDeliveryResultSchema,
    options,
    { method: "POST" },
  );
}
