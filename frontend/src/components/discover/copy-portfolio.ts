import { parseScaled } from "@/lib/format";
import { symbolKey } from "@/lib/symbols";
import { WorkflowGraphSchema, type GuruHoldingChange, type GuruPortfolioSnapshot, type WorkflowGraph } from "@/lib/workflow-schemas";

/** 10% of equity each, inside the default limits per symbol and per buy. The rest stays cash. */
const MAX_WEIGHT_BP = 1000n;
const TOP = 5;

/** Listed shares still held. Options and rows without a known symbol cannot be bought here. */
export const canCopy = (holding: GuruHoldingChange): boolean =>
  holding.symbol !== null && holding.option_type === "" && holding.action !== "EXIT";

export function topHoldings(holdings: readonly GuruHoldingChange[]): { key: string; weight: string }[] {
  const chosen = holdings.filter(canCopy).slice(0, TOP).flatMap((holding) => {
    if (!holding.symbol) return [];
    const { value, scale } = parseScaled(holding.weight_pct);
    const bp = scale <= 2 ? value * 10n ** BigInt(2 - scale) : value / 10n ** BigInt(scale - 2);
    return [{ key: symbolKey(holding.symbol), bp: bp > 0n ? bp : 100n }];
  });
  const total = chosen.reduce((sum, { bp }) => sum + bp, 0n);
  return chosen.map(({ key, bp }) => {
    const share = (bp * 9000n) / total || 100n;
    return { key, weight: `0.${String(share < MAX_WEIGHT_BP ? share : MAX_WEIGHT_BP).padStart(4, "0")}` };
  });
}

export const copyWorkflowId = (guruId: string): string => `guru-${guruId}-top5`;

/** A rebalancing strategy that always asks before it orders. */
export function copyPortfolioGraph(snapshot: GuruPortfolioSnapshot, id: string, locale: "ko" | "en"): WorkflowGraph {
  const holdings = topHoldings(snapshot.holdings);
  return WorkflowGraphSchema.parse({
    schema_version: 1,
    id,
    name: locale === "ko" ? `${snapshot.guru.name_ko} 상위 ${holdings.length}종목 따라하기` : `${snapshot.guru.name_en} top ${holdings.length}`,
    description: `SEC 13F (${snapshot.report_date}) 기반 상위 종목 리밸런싱 (종목당 최대 10%, 나머지는 현금)`,
    execution_policy: "APPROVAL_REQUIRED",
    nodes: [{
      id: "rebalance", type: "rebalance_allocator",
      config: { target_weights: Object.fromEntries(holdings.map(({ key, weight }) => [key, weight])), drift_threshold: "0.02", order_kind: "market", own_shares_only: true },
      ui_position: { x: 320, y: 120 },
    }],
    edges: [],
  });
}
