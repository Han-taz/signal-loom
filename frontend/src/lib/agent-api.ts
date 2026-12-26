import { z } from "zod";

import {
  ActionOutcomeSchema, AgentStreamRecordSchema, AgentThreadSchema, ChangeSelectionSchema, ChangeSetSchema, GlossarySchema, SearchStatusSchema,
  SearchTestSchema, WatchListSchema, WatchSchema, type AgentAnswer, type AgentSelection, type AgentStep, type SearchProviderId,
  type WatchRequest,
} from "@/lib/agent-schemas";
import { ApiRequestError, type SignalLoomApiClient } from "@/lib/api";
import type { WorkflowGraph } from "@/lib/workflow-schemas";

/** The server keeps the chat, so earlier messages are not sent again. */
export interface AgentQuestion {
  message: string;
  page: string;
  locale: "ko" | "en";
  model: string | null;
  thread_id: string;
  /** The canvas exactly as the editor published it, because the server hashes it. */
  active_workflow: WorkflowGraph | null;
  selected_node_id: string | null;
  active_symbol: string | null;
  selection: AgentSelection | null;
}

const NothingSchema = z.null();
const id = encodeURIComponent;
const post = (body: unknown, signal?: AbortSignal): RequestInit => ({ method: "POST", body: JSON.stringify(body), signal });

/** Asks one question. `onStep` hears of each tool while the agent works. Aborting stops the model call. */
export async function askAgent(
  client: SignalLoomApiClient, question: AgentQuestion, onStep: (step: AgentStep) => void, signal: AbortSignal,
): Promise<AgentAnswer> {
  for await (const line of client.streamLines("/api/v1/copilot/stream", post(question, signal))) {
    const record = AgentStreamRecordSchema.safeParse(line);
    if (!record.success) {
      const type = z.object({ type: z.string() }).safeParse(line).data?.type;
      if (type === "done") throw new ApiRequestError(200, "schema_validation_failed", record.error.issues[0]?.message ?? "invalid answer");
      continue;
    }
    if (record.data.type === "step") onStep(record.data);
    else if (record.data.type === "error") throw new ApiRequestError(500, record.data.code, record.data.message);
    else return record.data;
  }
  throw new ApiRequestError(502, "answer_cut_off", "The connection closed before the answer was complete.");
}

export const getAgentThread = (client: SignalLoomApiClient, threadId: string) =>
  client.request(`/api/v1/copilot/threads/${id(threadId)}`, AgentThreadSchema);

type ChangeCall = "preview" | "apply";
/** Neither call saves the strategy. `apply` lets the server accept the returned graph as the next starting point. */
export const selectChanges = (client: SignalLoomApiClient, call: ChangeCall, setId: string, changeIds: string[], canvas: WorkflowGraph) =>
  client.request(`/api/v1/agent/change-sets/${id(setId)}/${call}`, ChangeSelectionSchema, post({ change_ids: changeIds, active_workflow: canvas }));

export const dropChanges = (client: SignalLoomApiClient, setId: string, changeIds: string[]) =>
  client.request(`/api/v1/agent/change-sets/${id(setId)}/drop`, ChangeSetSchema, post({ change_ids: changeIds }));

export const acceptProposal = (client: SignalLoomApiClient, proposalId: string) =>
  client.request(`/api/v1/agent/proposals/${id(proposalId)}/accept`, ActionOutcomeSchema, post({}));

export const discardProposal = (client: SignalLoomApiClient, proposalId: string) =>
  client.request(`/api/v1/agent/proposals/${id(proposalId)}/discard`, NothingSchema, post({}));

/** The words the chat understands. One table on the server serves the reader, the models and this list. */
export const getGlossary = (client: SignalLoomApiClient, signal?: AbortSignal) =>
  client.request("/api/v1/copilot/glossary", GlossarySchema, { signal });

export const getSearchStatus = (client: SignalLoomApiClient, signal?: AbortSignal) =>
  client.request("/api/v1/agent/search", SearchStatusSchema, { signal });

/** `null` turns web search off. An empty key deletes the stored one. */
export const connectSearch = (client: SignalLoomApiClient, provider: SearchProviderId | null, apiKey?: string) =>
  client.request("/api/v1/agent/search", SearchStatusSchema, {
    method: "PUT", body: JSON.stringify({ provider, ...(apiKey === undefined ? {} : { api_key: apiKey }) }),
  });

export const testSearch = (client: SignalLoomApiClient, provider: SearchProviderId, apiKey?: string) =>
  client.request("/api/v1/agent/search/test", SearchTestSchema, post({ provider, ...(apiKey ? { api_key: apiKey } : {}) }));

export const listWatches = (client: SignalLoomApiClient, signal?: AbortSignal) =>
  client.request("/api/v1/watches", WatchListSchema, { signal });

export const createWatch = (client: SignalLoomApiClient, watch: WatchRequest) =>
  client.request("/api/v1/watches", WatchSchema, post(watch));

export const updateWatch = (client: SignalLoomApiClient, watchId: string, watch: WatchRequest) =>
  client.request(`/api/v1/watches/${id(watchId)}`, WatchSchema, { method: "PATCH", body: JSON.stringify(watch) });

export const deleteWatch = (client: SignalLoomApiClient, watchId: string) =>
  client.request(`/api/v1/watches/${id(watchId)}`, NothingSchema, { method: "DELETE" });
