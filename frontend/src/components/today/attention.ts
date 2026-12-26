import type { HaltState } from "@/components/frame/use-trading-status";
import { compareDecimal, decimalSign, multiplyDecimal, parseScaled, ratio } from "@/lib/format";
import { isUnresolvedOrderStatus } from "@/lib/order-status";
import { noticeSymbols, type OwnerNotice, type OwnerNotices, type SaleBlock } from "@/lib/ownership";
import type { RiskConfig } from "@/lib/risk-schemas";
import type { AccountSnapshot, Balance, Currency, KillSwitchState, OrderRecord, PendingApproval, Position, SymbolId } from "@/lib/schemas";
import { parseSymbolKey, symbolKey } from "@/lib/symbols";
import type { PendingAttempt } from "@/lib/trading/order-desk";
import type { Resource } from "@/lib/trading/resource";
import type { Watch } from "@/lib/watches";
import type { ShareProtection, StrategySchedule } from "@/lib/workflow-schemas";

export interface NearLimit { limit: LimitKind; currency: Currency; reached: boolean; observed: string; cap: string; symbols: SymbolId[] }

/** What this list is built from. A name here is something a failed read leaves unknown. */
export type Source = "approvals" | "orders" | "schedules" | "account" | "limits" | "watches" | "notices";
export type LimitKind = "daily_loss" | "drawdown" | "symbol_weight";

export type AttentionItem =
  | { kind: "halted"; state: KillSwitchState }
  /** The server did not say whether trading is halted, so neither may be claimed. */
  | { kind: "halt_unknown"; last: KillSwitchState | null }
  /** Nothing is known about these sources, so their items may be missing. */
  | { kind: "unreadable"; sources: [Source, ...Source[]] }
  | { kind: "old"; source: Source; loadedAt: number }
  | { kind: "approval"; approval: PendingApproval }
  | { kind: "unresolved_order"; order: OrderRecord }
  /** Sent from this browser, and the server has no record of it yet. */
  | { kind: "unresolved_attempt"; attempt: PendingAttempt }
  /** `stopped`: the run failed. `rejected`: it ran and every order was refused. */
  | { kind: "strategy"; schedule: StrategySchedule; failure: "stopped" | "rejected" }
  /** What a strategy does not do for these stocks, although the owner may count on it. */
  | { kind: StopTrouble; schedule: StrategySchedule; symbols: SymbolId[] }
  /** The strategy sells only part of what it bought, or nothing for now. */
  | { kind: "disputed" | "being_checked"; schedule: StrategySchedule; symbol: SymbolId; holding: ShareProtection }
  /** The broker's order list cannot be read, so a stop may have to wait after a trade outside the app. */
  | { kind: "lists_down"; markets: ["kr" | "us", ...("kr" | "us")[]]; since: string }
  /** The account holds more than the strategy bought. Shown until the owner has read it. */
  | { kind: "partly_guarded"; schedule: StrategySchedule; symbols: SymbolId[]; noticeIds: number[] }
  /** A stored alert that needs its own row: something critical, or a change in what the stops do. */
  | { kind: "notice"; notice: OwnerNotice }
  /** All other alerts that reached nobody, newest first. */
  | { kind: "notices"; notices: OwnerNotice[] }
  /** All limits at or above 80%, in one item so that they never push other work off the screen. */
  | { kind: "limits"; near: NearLimit[] }
  /** A price or time condition was met and no notification channel exists. */
  | { kind: "watch"; watch: Watch };

type StopTrouble = SaleBlock | "unguarded";
/** Codes of `StrategySchedule.notices`, most urgent first. `null`: shown from other data. */
const NOTICE_CODES: Record<string, StopTrouble | null> = {
  sale_given_up: "sale_given_up",
  sale_waits: "sale_waits",
  sale_withheld: "sale_withheld",
  hand_bought_shares_not_guarded: "unguarded",
  shares_disputed: null,
  partly_guarded: null,
};

/** A stop that does not work, or a sale that is not sent. Above everything but the halt, and never folded away. */
export const STOP_NOT_WORKING: ReadonlySet<AttentionItem["kind"]> = new Set(["sale_given_up", "disputed", "sale_waits", "being_checked", "sale_withheld", "unguarded", "lists_down"]);

/** Alerts about something that has its own row while it lasts, or that the owner did himself. */
const SHOWN_ELSEWHERE: ReadonlySet<string> = new Set([
  "shares_not_protected", "order_list_unreadable", "sale_withheld", "hand_bought_shares_not_guarded", "partly_guarded", "order_unknown_submit",
  "schedule_approval_required", "schedule_halted", "watch_triggered", "kill_switch_changed", "kill_switch_blocked",
  "risk_limits_loosened", "hwm_reset",
]);
const OWN_ROW: ReadonlySet<string> = new Set(["own_shares_turned_on"]);

/** What a strategy that trades cannot sell now. */
export function stopTroubles(schedule: StrategySchedule): AttentionItem[] {
  if (!schedule.enabled || schedule.effective_execution_policy === "DRY_RUN") return [];
  const found = Object.entries(NOTICE_CODES).flatMap(([code, kind]): AttentionItem[] => {
    const symbols = kind ? noticeSymbols(schedule, code) : [];
    return kind && symbols.length > 0 ? [{ kind, schedule, symbols }] : [];
  });
  const waiting = new Set(noticeSymbols(schedule, "sale_waits").map(symbolKey));
  for (const holding of schedule.holdings ?? []) {
    const symbol = parseSymbolKey(holding.symbol);
    if (!symbol || !holding.reason) continue;
    if (holding.reason === "outside_sale") found.push({ kind: "disputed", schedule, symbol, holding });
    // The waiting sale already says that the account is being checked.
    else if (!waiting.has(holding.symbol)) found.push({ kind: "being_checked", schedule, symbol, holding });
  }
  return found;
}

/** Stored alerts that nobody has read. A warning that arrived on the phone is no work any more. */
function unreadNotices(stored: readonly OwnerNotice[], shown: readonly AttentionItem[]): AttentionItem[] {
  const givenUp = new Set(shown.flatMap((item) => item.kind === "sale_given_up" ? [item.schedule.workflow_id] : []));
  const unread = stored.filter(({ kind, severity, delivery, seen, details }) => !seen && !SHOWN_ELSEWHERE.has(kind)
    && (severity === "critical" || delivery !== "delivered") && !(kind === "sale_given_up" && givenUp.has(details.strategy_id ?? "")));
  const alone = (notice: OwnerNotice) => notice.severity === "critical" || OWN_ROW.has(notice.kind);
  const rest = unread.filter((notice) => !alone(notice));
  return [...unread.filter(alone).map((notice): AttentionItem => ({ kind: "notice", notice })), ...(rest.length > 0 ? [{ kind: "notices" as const, notices: rest }] : [])];
}

/** A limit counts as near from 80% of its value. */
const NEAR = "0.8";
const STOPPED: ReadonlySet<string> = new Set(["halted_node_error", "error"]);

function fraction(part: string, whole: string): string | null {
  if (decimalSign(whole) <= 0) return null;
  const a = parseScaled(part);
  const b = parseScaled(whole);
  const scale = Math.max(a.scale, b.scale);
  return ratio(a.value * 10n ** BigInt(scale - a.scale), b.value * 10n ** BigInt(scale - b.scale));
}

/** Same formulas as `Balance` in `domain/models.py`, which the server's limits use. */
export function dailyLoss({ daily_pnl, total_equity }: Balance): string {
  return decimalSign(daily_pnl) >= 0 ? "0" : fraction(daily_pnl.slice(1), total_equity) ?? "0";
}

export function drawdown({ peak_equity, total_equity }: Balance): string {
  if (compareDecimal(total_equity, peak_equity) >= 0) return "0";
  const kept = fraction(total_equity, peak_equity);
  if (kept === null) return "0";
  const { value, scale } = parseScaled(kept);
  return ratio(10n ** BigInt(scale) - value, 10n ** BigInt(scale));
}

export function symbolWeight(position: Position, account: AccountSnapshot): string | null {
  const equity = account.balances[position.currency]?.total_equity;
  return equity === undefined ? null : fraction(multiplyDecimal(position.quantity, position.last_price), equity);
}

const isNear = (observed: string, cap: string) => compareDecimal(observed, multiplyDecimal(cap, NEAR)) >= 0;

export function limitsNearBreach(account: AccountSnapshot, limits: RiskConfig): NearLimit[] {
  const items: NearLimit[] = [];
  for (const currency of ["KRW", "USD"] as const) {
    const balance = account.balances[currency];
    if (!balance) continue;
    const circuit = [["daily_loss", dailyLoss(balance), limits.max_daily_loss_pct], ["drawdown", drawdown(balance), limits.max_drawdown_pct]] as const;
    for (const [limit, observed, cap] of circuit) {
      if (isNear(observed, cap)) items.push({ limit, currency, observed, cap, reached: compareDecimal(observed, cap) >= 0, symbols: [] });
    }
    const heavy = account.positions
      .filter((position) => position.currency === currency)
      .flatMap((position) => {
        const weight = symbolWeight(position, account);
        return weight !== null && isNear(weight, limits.max_symbol_weight) ? [{ symbol: position.symbol, weight }] : [];
      })
      .sort((a, b) => compareDecimal(b.weight, a.weight));
    const top = heavy[0];
    if (top) {
      items.push({ limit: "symbol_weight", currency, observed: top.weight, cap: limits.max_symbol_weight,
        reached: compareDecimal(top.weight, limits.max_symbol_weight) >= 0, symbols: heavy.map(({ symbol }) => symbol) });
    }
  }
  return items;
}

/** Orders nobody has confirmed, from the server's records and from this browser, each once. */
export function unresolvedOrders(orders: readonly OrderRecord[], attempts: readonly PendingAttempt[]) {
  const recorded = new Set(orders.map(({ run_id }) => run_id));
  return {
    orders: orders.filter(({ status }) => isUnresolvedOrderStatus(status)),
    attempts: attempts.filter(({ state, intent }) => state === "unresolved" && !recorded.has(intent.run_id)),
  };
}

export interface AttentionInput {
  halt: HaltState;
  approvals: Resource<PendingApproval[]>;
  orders: Resource<OrderRecord[]>;
  attempts: readonly PendingAttempt[];
  schedules: Resource<StrategySchedule[]>;
  account: Resource<AccountSnapshot>;
  limits: Resource<{ active: RiskConfig }>;
  watches: Resource<{ watches: Watch[] }>;
  notices: Resource<OwnerNotices>;
}

export interface Attention {
  items: AttentionItem[];
  /** False while a source has never answered. An empty list then proves nothing. */
  complete: boolean;
}

/** Everything that needs the owner, most urgent first. */
export function buildAttention(input: AttentionInput): Attention {
  const items: AttentionItem[] = [];
  const read = <T>(resource: Resource<T>): T | null => resource.kind === "ready" || resource.kind === "stale" ? resource.data : null;
  const sources = [["approvals", input.approvals], ["orders", input.orders], ["schedules", input.schedules],
    ["account", input.account], ["limits", input.limits], ["watches", input.watches], ["notices", input.notices]] as const;

  if (input.halt.kind === "halted") items.push({ kind: "halted", state: input.halt.state });
  if (input.halt.kind === "unknown") items.push({ kind: "halt_unknown", last: input.halt.last });
  const stored = read(input.notices)?.notices ?? [];
  const troubles = (read(input.schedules) ?? []).flatMap(stopTroubles);
  const down = read(input.notices)?.order_lists_down ?? {};
  const [market, ...others] = (["kr", "us"] as const).filter((name) => down[name]);
  if (market && (read(input.schedules) ?? []).some((schedule) => schedule.enabled && schedule.effective_execution_policy !== "DRY_RUN")) {
    troubles.push({ kind: "lists_down", markets: [market, ...others], since: [market, ...others].map((name) => down[name]!).sort()[0]! });
  }
  for (const kind of STOP_NOT_WORKING) items.push(...troubles.filter((item) => item.kind === kind));
  const alerts = unreadNotices(stored, items);
  items.push(...alerts.filter(({ kind }) => kind === "notice"));
  const [unread, ...moreUnread] = sources.flatMap(([source, { kind }]) => kind === "error" ? [source] : []);
  if (unread) items.push({ kind: "unreadable", sources: [unread, ...moreUnread] });
  const approvals = [...read(input.approvals) ?? []].sort((a, b) => a.expires_at_utc.localeCompare(b.expires_at_utc));
  for (const approval of approvals) items.push({ kind: "approval", approval });

  const orders = read(input.orders);
  const unresolved = unresolvedOrders(orders ?? [], input.attempts);
  for (const order of unresolved.orders) items.push({ kind: "unresolved_order", order });
  for (const attempt of unresolved.attempts) items.push({ kind: "unresolved_attempt", attempt });

  for (const schedule of read(input.schedules) ?? []) {
    if (!schedule.enabled || !schedule.last_status) continue;
    if (STOPPED.has(schedule.last_status)) items.push({ kind: "strategy", schedule, failure: "stopped" });
    // An unconfirmed order also leaves an error on the run, and "refused" would be wrong for it.
    // A sale that waits was refused too, and has its own row.
    else if (schedule.last_status === "completed" && schedule.last_error && stopTroubles(schedule).length === 0 && orders && !unresolved.orders.some(({ strategy_id }) => strategy_id === schedule.workflow_id)) items.push({ kind: "strategy", schedule, failure: "rejected" });
  }
  for (const schedule of read(input.schedules) ?? []) {
    const symbols = schedule.enabled ? noticeSymbols(schedule, "partly_guarded") : [];
    const noticeIds = stored.filter(({ kind, seen, details }) => kind === "partly_guarded" && !seen && details.schedule_id === schedule.schedule_id).map(({ notice_id }) => notice_id);
    if (symbols.length > 0 && noticeIds.length > 0) items.push({ kind: "partly_guarded", schedule, symbols, noticeIds });
  }
  items.push(...alerts.filter(({ kind }) => kind === "notices"));
  const account = read(input.account);
  const limits = read(input.limits);
  const near = account && limits ? limitsNearBreach(account, limits.active) : [];
  if (near.length > 0) items.push({ kind: "limits", near });
  for (const [source, resource] of sources) if (resource.kind === "stale") items.push({ kind: "old", source, loadedAt: resource.loadedAt });
  for (const watch of read(input.watches)?.watches ?? []) {
    if (watch.status === "triggered" && watch.notice === "no_channel") items.push({ kind: "watch", watch });
  }
  return { items, complete: input.halt.kind !== "checking" && sources.every(([, { kind }]) => kind !== "loading") };
}
