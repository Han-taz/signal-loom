import type { OrderDraftPayload } from "@/lib/a2ui-schemas";
import type { WorkflowGraph } from "@/lib/workflow-schemas";

export const COPILOT_CONTEXT_EVENT = "signalloom:copilot-context";
export const COPILOT_APPLY_GRAPH_EVENT = "signalloom:copilot-apply-graph";
export const COPILOT_FILL_ORDER_EVENT = "signalloom:copilot-fill-order";
export const COPILOT_WORKFLOW_DELETED_EVENT = "signalloom:copilot-workflow-deleted";
export const COPILOT_OPEN_EVENT = "signalloom:copilot-open";
export const COPILOT_THREAD_SYNC_EVENT = "signalloom:copilot-thread-sync";

export interface CopilotThreadSyncDetail {
  sourceId: string;
  activeThreadId: string | null;
}

const STORAGE_PREFIX = "signalloom.copilot.";

export function readCopilotPref(key: "activeThreadId" | "selectedModel" | "draftInput"): string {
  try {
    if (typeof window === "undefined" || !window.localStorage) return "";
    return window.localStorage.getItem(`${STORAGE_PREFIX}${key}`) ?? "";
  } catch {
    return "";
  }
}

export function writeCopilotPref(
  key: "activeThreadId" | "selectedModel" | "draftInput",
  value: string,
): void {
  try {
    if (typeof window === "undefined" || !window.localStorage) return;
    if (!value) window.localStorage.removeItem(`${STORAGE_PREFIX}${key}`);
    else window.localStorage.setItem(`${STORAGE_PREFIX}${key}`, value);
  } catch {
    // Ignore storage quota or restricted-context errors
  }
}

export function emitCopilotThreadSync(detail: CopilotThreadSyncDetail) {
  if (typeof window !== "undefined") {
    window.dispatchEvent(
      new CustomEvent<CopilotThreadSyncDetail>(COPILOT_THREAD_SYNC_EVENT, { detail }),
    );
  }
}

export interface CopilotPageContext {
  page: "/" | "/studio" | "/gurus" | "/settings";
  activeWorkflow?: WorkflowGraph | null;
  activeWorkflowKey?: string;
  selectedNodeId?: string | null;
  activeSymbol?: string | null;
}

let latestContext: CopilotPageContext = { page: "/" };
/** Graph applied from another page; handed over once the Studio mounts. */
let pendingGraph: WorkflowGraph | null = null;

export function getLatestCopilotContext(): CopilotPageContext {
  return latestContext;
}

export function publishCopilotContext(ctx: CopilotPageContext) {
  latestContext = ctx;
  if (typeof window !== "undefined") {
    window.dispatchEvent(new CustomEvent<CopilotPageContext>(COPILOT_CONTEXT_EVENT, { detail: ctx }));
    // The Studio publishes its context before it subscribes to the apply event in the same commit.
    if (ctx.page === "/studio" && pendingGraph) queueMicrotask(deliverPendingGraph);
  }
}

function deliverPendingGraph() {
  if (!pendingGraph) return;
  const graph = pendingGraph;
  pendingGraph = null;
  dispatchApplyGraph(graph);
}

function dispatchApplyGraph(graph: WorkflowGraph) {
  window.dispatchEvent(new CustomEvent<WorkflowGraph>(COPILOT_APPLY_GRAPH_EVENT, { detail: graph }));
}

/** Loads `graph` into the Studio canvas. Returns false when it waits for the Studio to open. */
export function emitApplyGraph(graph: WorkflowGraph): boolean {
  if (typeof window === "undefined") return false;
  if (window.location.pathname.startsWith("/studio")) {
    dispatchApplyGraph(graph);
    return true;
  }
  pendingGraph = graph;
  return false;
}

export function emitFillOrderDraft(draft: OrderDraftPayload) {
  if (typeof window !== "undefined") {
    window.dispatchEvent(new CustomEvent<OrderDraftPayload>(COPILOT_FILL_ORDER_EVENT, { detail: draft }));
  }
}

export function emitWorkflowDeleted(workflowId: string) {
  if (typeof window !== "undefined") {
    window.dispatchEvent(new CustomEvent<string>(COPILOT_WORKFLOW_DELETED_EVENT, { detail: workflowId }));
  }
}

export function emitOpenCopilot(initialPrompt?: string) {
  if (typeof window !== "undefined") {
    window.dispatchEvent(new CustomEvent<{ initialPrompt?: string }>(COPILOT_OPEN_EVENT, { detail: { initialPrompt } }));
  }
}
