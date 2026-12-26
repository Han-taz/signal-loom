import { compactDecimal, decimalSign, multiplyDecimal } from "@/lib/format";
import { orderCurrency } from "@/lib/risk-reason";
import { DecimalStringSchema, type Currency, type OrderSide, type SymbolId } from "@/lib/schemas";
import { isKoreanSymbol } from "@/lib/symbols";
import type { OrderRequest } from "@/lib/trading/order-desk";

/** Exactly what the fields hold. Text stays text until `readDraft` proves it is an order. */
export interface TicketDraft {
  side: OrderSide;
  orderKind: "limit" | "market";
  quantity: string;
  /** Limit price, or the price a market order is estimated with. */
  price: string;
  /** Set only while `price` is a quote the user has not touched. */
  priceAsOf: string | null;
  rationale: string;
  strategyId: string;
}

export const MANUAL_STRATEGY = "manual-dashboard";

export const EMPTY_DRAFT: TicketDraft = {
  side: "buy", orderKind: "limit", quantity: "", price: "", priceAsOf: null, rationale: "", strategyId: MANUAL_STRATEGY,
};

export type FieldProblem = "missing" | "not_number" | "not_positive" | "not_whole";

export function quantityProblem(raw: string): FieldProblem | null {
  const problem = priceProblem(raw);
  return problem ?? (compactDecimal(raw.trim()).includes(".") ? "not_whole" : null);
}

export function priceProblem(raw: string): FieldProblem | null {
  const value = raw.trim();
  if (!value) return "missing";
  if (!DecimalStringSchema.safeParse(value).success) return "not_number";
  return decimalSign(value) > 0 ? null : "not_positive";
}

export type ReadDraft =
  | { kind: "ready"; order: OrderRequest; total: string; currency: Currency }
  | { kind: "incomplete"; quantity: FieldProblem | null; price: FieldProblem | null };

export function readDraft(symbol: SymbolId, draft: TicketDraft): ReadDraft {
  const quantity = quantityProblem(draft.quantity);
  const price = priceProblem(draft.price);
  if (quantity || price) return { kind: "incomplete", quantity, price };
  const amount = draft.price.trim();
  const count = draft.quantity.trim();
  // The server takes market orders for Korean symbols only.
  const market = draft.orderKind === "market" && isKoreanSymbol(symbol);
  return {
    kind: "ready",
    currency: orderCurrency(symbol),
    total: multiplyDecimal(amount, count),
    order: {
      strategy_id: draft.strategyId.slice(0, 64),
      symbol,
      side: draft.side,
      quantity: count,
      spec: market ? { kind: "market" } : { kind: "limit", limit_price: amount },
      reference_price: amount,
      rationale: draft.rationale.trim().slice(0, 1000),
    },
  };
}
