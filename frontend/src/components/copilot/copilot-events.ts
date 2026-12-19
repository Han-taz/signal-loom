import type { OrderDraftPayload } from "@/lib/a2ui-schemas";
import type { WorkflowGraph } from "@/lib/workflow-schemas";

export const COPILOT_CONTEXT_EVENT = "signalloom:copilot-context";
export const COPILOT_APPLY_GRAPH_EVENT = "signalloom:copilot-apply-graph";
export const COPILOT_FILL_ORDER_EVENT = "signalloom:copilot-fill-order";
export const COPILOT_WORKFLOW_DELETED_EVENT = "signalloom:copilot-workflow-deleted";
export const COPILOT_OPEN_EVENT = "signalloom:copilot-open";

export interface CopilotPageContext {
  page: "/" | "/studio" | "/gurus" | "/settings";
  activeWorkflow?: WorkflowGraph | null;
  activeWorkflowKey?: string;
  selectedNodeId?: string | null;
  activeSymbol?: string | null;
}

let latestContext: CopilotPageContext = { page: "/" };

export function getLatestCopilotContext(): CopilotPageContext {
  return latestContext;
}

export function publishCopilotContext(ctx: CopilotPageContext) {
  latestContext = ctx;
  if (typeof window !== "undefined") {
    window.dispatchEvent(new CustomEvent<CopilotPageContext>(COPILOT_CONTEXT_EVENT, { detail: ctx }));
  }
}

export function emitApplyGraph(graph: WorkflowGraph) {
  if (typeof window !== "undefined") {
    window.dispatchEvent(new CustomEvent<WorkflowGraph>(COPILOT_APPLY_GRAPH_EVENT, { detail: graph }));
  }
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
