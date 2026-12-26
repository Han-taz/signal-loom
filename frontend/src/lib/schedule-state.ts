/** What a schedule is doing, why it stopped, and where its stops are. No I/O. */
import { compareDecimal, decimalSign, multiplyDecimal, subtractDecimal } from "@/lib/format";
import type { Copy } from "@/lib/quant-text";
import { humanizeRiskReasons } from "@/lib/risk-reason";
import { SymbolSchema, type AccountSnapshot, type Currency, type SymbolId } from "@/lib/schemas";
import { sameSymbol, symbolKey } from "@/lib/symbols";
import type { ExecutionPolicy, StrategySchedule, WorkflowGraph } from "@/lib/workflow-schemas";

const STRICTNESS: Record<ExecutionPolicy, number> = { AUTO: 0, APPROVAL_REQUIRED: 1, DRY_RUN: 2 };
/** The server applies the stricter of the two (`scheduler/service.py`). */
export const permissionInForce = (rule: ExecutionPolicy, schedule: ExecutionPolicy): ExecutionPolicy =>
  STRICTNESS[rule] >= STRICTNESS[schedule] ? rule : schedule;

/** One schedule per strategy, and the same ID on every try, so a retry cannot start it twice. */
export function paperScheduleId(workflowId: string): string {
  const id = `paper-${workflowId}`;
  if (id.length <= 64) return id;
  let hash = 0x811c9dc5;
  for (const char of workflowId) hash = Math.imul(hash ^ char.codePointAt(0)!, 0x01000193) >>> 0;
  return `${id.slice(0, 55)}-${hash.toString(16).padStart(8, "0")}`;
}

/** Server jobs of these kinds run once per trading date, whatever the interval. */
export const runsOnceADay = (graph: WorkflowGraph): boolean => graph.nodes.some(({ type }) => type === "universe_rank");

export interface StopCause {
  cause: string;
  /** What happens to shares it holds. */
  holdings: string;
  next: string;
  action: "resume" | "rule" | "retry" | "none";
}

/** Null while the last run went as planned. A closed market is not a problem. */
export function stopCause(schedule: StrategySchedule, currency: Currency, t: Copy, locale: "ko" | "en", blockName: (nodeId: string) => string | null = () => null): StopCause | null {
  const { enabled, last_error: error, last_status: status } = schedule;
  const unattended = t("보유한 종목은 그대로 남고, 이 전략의 손절·익절도 멈춰 있습니다.", "Holdings stay, and this strategy's own stops and targets are not running either.");
  if (error?.startsWith("kill_switch_active") || status === "blocked_kill_switch") {
    return { cause: t("전체 정지가 켜져 있어 실행하지 않았습니다.", "Trading was halted, so it did not run."), holdings: unattended,
      next: t("정지한 이유가 풀렸다면 위쪽 막대에서 거래를 다시 시작하세요.", "If the reason is gone, resume trading in the top bar."), action: "none" };
  }
  // The server names the block by its ID, which means nothing to the owner.
  const blockId = /^node_\w+:([\w-]+)/.exec(error ?? "")?.[1];
  const block = blockId ? blockName(blockId) : null;
  // A run with a failed block still sells what the other blocks can decide, and buys nothing.
  const sellsOnly = t("이번 확인에서는 새로 사지 않았습니다. 이 블록이 필요 없는 손절과 매도는 그대로 확인했습니다.", "It bought nothing in this check. Stops and sales that do not need this block were still checked.");
  if (error?.startsWith("node_timeout")) {
    return { cause: block ? t(`시세나 잔고를 제때 받지 못해 ‘${block}’ 블록에서 멈췄습니다.`, `Prices or the balance came too late, so it stopped at the block “${block}”.`) : t("시세나 잔고를 제때 받지 못해 중간에 멈췄습니다.", "Prices or the balance came too late, so it stopped halfway."), holdings: sellsOnly,
      next: enabled ? t("다음 확인 때 저절로 다시 시도합니다. 되풀이되면 증권사 연결을 확인하세요.", "It tries again at the next check. If it repeats, check the broker connection.") : t("‘지금 한 번 실행’으로 다시 확인하세요.", "Check it with “Run once now”."), action: "retry" };
  }
  if (error?.startsWith("node_error")) {
    return { cause: block ? t(`규칙의 ‘${block}’ 블록을 계산하지 못했습니다.`, `The block “${block}” could not be calculated.`) : t("규칙의 한 블록을 계산하지 못했습니다.", "One block of the rule could not be calculated."), holdings: sellsOnly,
      next: t("규칙에서 그 블록의 설정을 확인하고, 시세가 없는 종목인지 보세요.", "Check that block in the rule, and whether its symbol has prices."), action: "rule" };
  }
  if (error?.startsWith("workflow_not_found")) {
    return { cause: t("일정이 가리키는 전략이 저장되어 있지 않습니다.", "The strategy of this schedule is not stored."), holdings: unattended, next: t("규칙을 다시 저장하세요.", "Save the rule again."), action: "rule" };
  }
  // A sale that waits is no problem of the rule. `stopTroubles` has its own sentence for it.
  if (error && !/: (?:account_not_explained|sale_already_open)$/.test(error)) {
    const reasons = /^Rejected [A-Z]+:[A-Z0-9.-]+: (.+)$/s.exec(error)?.[1] ?? error;
    return { cause: `${t("주문이 거절되었습니다.", "Its order was refused.")} ${humanizeRiskReasons(reasons, { locale, currency }).join(" ")}`, holdings: t("보유한 종목은 그대로입니다.", "Holdings are unchanged."),
      next: t("한도에 걸렸다면 규칙의 크기를 줄이세요. 한도는 설정에서 볼 수 있습니다.", "If a limit stopped it, use a smaller size in the rule. The limits are in Settings."), action: "rule" };
  }
  if (!enabled) {
    return { cause: t("직접 멈춘 상태입니다.", "You paused it."), holdings: unattended, next: t("다시 시작하면 다음 정규장부터 확인합니다.", "Start it again and it checks from the next market session."), action: "resume" };
  }
  return null;
}

/** Whether a falling price alone can make the strategy sell. */
export const hasStop = (graph: WorkflowGraph): boolean =>
  graph.nodes.some(({ type, config }) => type === "position_guard" && (config.stop_loss_pct != null || config.trailing_stop_pct != null));

export type StopLevel =
  | { kind: "price"; price: string; reached: boolean }
  /** The server works out the high since the purchase at each check. It sells below `price` for certain. */
  | { kind: "at_check"; price: string; reached: boolean }
  /** The last check could not prove the high since the purchase. `price` still sells. */
  | { kind: "unknown_high"; price: string; reached: boolean; reason: string }
  | { kind: "not_held" }
  /** It holds shares, and none that this strategy may sell now. */
  | { kind: "cannot_sell"; price: string; reached: boolean }
  | { kind: "unknown_cost" }
  | { kind: "unknown_account" };
export interface StopRow { nodeId: string; symbol: SymbolId; rule: "stop_loss" | "trailing_stop"; fraction: string; level: StopLevel; last: string | null }

function tradedSymbol(graph: WorkflowGraph, nodeId: string): SymbolId | null {
  const queue = [nodeId];
  const seen = new Set<string>();
  for (let id = queue.shift(); id !== undefined; id = queue.shift()) {
    if (seen.has(id)) continue;
    seen.add(id);
    const node = graph.nodes.find((item) => item.id === id);
    if (node?.type === "ohlcv_data") return SymbolSchema.safeParse(node.config.symbol).data ?? null;
    queue.push(...graph.edges.filter(({ target }) => target === id).map(({ source }) => source));
  }
  return null;
}

/** Where each stop of the rule stands now. Same arithmetic as `position_guard` in `workflow/nodes.py`. */
export function stopLevels(graph: WorkflowGraph, account: AccountSnapshot | null, unknownHighs: ReadonlyMap<string, string> = new Map(), schedule?: StrategySchedule): StopRow[] {
  return graph.nodes.filter(({ type }) => type === "position_guard").flatMap(({ id, config }) => {
    const symbol = tradedSymbol(graph, id);
    if (!symbol) return [];
    const key = symbolKey(symbol);
    const held = account?.positions.find((item) => sameSymbol(item.symbol, symbol) && decimalSign(item.quantity) > 0);
    // Its stops watch only the shares it bought, at the price it paid for them.
    const ownOnly = schedule ? schedule.holdings !== undefined && !schedule.whole_positions?.includes(key)
      : graph.nodes.some((node) => (node.type === "position_sizer" || node.type === "rebalance_allocator") && node.config.own_shares_only !== false);
    const own = schedule?.holdings?.find((item) => item.symbol === key);
    const position = held && ownOnly ? own && { ...held, avg_cost: own.avg_cost ?? held.avg_cost } : held;
    const row = (rule: StopRow["rule"], raw: unknown): StopRow[] => {
      if (typeof raw !== "string" && typeof raw !== "number") return [];
      const fraction = String(raw);
      const keep = subtractDecimal("1", fraction);
      const base = { nodeId: id, symbol, rule, fraction, last: position?.last_price ?? null };
      if (!account) return [{ ...base, level: { kind: "unknown_account" } }];
      if (!position) return [{ ...base, level: { kind: "not_held" } }];
      if (decimalSign(position.avg_cost) <= 0) return [{ ...base, level: { kind: "unknown_cost" } }];
      const high = position.high_watermark ?? null;
      const from = rule === "trailing_stop" && high !== null && compareDecimal(high, position.avg_cost) > 0 ? high : position.avg_cost;
      const price = multiplyDecimal(from, keep);
      const reached = compareDecimal(position.last_price, price) <= 0;
      if (ownOnly && own && (own.reason === "account_changed" || decimalSign(own.guarded) === 0)) return [{ ...base, level: { kind: "cannot_sell", price, reached } }];
      const reason = unknownHighs.get(key);
      return [{ ...base, level: rule === "stop_loss" || high !== null ? { kind: "price", price, reached }
        : reason ? { kind: "unknown_high", price, reached, reason } : { kind: "at_check", price, reached } }];
    };
    return [...row("stop_loss", config.stop_loss_pct), ...row("trailing_stop", config.trailing_stop_pct)];
  });
}

/** `KRX:005930=no_opening_order,NASDAQ:AAPL=order_unconfirmed`, as a receipt records it. */
export function parseUnknownHighs(raw: string | undefined): ReadonlyMap<string, string> {
  return new Map((raw ?? "").split(",").flatMap((pair) => {
    const [symbol, reason] = pair.split("=");
    return symbol && reason ? [[symbol, reason] as const] : [];
  }));
}

const UNKNOWN_HIGH: Record<string, [ko: string, en: string]> = {
  no_opening_order: ["이 앱에서 산 기록이 없는 주식입니다", "No order here opened this position"],
  holding_not_explained_by_orders: ["앱 밖에서 사고팔아 수량이나 매수가가 기록과 다릅니다", "It was traded elsewhere, so the shares or their cost do not match the orders here"],
  order_unconfirmed: ["체결을 확인하지 못한 주문이 있습니다", "An order has not been confirmed yet"],
  price_history_unavailable: ["산 뒤의 시세를 읽지 못했습니다", "The prices since the purchase could not be read"],
};
export const unknownHighText = (reason: string, t: Copy): string => t(...UNKNOWN_HIGH[reason] ?? ["이유를 알 수 없습니다", "The reason is unknown"]);
