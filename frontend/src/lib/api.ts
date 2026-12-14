import type { z } from "zod";

import {
  AccountSnapshotSchema,
  ApiErrorBodySchema,
  KillSwitchStateSchema,
  OrderIntentRequestSchema,
  OrderListSchema,
  OrderRecordSchema,
  QuoteSchema,
  SystemStatusSchema,
  type AccountSnapshot,
  type Exchange,
  type KillSwitchState,
  type OrderIntentRequest,
  type OrderRecord,
  type Quote,
  type SystemStatus,
} from "@/lib/schemas";

export class ApiRequestError extends Error {
  readonly status: number;
  readonly code: string;
  readonly detail: string[] | string | null;

  constructor(
    status: number,
    code: string,
    message: string,
    detail: string[] | string | null = null,
  ) {
    super(message);
    this.name = "ApiRequestError";
    this.status = status;
    this.code = code;
    this.detail = detail;
  }
}

export type FetchLike = typeof fetch;

export class SignalLoomApiClient {
  private readonly baseUrl: string;
  private readonly fetchImpl: FetchLike;

  constructor(baseUrl?: string, fetchImpl?: FetchLike) {
    const raw =
      baseUrl ??
      process.env.NEXT_PUBLIC_API_BASE_URL ??
      "http://127.0.0.1:8000";
    this.baseUrl = raw.replace(/\/+$/, "");
    this.fetchImpl = fetchImpl ?? ((input, init) => fetch(input, init));
  }

  private async request<T>(
    path: string,
    schema: z.ZodType<T>,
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

  getSystemStatus(signal?: AbortSignal): Promise<SystemStatus> {
    return this.request("/api/v1/system/status", SystemStatusSchema, {
      method: "GET",
      signal,
    });
  }

  setKillSwitch(
    active: boolean,
    reason: string,
    signal?: AbortSignal,
  ): Promise<KillSwitchState> {
    return this.request("/api/v1/risk/kill-switch", KillSwitchStateSchema, {
      method: "POST",
      body: JSON.stringify({ active, reason }),
      signal,
    });
  }

  getAccountSummary(signal?: AbortSignal): Promise<AccountSnapshot> {
    return this.request("/api/v1/account/summary", AccountSnapshotSchema, {
      method: "GET",
      signal,
    });
  }

  getQuote(
    exchange: Exchange,
    ticker: string,
    signal?: AbortSignal,
  ): Promise<Quote> {
    const encodedTicker = encodeURIComponent(ticker.trim().toUpperCase());
    return this.request(
      `/api/v1/quotes/${exchange}/${encodedTicker}`,
      QuoteSchema,
      { method: "GET", signal },
    );
  }

  listOrders(limit = 50, signal?: AbortSignal): Promise<OrderRecord[]> {
    return this.request(`/api/v1/orders?limit=${limit}`, OrderListSchema, {
      method: "GET",
      signal,
    });
  }

  submitOrderIntent(
    intent: OrderIntentRequest,
    signal?: AbortSignal,
  ): Promise<OrderRecord> {
    const validatedInput = OrderIntentRequestSchema.parse(intent);
    return this.request("/api/v1/orders/intents", OrderRecordSchema, {
      method: "POST",
      body: JSON.stringify(validatedInput),
      signal,
    });
  }

  cancelOrder(
    idempotencyKey: string,
    signal?: AbortSignal,
  ): Promise<OrderRecord> {
    return this.request(
      `/api/v1/orders/${encodeURIComponent(idempotencyKey)}/cancel`,
      OrderRecordSchema,
      { method: "POST", signal },
    );
  }
}
