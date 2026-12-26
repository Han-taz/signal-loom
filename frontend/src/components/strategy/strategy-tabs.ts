import type { WorkflowEditor } from "@/components/strategy/use-workflow-editor";
import type { WorkflowGraph } from "@/lib/workflow-schemas";

/** What the strategy screen hands to its 검증 and 운용 tabs. */
export interface StrategyTabProps {
  readonly workflowId: string;
  /** The rule on screen, saved or not. Null while it cannot be written as a graph. */
  readonly graph: WorkflowGraph | null;
  /** The stored revision being edited, or 0 when it was never saved. */
  readonly revision: number;
  readonly dirty: boolean;
  /** Problems that stop the rule from running. */
  readonly errorCount: number;
  /** Saves the rule and says whether the server took it. */
  readonly save: () => Promise<boolean>;
  /** Changes the rule as one undo step, for one-click fixes. */
  readonly edit: WorkflowEditor["edit"];
  /** Opens the rule, at a block when one is named. */
  readonly showRule: (nodeId?: string) => void;
  /** Reads the schedules in the header again. */
  readonly refresh: () => Promise<void>;
}
