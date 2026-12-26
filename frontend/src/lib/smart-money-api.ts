import { requestJson, sendJson } from "@/lib/http";
import {
  DisclosureTimeMachineResultSchema, SmartMoneyFeedResponseSchema,
  type DisclosureTimeMachineResult, type SmartMoneyEvent, type SmartMoneyFeedResponse,
} from "@/lib/smart-money-schemas";

const PAGE = "40";

export function listForm4Buys(options: { minAmountUsd: string; ticker?: string; refresh?: boolean }, signal?: AbortSignal): Promise<SmartMoneyFeedResponse> {
  const query = new URLSearchParams({ min_amount_usd: options.minAmountUsd, limit: PAGE, ...(options.ticker ? { ticker: options.ticker } : {}), ...(options.refresh ? { refresh: "true" } : {}) });
  return requestJson(`/smart-money/form4?${query}`, SmartMoneyFeedResponseSchema, { signal });
}

/** Asks the server to leave its built-in example filings out. */
export function listOpenDartFilings(options: { kind: "all" | "major" | "insider"; ticker?: string; refresh?: boolean }, signal?: AbortSignal): Promise<SmartMoneyFeedResponse> {
  const query = new URLSearchParams({ kind: options.kind, include_samples: "false", limit: PAGE, ...(options.ticker ? { ticker: options.ticker } : {}), ...(options.refresh ? { refresh: "true" } : {}) });
  return requestJson(`/smart-money/opendart?${query}`, SmartMoneyFeedResponseSchema, { signal });
}

export const runDisclosureTimeMachine = (event: SmartMoneyEvent, horizonDays: number, signal?: AbortSignal): Promise<DisclosureTimeMachineResult> =>
  requestJson("/smart-money/time-machine", DisclosureTimeMachineResultSchema, sendJson("POST", { events: [event], horizon_days: horizonDays }, signal));
