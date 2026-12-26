import { z } from "zod";

import {
  CopilotActionResponseSchema,
  CopilotThreadDeleteResponseSchema,
  CopilotThreadSummaryListSchema,
  type CopilotActionResponse,
  type CopilotThreadSummary,
} from "@/lib/a2ui-schemas";
import {
  AIProvidersOverviewSchema,
  AISettingsPublicSchema,
  CodexDevicePendingSchema,
  CodexDeviceStatusSchema,
  ProviderConnectionTestResultSchema,
  ProviderStatusPublicSchema,
  type AIProviderId,
  type AIProvidersOverview,
  type AISettingsPublic,
  type CodexDevicePending,
  type CodexDeviceStatus,
  type ProviderConnectionTestResult,
  type ProviderCredentialsPatch,
  type ProviderStatusPublic,
} from "@/lib/ai-provider-schemas";
import {
  AccountSnapshotSchema,
  ApiErrorBodySchema,
  ApprovalExecuteResponseSchema,
  KillSwitchStateSchema,
  OrderIntentRequestSchema,
  OrderListSchema,
  OrderRecordSchema,
  PendingApprovalListSchema,
  PendingApprovalSchema,
  QuoteSchema,
  ReconciliationSummarySchema,
  SystemStatusSchema,
  type AccountSnapshot,
  type ApprovalExecuteResponse,
  type Exchange,
  type KillSwitchState,
  type OrderIntentRequest,
  type OutsideTrading,
  type OrderRecord,
  type PendingApproval,
  type Quote,
  type ReconciliationSummary,
  type SymbolId,
  type SystemStatus,
} from "@/lib/schemas";
import {
  BackfillJobSchema,
  BacktestResultSchema,
  GuruPortfolioSnapshotSchema,
  GuruProfileListSchema,
  LlmModelsResponseSchema,
  MarketBarsResponseSchema,
  NodeTypeDescriptorListSchema,
  ScheduleCreateRequestSchema,
  StrategyRunSummarySchema,
  StrategyScheduleListSchema,
  StrategyScheduleSchema,
  SymbolSearchResponseSchema,
  WorkflowDependenciesSchema,
  WorkflowGraphListSchema,
  WorkflowGraphSchema,
  WorkflowIssuesBodySchema,
  type BackfillJob,
  type BacktestResult,
  type BacktestRunRequest,
  type GuruPortfolioSnapshot,
  type GuruProfile,
  type LlmModelsResponse,
  type MarketBarsResponse,
  type NodeTypeDescriptor,
  type ScheduleCreateRequest,
  type StrategyRunSummary,
  type StrategySchedule,
  type SymbolSearchResponse,
  type WorkflowDependencies,
  type WorkflowGraph,
  type WorkflowServerIssue,
} from "@/lib/workflow-schemas";

export class ApiRequestError extends Error {
  readonly status: number;
  readonly code: string;
  readonly detail: string[] | string | null;
  readonly issues: readonly WorkflowServerIssue[];
  /** Filled for `outside_trading_unconfirmed` only. */
  readonly outsideStocks: readonly OutsideTrading[];

  constructor(
    status: number,
    code: string,
    message: string,
    detail: string[] | string | null = null,
    issues: readonly WorkflowServerIssue[] = [],
    outsideStocks: readonly OutsideTrading[] = [],
  ) {
    super(message);
    this.name = "ApiRequestError";
    this.status = status;
    this.code = code;
    this.detail = detail;
    this.issues = issues;
    this.outsideStocks = outsideStocks;
  }
}

export type FetchLike = typeof fetch;

function parseJson(text: string): unknown {
  try {
    return JSON.parse(text);
  } catch {
    return null;
  }
}

/** App errors carry a code. FastAPI's own refusals carry only `detail`, as text or as a list. */
const PlainRefusalSchema = z.object({ detail: z.union([z.string().transform((text) => [text]), z.array(z.object({ msg: z.string() })).transform((items) => items.map(({ msg }) => msg))]) });

export function errorFrom(status: number, body: unknown): ApiRequestError {
  const known = ApiErrorBodySchema.safeParse(body).data;
  if (known) {
    return new ApiRequestError(status, known.code, known.message, known.detail, WorkflowIssuesBodySchema.safeParse(body).data?.errors, known.outsideStocks);
  }
  const plain = PlainRefusalSchema.safeParse(body).data?.detail.join(" ");
  return new ApiRequestError(status, "http_error", plain || `Request failed with HTTP ${status}`);
}

export class SignalLoomApiClient {
  private readonly baseUrl: string;
  /** For the feature clients that still build their own requests. */
  readonly fetchImpl: FetchLike;

  constructor(baseUrl?: string, fetchImpl?: FetchLike) {
    const raw = baseUrl ?? process.env.NEXT_PUBLIC_API_BASE_URL ?? "";
    this.baseUrl = raw.replace(/\/+$/, "");
    this.fetchImpl = fetchImpl ?? ((input, init) => fetch(input, init));
  }

  /** Also used by the feature clients that live in their own files. */
  async request<T>(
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

    if (!response.ok) throw errorFrom(response.status, parsedJson);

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

  /** Yields each JSON line as it arrives. A refusal before the first line throws like `request`. */
  async *streamLines(path: string, init: RequestInit): AsyncGenerator<unknown> {
    const response = await this.fetchImpl(`${this.baseUrl}${path}`, { ...init, headers: { "content-type": "application/json" } });
    if (!response.ok) throw errorFrom(response.status, parseJson(await response.text()));
    if (!response.body) return;
    const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
    let rest = "";
    try {
      for (let part = await reader.read(); !part.done; part = await reader.read()) {
        const lines = (rest + part.value).split("\n");
        rest = lines.pop() ?? "";
        for (const line of lines) if (line.trim()) yield parseJson(line);
      }
      if (rest.trim()) yield parseJson(rest);
    } finally {
      await reader.cancel().catch(() => undefined);
    }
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

  getMarketBars(
    exchange: Exchange,
    ticker: string,
    limit = 120,
    refresh = false,
    signal?: AbortSignal,
  ): Promise<MarketBarsResponse> {
    const encodedTicker = encodeURIComponent(ticker.trim().toUpperCase());
    const qs = new URLSearchParams({
      limit: String(limit),
      ...(refresh ? { refresh: "true" } : {}),
    });
    return this.request(
      `/api/v1/market/bars/${exchange}/${encodedTicker}?${qs.toString()}`,
      MarketBarsResponseSchema,
      { method: "GET", signal },
    );
  }

  /** Every daily bar from `start` (YYYY-MM-DD) to today, oldest first. */
  getBarHistory(symbol: SymbolId, start: string, signal?: AbortSignal): Promise<MarketBarsResponse> {
    return this.request(
      `/api/v1/market/bars/${symbol.exchange}/${encodeURIComponent(symbol.ticker)}?${new URLSearchParams({ start }).toString()}`,
      MarketBarsResponseSchema,
      { method: "GET", signal },
    );
  }

  /** Repeating a request returns the same job. */
  startHistoryBackfill(symbols: readonly SymbolId[], start: string, signal?: AbortSignal): Promise<BackfillJob> {
    return this.request("/api/v1/market/history/backfill", BackfillJobSchema, {
      method: "POST", body: JSON.stringify({ symbols, start }), signal,
    });
  }

  getHistoryBackfill(jobId: string, signal?: AbortSignal): Promise<BackfillJob> {
    return this.request(`/api/v1/market/history/backfill/${encodeURIComponent(jobId)}`, BackfillJobSchema, { method: "GET", signal });
  }

  cancelHistoryBackfill(jobId: string, signal?: AbortSignal): Promise<BackfillJob> {
    return this.request(`/api/v1/market/history/backfill/${encodeURIComponent(jobId)}/cancel`, BackfillJobSchema, { method: "POST", signal });
  }

  searchSymbols(
    query: string,
    options?: {
      limit?: number;
      offset?: number;
      market?: "all" | "kr" | "us";
      assetType?: "all" | "stock" | "etf";
      useAi?: boolean;
      signal?: AbortSignal;
    },
  ): Promise<SymbolSearchResponse> {
    const qs = new URLSearchParams({
      q: query.trim(),
      limit: String(options?.limit ?? 20),
      ...(options?.offset ? { offset: String(options.offset) } : {}),
      ...(options?.market && options.market !== "all" ? { market: options.market } : {}),
      ...(options?.assetType && options.assetType !== "all" ? { asset_type: options.assetType } : {}),
      ...(options?.useAi ? { use_ai: "true" } : {}),
    });
    return this.request(
      `/api/v1/market/symbols/search?${qs.toString()}`,
      SymbolSearchResponseSchema,
      { method: "GET", signal: options?.signal },
    );
  }

  listGurus(signal?: AbortSignal): Promise<GuruProfile[]> {
    return this.request("/api/v1/gurus", GuruProfileListSchema, {
      method: "GET",
      signal,
    });
  }

  getGuruHoldings(
    guruId: string,
    options?: { refresh?: boolean; limit?: number; signal?: AbortSignal },
  ): Promise<GuruPortfolioSnapshot> {
    const qs = new URLSearchParams({
      limit: String(options?.limit ?? 40),
      ...(options?.refresh ? { refresh: "true" } : {}),
    });
    return this.request(
      `/api/v1/gurus/${encodeURIComponent(guruId)}/holdings?${qs.toString()}`,
      GuruPortfolioSnapshotSchema,
      { method: "GET", signal: options?.signal },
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

  resolveOrder(
    idempotencyKey: string,
    body: { reason: string; broker_order_id: string | null; ruled_out_broker_order_ids: string[] },
  ): Promise<OrderRecord> {
    return this.request(
      `/api/v1/orders/${encodeURIComponent(idempotencyKey)}/resolve`,
      OrderRecordSchema,
      { method: "POST", body: JSON.stringify(body) },
    );
  }

  reconcileOrders(signal?: AbortSignal): Promise<ReconciliationSummary> {
    return this.request(
      "/api/v1/orders/reconcile",
      ReconciliationSummarySchema,
      { method: "POST", signal },
    );
  }

  listPendingApprovals(signal?: AbortSignal): Promise<PendingApproval[]> {
    return this.request(
      "/api/v1/approvals?approval_status=pending&limit=50",
      PendingApprovalListSchema,
      { method: "GET", signal },
    );
  }

  approvePendingOrder(
    approvalId: string,
    reason = "",
    signal?: AbortSignal,
  ): Promise<ApprovalExecuteResponse> {
    return this.request(
      `/api/v1/approvals/${encodeURIComponent(approvalId)}/approve`,
      ApprovalExecuteResponseSchema,
      {
        method: "POST",
        body: JSON.stringify({ reason }),
        signal,
      },
    );
  }

  rejectPendingOrder(
    approvalId: string,
    reason = "",
    signal?: AbortSignal,
  ): Promise<PendingApproval> {
    return this.request(
      `/api/v1/approvals/${encodeURIComponent(approvalId)}/reject`,
      PendingApprovalSchema,
      {
        method: "POST",
        body: JSON.stringify({ reason }),
        signal,
      },
    );
  }

  listWorkflowNodeTypes(signal?: AbortSignal): Promise<NodeTypeDescriptor[]> {
    return this.request(
      "/api/v1/workflows/node-types",
      NodeTypeDescriptorListSchema,
      { method: "GET", signal },
    );
  }

  listLlmModels(refresh = false, signal?: AbortSignal): Promise<LlmModelsResponse> {
    const query = refresh ? "?refresh=true" : "";
    return this.request(
      `/api/v1/llm/models${query}`,
      LlmModelsResponseSchema,
      { method: "GET", signal },
    );
  }

  listWorkflows(signal?: AbortSignal): Promise<WorkflowGraph[]> {
    return this.request("/api/v1/workflows", WorkflowGraphListSchema, {
      method: "GET",
      signal,
    });
  }

  getWorkflow(workflowId: string, signal?: AbortSignal): Promise<WorkflowGraph> {
    return this.request(
      `/api/v1/workflows/${encodeURIComponent(workflowId)}`,
      WorkflowGraphSchema,
      { method: "GET", signal },
    );
  }

  getWorkflowDependencies(
    workflowId: string,
    signal?: AbortSignal,
  ): Promise<WorkflowDependencies> {
    return this.request(
      `/api/v1/workflows/${encodeURIComponent(workflowId)}/dependencies`,
      WorkflowDependenciesSchema,
      { method: "GET", signal },
    );
  }

  /**
   * With `expectedRevision`, the backend answers 409 `workflow_revision_conflict`
   * unless that is still the stored revision (0 means "must not exist yet"), and a
   * success stores `expectedRevision + 1`. Without it the save overwrites.
   */
  saveWorkflow(
    graph: WorkflowGraph,
    signal?: AbortSignal,
    expectedRevision?: number,
  ): Promise<WorkflowGraph> {
    const validated = WorkflowGraphSchema.parse(graph);
    const query = expectedRevision === undefined ? "" : `?expected_revision=${expectedRevision}`;
    return this.request(`/api/v1/workflows${query}`, WorkflowGraphSchema, {
      method: "POST",
      body: JSON.stringify(validated),
      signal,
    });
  }

  async deleteWorkflow(
    workflowId: string,
    signal?: AbortSignal,
  ): Promise<void> {
    const response = await this.fetchImpl(
      `${this.baseUrl}/api/v1/workflows/${encodeURIComponent(workflowId)}`,
      { method: "DELETE", signal },
    );
    if (!response.ok) {
      const rawText = await response.text();
      let message = `Request failed with HTTP ${response.status}`;
      let code = "http_error";
      if (rawText.length > 0) {
        try {
          const parsed = ApiErrorBodySchema.safeParse(JSON.parse(rawText));
          if (parsed.success) {
            code = parsed.data.code;
            message = parsed.data.message;
          }
        } catch {
          // Non-JSON error body
        }
      }
      throw new ApiRequestError(response.status, code, message);
    }
  }

  runBacktest(
    payload: BacktestRunRequest,
    signal?: AbortSignal,
  ): Promise<BacktestResult> {
    return this.request("/api/v1/backtests/run", BacktestResultSchema, {
      method: "POST",
      body: JSON.stringify(payload),
      signal,
    });
  }

  listSchedules(signal?: AbortSignal): Promise<StrategySchedule[]> {
    return this.request("/api/v1/schedules", StrategyScheduleListSchema, {
      method: "GET",
      signal,
    });
  }

  saveSchedule(
    payload: ScheduleCreateRequest,
    signal?: AbortSignal,
  ): Promise<StrategySchedule> {
    const validated = ScheduleCreateRequestSchema.parse(payload);
    return this.request("/api/v1/schedules", StrategyScheduleSchema, {
      method: "POST",
      body: JSON.stringify(validated),
      signal,
    });
  }

  toggleSchedule(
    scheduleId: string,
    enabled: boolean,
    confirmOutsideTrading = false,
    signal?: AbortSignal,
  ): Promise<StrategySchedule> {
    return this.request(
      `/api/v1/schedules/${encodeURIComponent(scheduleId)}/toggle`,
      StrategyScheduleSchema,
      {
        method: "POST",
        body: JSON.stringify({ enabled, ...(confirmOutsideTrading && { confirm_outside_trading: true }) }),
        signal,
      },
    );
  }

  runScheduleNow(
    scheduleId: string,
    forceMarketHours = true,
    confirmOutsideTrading = false,
    signal?: AbortSignal,
  ): Promise<StrategyRunSummary> {
    return this.request(
      `/api/v1/schedules/${encodeURIComponent(scheduleId)}/run-now`,
      StrategyRunSummarySchema,
      {
        method: "POST",
        body: JSON.stringify({ force_market_hours: forceMarketHours, ...(confirmOutsideTrading && { confirm_outside_trading: true }) }),
        signal,
      },
    );
  }

  async deleteSchedule(
    scheduleId: string,
    signal?: AbortSignal,
  ): Promise<void> {
    const response = await this.fetchImpl(
      `${this.baseUrl}/api/v1/schedules/${encodeURIComponent(scheduleId)}`,
      { method: "DELETE", signal },
    );
    if (!response.ok) {
      throw new ApiRequestError(
        response.status,
        "http_error",
        `Request failed with HTTP ${response.status}`,
      );
    }
  }

  listAiProviders(
    refresh = false,
    signal?: AbortSignal,
  ): Promise<AIProvidersOverview> {
    const query = refresh ? "?refresh=true" : "";
    return this.request(
      `/api/v1/ai/providers${query}`,
      AIProvidersOverviewSchema,
      { method: "GET", signal },
    );
  }

  updateAiProviderCredentials(
    providerId: AIProviderId,
    patch: ProviderCredentialsPatch,
    signal?: AbortSignal,
  ): Promise<ProviderStatusPublic> {
    return this.request(
      `/api/v1/ai/providers/${encodeURIComponent(providerId)}/credentials`,
      ProviderStatusPublicSchema,
      { method: "PUT", body: JSON.stringify(patch), signal },
    );
  }

  testAiProviderConnection(
    providerId: AIProviderId,
    candidate?: ProviderCredentialsPatch,
    signal?: AbortSignal,
  ): Promise<ProviderConnectionTestResult> {
    return this.request(
      `/api/v1/ai/providers/${encodeURIComponent(providerId)}/test`,
      ProviderConnectionTestResultSchema,
      {
        method: "POST",
        body: candidate ? JSON.stringify(candidate) : undefined,
        signal,
      },
    );
  }

  updateAiSettings(
    defaultModel: string | null,
    signal?: AbortSignal,
  ): Promise<AISettingsPublic> {
    return this.request("/api/v1/ai/settings", AISettingsPublicSchema, {
      method: "PUT",
      body: JSON.stringify({ default_model: defaultModel }),
      signal,
    });
  }

  getCodexDeviceStatus(signal?: AbortSignal): Promise<CodexDeviceStatus> {
    return this.request("/api/v1/ai/providers/codex/device", CodexDeviceStatusSchema, {
      method: "GET",
      signal,
    });
  }

  startCodexDeviceSignIn(signal?: AbortSignal): Promise<CodexDevicePending> {
    return this.request(
      "/api/v1/ai/providers/codex/device/start",
      CodexDevicePendingSchema,
      { method: "POST", body: "{}", signal },
    );
  }

  cancelCodexDeviceSignIn(signal?: AbortSignal): Promise<CodexDeviceStatus> {
    return this.request(
      "/api/v1/ai/providers/codex/device/cancel",
      CodexDeviceStatusSchema,
      { method: "POST", body: "{}", signal },
    );
  }

  signOutCodexDevice(signal?: AbortSignal): Promise<CodexDeviceStatus> {
    return this.request("/api/v1/ai/providers/codex/device", CodexDeviceStatusSchema, {
      method: "DELETE",
      signal,
    });
  }

  sendCopilotAction(
    payload: {
      action: {
        version: "1.0";
        name: string;
        surfaceId: string;
        sourceComponentId: string;
        timestamp: string;
        context: Record<string, unknown>;
      };
      locale: "ko" | "en";
      thread_id?: string | null;
      active_workflow?: WorkflowGraph | null;
    },
    signal?: AbortSignal,
  ): Promise<CopilotActionResponse> {
    return this.request("/api/v1/copilot/action", CopilotActionResponseSchema, {
      method: "POST",
      body: JSON.stringify(payload),
      signal,
    });
  }

  listCopilotThreads(limit = 30, signal?: AbortSignal): Promise<CopilotThreadSummary[]> {
    return this.request(
      `/api/v1/copilot/threads?limit=${encodeURIComponent(String(limit))}`,
      CopilotThreadSummaryListSchema,
      { method: "GET", signal },
    );
  }

  deleteCopilotThread(
    threadId: string,
    signal?: AbortSignal,
  ): Promise<{ deleted: boolean; thread_id: string }> {
    return this.request(
      `/api/v1/copilot/threads/${encodeURIComponent(threadId)}`,
      CopilotThreadDeleteResponseSchema,
      { method: "DELETE", signal },
    );
  }
}
