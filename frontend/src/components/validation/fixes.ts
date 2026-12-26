import type { StrategyTabProps } from "@/components/strategy/strategy-tabs";
import type { QuantCheck } from "@/lib/quant";
import type { Copy } from "@/lib/quant-text";
import { addGuard } from "@/lib/rule-actions";
import { readRuleFlow } from "@/lib/rule-flow";
import { DEFAULT_COOLDOWN_BARS } from "@/lib/rule-text";
import { buildBlockCatalog } from "@/lib/workflow-blocks";
import { docFromGraph, updateConfig } from "@/lib/workflow-editor";
import type { WorkflowGraph } from "@/lib/workflow-schemas";

const COOLDOWN_BARS = 5;

/**
 * One change to the rule that speaks to a failed check, applied as one undo step and shown in the
 * rule. It is a thing to try, not a cure: the rule has to be tested again afterwards.
 */
export function quickFix(check: QuantCheck, graph: WorkflowGraph, edit: StrategyTabProps["edit"], showRule: StrategyTabProps["showRule"], t: Copy): { label: string; apply: () => void } | null {
  if (check.status !== "fail" && check.status !== "weak") return null;
  const catalog = buildBlockCatalog([]);
  const guard = graph.nodes.find(({ type }) => type === "position_guard");
  if (check.name === "reshuffle" && !guard?.config.stop_loss_pct) {
    const [chain, ...others] = readRuleFlow(docFromGraph(graph), catalog).chains;
    // With several buying paths it is not clear which one to protect.
    if (!chain || others.length > 0) return null;
    const planned = addGuard(docFromGraph(graph), catalog, chain, "stop_loss_pct");
    if (!planned) return null;
    return { label: t("7% 손절 넣기", "Add a 7% stop"), apply: () => {
      edit((doc) => addGuard(doc, catalog, chain, "stop_loss_pct")?.doc ?? doc);
      showRule(planned.id);
    } };
  }
  if (check.name === "costs" && guard && Number(guard.config.reentry_cooldown_bars ?? DEFAULT_COOLDOWN_BARS) < COOLDOWN_BARS) {
    return { label: t(`판 뒤 ${COOLDOWN_BARS}일 쉬기`, `Wait ${COOLDOWN_BARS} days after selling`), apply: () => {
      edit((doc) => updateConfig(doc, guard.id, { reentry_cooldown_bars: COOLDOWN_BARS }));
      showRule(guard.id);
    } };
  }
  return null;
}
