/** The rows of the strategy list: what each strategy is, whether it survived testing and whether it runs. */
import { compareDecimal } from "@/lib/format";
import { SymbolSchema, type SymbolId } from "@/lib/schemas";
import type { ListOverall, ListStat, VerdictDetail, VerdictRow } from "@/lib/strategy-list-api";
import { symbolKey } from "@/lib/symbols";
import type { ExecutionPolicy, StrategySchedule, WorkflowGraph } from "@/lib/workflow-schemas";

export interface Universe {
  symbols: SymbolId[];
  /** The symbols are candidates and the rule holds only the best ranked. */
  ranked: boolean;
}

export type RunState =
  /** Schedules could not be read. Never shown as "no schedule". */
  | { kind: "unknown" }
  | { kind: "none" }
  | { kind: "paused" }
  | { kind: "running"; policy: ExecutionPolicy }
  | { kind: "failed"; policy: ExecutionPolicy; error: string };

export interface TestNumbers {
  cagr: ListStat;
  /** Yearly return minus holding the same average share of the account without trading. */
  overMatched: ListStat | null;
  /** Yearly return minus putting the whole account in and holding. */
  overHolding: ListStat;
  drawdown: ListStat;
  trades: number;
  tradeUnit: "round_trip" | "rebalance_sell";
}

export type VerdictState =
  | { kind: "unknown" }
  | { kind: "untested" }
  /** `numbers` are those of an earlier run, if there was one. */
  | { kind: "running"; numbers: TestNumbers | null }
  /** The rule changed after the test. `previous` is what the old version got. */
  | { kind: "stale"; previous: ListOverall | null; revision: number; testedRevision: number | null; numbers: TestNumbers | null }
  | { kind: "current"; overall: ListOverall; numbers: TestNumbers | null };

export interface StrategyRow {
  id: string;
  name: string;
  universe: Universe;
  state: RunState;
  verdict: VerdictState;
  editedAt: string | null;
}

export function universeOf(graph: WorkflowGraph): Universe {
  const found = new Map<string, SymbolId>();
  let ranked = false;
  const add = (raw: unknown) => {
    const parsed = SymbolSchema.safeParse(raw);
    if (parsed.success) found.set(symbolKey(parsed.data), parsed.data);
  };
  for (const { type, config } of graph.nodes) {
    if (type === "ohlcv_data") add(config.symbol);
    if (type === "universe_rank" && Array.isArray(config.symbols)) {
      ranked = true;
      config.symbols.forEach(add);
    }
    if (type === "rebalance_allocator" && config.target_weights && typeof config.target_weights === "object") {
      for (const key of Object.keys(config.target_weights)) {
        const [exchange, ticker] = key.split(":");
        add({ exchange, ticker });
      }
    }
  }
  return { symbols: [...found.values()], ranked };
}

function runState(schedules: readonly StrategySchedule[] | null, workflowId: string): RunState {
  if (schedules === null) return { kind: "unknown" };
  const own = schedules.filter((schedule) => schedule.workflow_id === workflowId);
  const running = own.filter(({ enabled }) => enabled);
  // The most permissive running schedule is the one worth knowing about.
  // The server applies the stricter of the schedule and its strategy, so that is what a row says.
  const inForce = running.map((schedule) => schedule.effective_execution_policy ?? schedule.execution_policy);
  const policy = (["AUTO", "APPROVAL_REQUIRED", "DRY_RUN"] as const).find((candidate) => inForce.includes(candidate));
  if (!policy) return own.length === 0 ? { kind: "none" } : { kind: "paused" };
  const error = running.find(({ last_error }) => last_error)?.last_error;
  return error ? { kind: "failed", policy, error } : { kind: "running", policy };
}

export interface VerdictEntry {
  row: VerdictRow;
  /** Null when the second read failed or there is no verdict. */
  detail: VerdictDetail | null;
}

function verdictState(entry: VerdictEntry | undefined): VerdictState {
  if (!entry) return { kind: "unknown" };
  const { row, detail } = entry;
  const { headline } = row;
  const numbers: TestNumbers | null = headline && {
    cagr: headline.cagr,
    overMatched: detail?.summary.benchmarks.find(({ kind }) => kind === "matched_exposure")?.excess_cagr ?? null,
    overHolding: headline.excess_cagr,
    drawdown: headline.max_drawdown,
    trades: headline.closed_trades,
    tradeUnit: headline.trade_unit,
  };
  if (row.overall === "checking") return { kind: "running", numbers };
  if (row.status === "never_tested") return { kind: "untested" };
  if (row.status === "stale") return { kind: "stale", previous: detail?.overall ?? null, revision: row.revision, testedRevision: row.tested_revision, numbers };
  return row.overall ? { kind: "current", overall: row.overall, numbers } : { kind: "unknown" };
}

export function strategyRows(
  graphs: readonly WorkflowGraph[],
  schedules: readonly StrategySchedule[] | null,
  verdicts: ReadonlyMap<string, VerdictEntry> | null,
  editedAt: ReadonlyMap<string, string> | null,
): StrategyRow[] {
  return graphs.map((graph) => ({
    id: graph.id,
    name: graph.name,
    universe: universeOf(graph),
    state: runState(schedules, graph.id),
    verdict: verdictState(verdicts?.get(graph.id)),
    editedAt: editedAt?.get(graph.id) ?? null,
  }));
}

export const VERDICT_KEYS = ["paper_ready", "review", "not_enough_evidence", "holding_plan", "checking", "stale", "untested", "unknown"] as const;
export type VerdictKey = (typeof VERDICT_KEYS)[number];

export function verdictKey(verdict: VerdictState): VerdictKey {
  if (verdict.kind === "current") return verdict.overall;
  return verdict.kind === "running" ? "checking" : verdict.kind;
}

const editedTime = (row: StrategyRow) => (row.editedAt ? Date.parse(row.editedAt) : 0);

/** Survivors first, then the most recently edited. Return never decides the order. */
export function byVerdictThenEdited(left: StrategyRow, right: StrategyRow): number {
  return VERDICT_KEYS.indexOf(verdictKey(left.verdict)) - VERDICT_KEYS.indexOf(verdictKey(right.verdict))
    || editedTime(right) - editedTime(left);
}

export const testNumbers = (row: StrategyRow): TestNumbers | null =>
  "numbers" in row.verdict ? row.verdict.numbers : null;

/** A missing number sorts as the smallest, never as zero. */
export function byStat(read: (numbers: TestNumbers) => ListStat | null) {
  const value = (row: StrategyRow) => {
    const numbers = testNumbers(row);
    return numbers ? read(numbers)?.value ?? null : null;
  };
  return (left: StrategyRow, right: StrategyRow) => {
    const a = value(left);
    const b = value(right);
    if (a === null || b === null) return a === b ? 0 : a === null ? -1 : 1;
    return compareDecimal(a, b);
  };
}

export const STATE_FILTERS = ["all", "running", "failed", "paused", "none"] as const;
export type StateFilter = (typeof STATE_FILTERS)[number];

/** A failed run is still a running strategy. */
export const matchesState = (state: RunState, filter: StateFilter): boolean =>
  filter === "all" || state.kind === filter || (filter === "running" && state.kind === "failed");

export function matchesSearch(row: StrategyRow, query: string): boolean {
  const needle = query.trim().toLowerCase();
  return !needle || [row.name, row.id, ...row.universe.symbols.map(symbolKey)].some((text) => text.toLowerCase().includes(needle));
}

/** Ids that would be shadowed by the pages under `/strategies`. */
const RESERVED = ["new", "race", "compare"];

/** An id and name for a copy that collides with nothing known. */
export function copyOf(graph: WorkflowGraph, takenIds: readonly string[], suffix: string, attempt = 2): WorkflowGraph {
  const taken = new Set([...takenIds, ...RESERVED]);
  const base = graph.id.slice(0, 55);
  let count = attempt;
  while (taken.has(`${base}-${count}`)) count += 1;
  return { ...graph, id: `${base}-${count}`, name: `${graph.name.slice(0, 110)} ${suffix}` };
}
