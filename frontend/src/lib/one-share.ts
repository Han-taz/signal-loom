/** Whether the money that a strategy may use for one purchase buys a single share. */
import { compareDecimal, multiplyDecimal } from "@/lib/format";
import { SymbolSchema, type SymbolId } from "@/lib/schemas";

/** A block of a saved graph or of the rule that is being edited. */
export interface RuleNode {
  readonly id: string;
  readonly type: string;
  readonly config: Readonly<Record<string, unknown>>;
}

export interface OneShareSize {
  readonly symbol: SymbolId;
  /** The share of the account for one purchase, or null when the rule names a number of shares. */
  readonly fraction: string | null;
}

export interface OneShareProblem {
  readonly price: string;
  /** What one purchase may cost. */
  readonly budget: string;
  /** The rule's own size, or the per-order limit of the account. */
  readonly by: "size" | "order_limit";
}

/** What a rule for one stock buys and how much of the account it uses. Null for any other strategy. */
export function oneShareSize(rule: readonly RuleNode[]): OneShareSize | null {
  const sizers = rule.filter(({ type }) => type === "position_sizer");
  if (sizers.length !== 1) return null;
  const nodes = new Map(rule.map((node) => [node.id, node]));
  // Follow the signal back to the price block of the traded stock.
  let node = sizers[0];
  for (let step = 0; node && step < rule.length; step += 1) {
    if (node.type === "ohlcv_data") {
      const symbol = SymbolSchema.safeParse(node.config.symbol);
      if (!symbol.success) return null;
      const { sizing_mode: mode, equity_fraction: whole, tranche_fraction: part } = sizers[0]!.config;
      const fraction = mode === "fixed_qty" ? null : mode === "tranche_of_equity" ? part : whole;
      return mode === "volatility_target" ? null : { symbol: symbol.data, fraction: fraction == null ? null : String(fraction) };
    }
    const { config } = node;
    node = nodes.get(String(config.signal_node_id ?? config.primary_node_id ?? config.source_node_id ?? config.left_node_id));
  }
  return null;
}

export function oneShareProblem(size: OneShareSize, price: string, equity: string, orderLimit: string | null): OneShareProblem | null {
  const own = size.fraction === null ? null : multiplyDecimal(equity, size.fraction);
  const limited = orderLimit !== null && (own === null || compareDecimal(orderLimit, own) < 0);
  const budget = limited ? orderLimit : own;
  if (budget === null || compareDecimal(price, budget) <= 0) return null;
  return { price, budget, by: limited ? "order_limit" : "size" };
}
