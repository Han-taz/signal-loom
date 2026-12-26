/** Whether a strategy's name still says its rule, and what it could be called instead. */
import { percent } from "@/lib/format";
import { DecimalStringSchema } from "@/lib/schemas";
import type { StrategyFlowNode } from "@/lib/workflow-graph";

type Kind = "days" | "percent" | "rsi";

/** Numbers of the rule that people put into names, such as 200 in "200일선" and 7 in "손절 7%". */
function numbersOf(nodes: readonly Pick<StrategyFlowNode, "data">[]): Record<Kind, Set<string>> {
  const found: Record<Kind, Set<string>> = { days: new Set(), percent: new Set(), rsi: new Set() };
  const read = (key: string, value: unknown): void => {
    if (Array.isArray(value)) value.forEach((item) => read(key, item));
    else if (typeof value === "object" && value !== null) Object.entries(value).forEach(([inner, item]) => read(inner, item));
    else if (typeof value === "string" || typeof value === "number") {
      if (key === "expression") {
        for (const number of String(value).match(/\d+(?:\.\d+)?/g) ?? []) Object.values(found).forEach((set) => set.add(number));
        return;
      }
      const text = DecimalStringSchema.safeParse(String(value)).data?.replace(/^-/, "");
      if (text === undefined) return;
      found.days.add(String(Number(text)));
      found.rsi.add(String(Number(text)));
      if (text.startsWith("0.") || text === "0" || text === "1") found.percent.add(percent(text).replace("%", ""));
    }
  };
  for (const { data: { nodeType, config } } of nodes) {
    // How many bars are loaded is no part of the rule.
    const { lookback: _lookback, symbol: _symbol, ...rule } = config;
    read("", nodeType === "ohlcv_data" ? rule : config);
  }
  return found;
}

const PATTERNS: readonly { kind: Kind; pattern: RegExp }[] = [
  { kind: "days", pattern: /\d+(?=(?:[·/]\d+)*(?:일(?!\s*전)|거래일))/g },
  { kind: "days", pattern: /\d+(?=-day)/g },
  { kind: "percent", pattern: /\d+(?:\.\d+)?(?=%)/g },
  { kind: "rsi", pattern: /(?<=RSI\s*)\d+/gi },
];

export interface StaleName {
  /** Numbers in the name that the rule no longer has. */
  readonly missing: readonly string[];
  /** The name with the new number in place, when there is only one that fits. */
  readonly corrected: string | null;
}

/** For a name or a description. Null while every number in the name is a number of the rule. `stocks` are names, which may hold numbers. */
export function staleName(name: string, nodes: readonly Pick<StrategyFlowNode, "data">[], stocks: readonly string[]): StaleName | null {
  const rule = numbersOf(nodes);
  // Same length, so that positions still fit the name.
  const readable = stocks.filter(Boolean).reduce((text, stock) => text.replaceAll(stock, " ".repeat(stock.length)), name);
  const said = PATTERNS.flatMap(({ kind, pattern }) => [...readable.matchAll(pattern)].map((match) => ({ kind, at: match.index, text: match[0] })));
  const missing = said.filter(({ kind, text }) => !rule[kind].has(String(Number(text))));
  const [first] = missing;
  if (!first) return null;
  // Periods and levels are whole settings of a condition. Anything else could be a coincidence.
  const settings = new Set(nodes.flatMap(({ data: { config } }) => [config.period, first.kind === "rsi" ? config.threshold : null])
    .filter((value) => value !== null && value !== undefined).map((value) => String(Number(value))));
  const unsaid = [...settings].filter((value) => !said.some(({ kind, text }) => kind === first.kind && String(Number(text)) === value)
    && (first.kind !== "rsi" || !nodes.some(({ data: { config } }) => String(config.period) === value)));
  const [only] = unsaid;
  const gone = [...new Set(missing.map(({ text }) => text))];
  return {
    missing: gone,
    // A sentence may say the same number twice: "above the 200-day line ... below the 200-day line".
    corrected: gone.length === 1 && unsaid.length === 1 && only !== undefined && first.kind !== "percent"
      ? missing.toReversed().reduce((text, { at, text: old }) => `${text.slice(0, at)}${only}${text.slice(at + old.length)}`, name) : null,
  };
}

/** The name, or the first of "name 2", "name 3" that is free. Same rule as `free_name` on the server. */
export function freeName(wanted: string, taken: ReadonlySet<string>): string {
  if (!taken.has(wanted)) return wanted;
  let count = 2;
  while (taken.has(`${wanted} ${count}`)) count += 1;
  return `${wanted} ${count}`;
}
