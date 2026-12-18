import type { z } from "zod";

import { ApiRequestError, type FetchLike } from "@/lib/api";
import {
  CounterfactualReportSchema,
  DecisionReceiptDetailSchema,
  DecisionReceiptViewListSchema,
  type CounterfactualReport,
  type CounterfactualScenario,
  type DecisionReceiptDetail,
  type DecisionReceiptView,
  type OutcomeGroup,
} from "@/lib/receipt-schemas";
import { ApiErrorBodySchema } from "@/lib/schemas";

export interface ReceiptApiOptions {
  baseUrl?: string;
  fetchImpl?: FetchLike;
  signal?: AbortSignal;
}

export interface ListReceiptsParams extends ReceiptApiOptions {
  scheduleId?: string;
  workflowId?: string;
  symbol?: string;
  outcomeGroup?: OutcomeGroup;
  orderKey?: string;
  includeEvidence?: boolean;
  limit?: number;
}

export interface CounterfactualParams extends ReceiptApiOptions {
  windowDays?: number;
  scenario?: CounterfactualScenario;
  includeManualTrades?: boolean;
}

function resolveBaseUrl(override?: string): string {
  const raw = override ?? process.env.NEXT_PUBLIC_API_BASE_URL ?? "";
  return raw.replace(/\/+$/, "");
}

async function fetchTyped<T>(
  path: string,
  schema: z.ZodType<T, z.ZodTypeDef, unknown>,
  options?: ReceiptApiOptions,
): Promise<T> {
  const baseUrl = resolveBaseUrl(options?.baseUrl);
  const fetchImpl: FetchLike = options?.fetchImpl ?? ((input, init) => fetch(input, init));
  const response = await fetchImpl(`${baseUrl}${path}`, {
    method: "GET",
    headers: { "content-type": "application/json" },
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

export function listReceipts(params?: ListReceiptsParams): Promise<DecisionReceiptView[]> {
  const qs = new URLSearchParams();
  if (params?.scheduleId) qs.set("schedule_id", params.scheduleId);
  if (params?.workflowId) qs.set("workflow_id", params.workflowId);
  if (params?.symbol) qs.set("symbol", params.symbol);
  if (params?.outcomeGroup && params.outcomeGroup !== "all") {
    qs.set("outcome_group", params.outcomeGroup);
  }
  if (params?.orderKey) qs.set("order_key", params.orderKey);
  if (params?.includeEvidence === false) qs.set("include_evidence", "false");
  if (params?.limit !== undefined) qs.set("limit", String(params.limit));

  const query = qs.toString();
  const path = query ? `/api/v1/receipts?${query}` : "/api/v1/receipts";
  return fetchTyped(path, DecisionReceiptViewListSchema, params);
}

export function getReceiptDetail(
  receiptId: string,
  options?: ReceiptApiOptions,
): Promise<DecisionReceiptDetail> {
  return fetchTyped(
    `/api/v1/receipts/${encodeURIComponent(receiptId)}`,
    DecisionReceiptDetailSchema,
    options,
  );
}

export function getScheduleCounterfactual(
  scheduleId: string,
  params?: CounterfactualParams,
): Promise<CounterfactualReport> {
  const qs = new URLSearchParams();
  if (params?.windowDays !== undefined) qs.set("window_days", String(params.windowDays));
  if (params?.scenario) qs.set("scenario", params.scenario);
  if (params?.includeManualTrades !== undefined) {
    qs.set("include_manual_trades", params.includeManualTrades ? "true" : "false");
  }
  const query = qs.toString();
  const basePath = `/api/v1/schedules/${encodeURIComponent(scheduleId)}/counterfactual`;
  const path = query ? `${basePath}?${query}` : basePath;
  return fetchTyped(path, CounterfactualReportSchema, params);
}
