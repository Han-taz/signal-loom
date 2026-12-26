/** Whose shares a strategy sells, and what the owner has to know about it. */
import { z } from "zod";

import type { SignalLoomApiClient } from "@/lib/api";
import { addDecimal, compareDecimal, decimalSign, subtractDecimal } from "@/lib/format";
import type { AccountSnapshot, SymbolId } from "@/lib/schemas";
import { parseSymbolKey, symbolKey } from "@/lib/symbols";
import { ShareProtectionSchema, type ShareProtection, type StrategySchedule } from "@/lib/workflow-schemas";

export const OwnerNoticeSchema = z.object({
  notice_id: z.number().int(),
  kind: z.string(),
  severity: z.enum(["info", "warning", "critical"]),
  /** Korean. The server writes them for the phone. */
  title: z.string(),
  message: z.string(),
  details: z.record(z.string()),
  occurred_at_utc: z.string(),
  /** `no_channel`: nothing but this app can show it. */
  delivery: z.enum(["delivered", "pending", "dead_letter", "no_channel"]),
  seen: z.boolean(),
});
export type OwnerNotice = z.infer<typeof OwnerNoticeSchema>;
export const OwnerNoticesSchema = z.object({
  notices: z.array(OwnerNoticeSchema),
  changed_strategies: z.array(z.object({ workflow_id: z.string(), name: z.string() })),
  not_protected: z.array(ShareProtectionSchema),
  /** Markets whose order list the broker has not given for ten minutes or more, and since when. */
  order_lists_down: z.object({ kr: z.string().optional(), us: z.string().optional() }).default({}),
});
export type OwnerNotices = z.infer<typeof OwnerNoticesSchema>;

export const getOwnerNotices = (client: SignalLoomApiClient, signal?: AbortSignal): Promise<OwnerNotices> =>
  client.request("/api/v1/owner-notices?limit=500", OwnerNoticesSchema, { signal });

/** Only after the owner read them: the notice about the upgrade counts as told from then on. */
export const markNoticesSeen = (client: SignalLoomApiClient, ids: readonly number[]): Promise<OwnerNotices> =>
  client.request("/api/v1/owner-notices/seen", OwnerNoticesSchema, { method: "POST", body: JSON.stringify({ notice_ids: ids }) });

export const stateOwnShares = (client: SignalLoomApiClient, workflowId: string, symbol: SymbolId, shares: string, state: string): Promise<ShareProtection[]> =>
  client.request(`/api/v1/workflows/${encodeURIComponent(workflowId)}/own-shares`, z.array(ShareProtectionSchema), { method: "POST", body: JSON.stringify({ symbol, shares, state }) });

/** `code:SYMBOL` notices of a schedule. */
export function noticeSymbols(schedule: StrategySchedule, code: string): SymbolId[] {
  return (schedule.notices ?? []).flatMap((notice) => {
    const symbol = notice.startsWith(`${code}:`) ? parseSymbolKey(notice.slice(code.length + 1)) : null;
    return symbol ? [symbol] : [];
  });
}

/** Why a strategy does not send a sale that its rule wants. Codes of `StrategySchedule.notices`. */
export type SaleBlock = "sale_given_up" | "sale_waits" | "sale_withheld";
export const saleBlock = (schedule: StrategySchedule, key: string): SaleBlock | null =>
  (["sale_given_up", "sale_waits", "sale_withheld"] as const).find((code) => schedule.notices?.includes(`${code}:${key}`)) ?? null;

/** One stock of a strategy beside the account. `null` is something that could not be read. */
export interface StockShares {
  symbol: SymbolId;
  /** `all`: the strategy sells every share of the account, whoever bought them. */
  scope: "own" | "all";
  held: string | null;
  bought: string;
  /** What it may sell now. */
  guarded: string;
  /** Bought by the strategy, and perhaps sold by somebody else since. */
  disputed: string;
  /** In the account, and never sold by this strategy. */
  rest: string | null;
  reason: ShareProtection["reason"];
  block: SaleBlock | null;
  /** `ShareProtection.state`, empty for shares that the strategy did not buy. */
  state: string;
}

const heldOf = (account: AccountSnapshot | null, key: string) => account && (account.positions.find(({ symbol }) => symbolKey(symbol) === key)?.quantity ?? "0");
const orZero = (value: string) => decimalSign(value) < 0 ? "0" : value;

/** Every stock that the strategy holds, and those of its rule that only somebody else holds. */
export function sharesOf(schedule: StrategySchedule, traded: readonly SymbolId[], account: AccountSnapshot | null): StockShares[] {
  const holdings = new Map((schedule.holdings ?? []).map((holding) => [holding.symbol, holding]));
  const whole = new Set(schedule.whole_positions ?? []);
  const keys = new Set([...holdings.keys(), ...whole, ...traded.map(symbolKey)]);
  return [...keys].flatMap((key): StockShares[] => {
    const symbol = parseSymbolKey(key);
    if (!symbol) return [];
    const held = heldOf(account, key);
    const block = saleBlock(schedule, key);
    if (whole.has(key)) return held && decimalSign(held) > 0 ? [{ symbol, scope: "all", held, bought: held, guarded: held, disputed: "0", rest: "0", reason: null, block, state: "" }] : [];
    const holding = holdings.get(key);
    if (!holding && (!held || decimalSign(held) <= 0)) return [];
    const { bought, guarded, reason, state } = holding ?? { bought: "0", guarded: "0", reason: null, state: "" };
    return [{ symbol, scope: "own", held, bought, guarded, reason, block, state, disputed: orZero(subtractDecimal(bought, guarded)), rest: held && orZero(subtractDecimal(held, bought)) }];
  });
}

/** How many shares other strategies surely own. The server refuses to give them away. */
export const guardedByOthers = (schedules: readonly StrategySchedule[], workflowId: string, symbol: SymbolId): string => {
  const others = new Map(schedules.filter(({ workflow_id }) => workflow_id !== workflowId)
    .flatMap(({ holdings }) => (holdings ?? []).filter((holding) => holding.symbol === symbolKey(symbol)).map((holding) => [holding.strategy_id, holding.guarded])));
  return [...others.values()].reduce(addDecimal, "0");
};

export const isPartly = ({ bought, guarded }: Pick<ShareProtection, "bought" | "guarded">): boolean => compareDecimal(guarded, bought) < 0;
