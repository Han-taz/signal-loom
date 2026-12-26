/** Rules that are valid and still never buy or never sell, said while they are drawn. */
import { leavesOf, type Clause, type RuleChain } from "@/lib/rule-flow";
import type { StrategyPreview } from "@/lib/quant-preview";
import type { BlockCatalog, LocalizedText } from "@/lib/workflow-blocks";
import { blockedGate, type EditorDoc } from "@/lib/workflow-editor";

export interface RuleWarning {
  readonly key: "same_rule" | "blocked_gate" | "no_buys" | "no_sells";
  readonly text: LocalizedText;
  /** The block to look at. */
  readonly nodeId: string | null;
}

interface RuleWarningInput {
  readonly doc: EditorDoc;
  readonly catalog: BlockCatalog;
  readonly chain: RuleChain | undefined;
  /** Null while the rule has not been run on past prices. */
  readonly preview: StrategyPreview | null;
  /** The sentence of a block. */
  readonly say: (nodeId: string) => string;
  /** The refusals of the preview in words, most common first. */
  readonly refusals: readonly string[];
}

/** What a condition compares, without what it does when it is true. Equal text means equal rule. */
function comparison(doc: EditorDoc, nodeId: string): string | null {
  const configOf = (id: unknown) => doc.nodes.find((node) => node.id === id)?.data;
  const own = configOf(nodeId);
  if (!own) return null;
  const { config } = own;
  if (own.nodeType === "formula_condition") return `formula:${String(config.expression).replace(/\s+/g, "")}`;
  const side = (id: unknown) => {
    const read = configOf(id);
    return read ? [read.nodeType, read.config.indicator ?? null, read.config.period ?? null, read.config.symbol ?? null] : null;
  };
  return JSON.stringify([side(config.left_node_id), config.left_field ?? null, config.operator, side(config.right_node_id), config.right_field ?? null, config.threshold ?? null]);
}

const signals = (clause: Clause | null) => leavesOf(clause).filter((leaf) => leaf.kind === "signal");

export function ruleWarnings({ doc, catalog, chain, preview, say, refusals }: RuleWarningInput): RuleWarning[] {
  const blocked = chain && !chain.entry ? blockedGate(doc, catalog) : null;
  if (blocked) {
    return [{ key: "blocked_gate", nodeId: blocked, text: {
      ko: "‘모두 맞을 때’ 묶음에 팔기만 하는 조건이 들어 있어 한 번도 사지 못합니다. 그 조건을 묶음에서 빼거나 ‘하나라도 맞을 때’로 바꾸세요.",
      en: "This block needs all of its signals to say buy, and one of them only sells, so it can never buy. Take that one out, or choose “Any is true”.",
    } }];
  }
  if (!chain?.entry) return [];
  const entries = signals(chain.entry);
  const exits = chain.exits.flatMap(signals);
  const twin = exits.find((exit) => entries.some((entry) => entry.nodeId !== exit.nodeId && entry.when === exit.when && comparison(doc, entry.nodeId) === comparison(doc, exit.nodeId)));
  if (twin) {
    return [{ key: "same_rule", nodeId: twin.nodeId, text: {
      ko: "사는 조건과 파는 조건이 같습니다. 같은 날에는 파는 쪽이 먼저라 한 번도 사지 못합니다. 파는 조건을 반대로 바꾸세요.",
      en: "The buying and the selling rule are the same. Selling comes first on the same day, so it can never buy. Turn the selling rule around.",
    } }];
  }
  if (!preview || preview.sessions === 0) return [];

  const daysOf = (leaf: { nodeId: string; when: "pass" | "fail" }): number | null => {
    const found = preview.conditions.find(({ node_id }) => node_id === leaf.nodeId);
    return found ? (leaf.when === "pass" ? found.matched_days : found.ready_days - found.matched_days) : null;
  };
  const buys = preview.trades.filter(({ side }) => side === "buy").length;
  const sells = preview.trades.length - buys;
  const span = { ko: `${preview.first_day}부터 ${preview.last_day}까지`, en: `from ${preview.first_day} to ${preview.last_day}` };

  if (buys === 0) {
    const refused = preview.rejections.filter(({ side }) => side === "buy").length;
    if (refused > 0) {
      return [{ key: "no_buys", nodeId: null, text: {
        ko: `조건은 맞았지만 ${span.ko} 매수 주문 ${refused}번이 모두 거절돼 한 번도 사지 못했습니다. ${refusals[0] ?? ""}`.trim(),
        en: `The conditions were met, but all ${refused} buy orders ${span.en} were refused, so it never bought. ${refusals[0] ?? ""}`.trim(),
      } }];
    }
    const never = entries.find((entry) => daysOf(entry) === 0);
    if (never) {
      return [{ key: "no_buys", nodeId: never.nodeId, text: {
        ko: `${span.ko} 한 번도 사지 않았습니다. ‘${say(never.nodeId)}’ 조건이 맞은 날이 하루도 없습니다.`,
        en: `It never bought ${span.en}. “${say(never.nodeId)}” was not true on any day.`,
      } }];
    }
    return [{ key: "no_buys", nodeId: null, text: entries.length > 1
      ? { ko: `${span.ko} 한 번도 사지 않았습니다. 조건이 같은 날 함께 맞은 적이 없습니다.`, en: `It never bought ${span.en}. The conditions were never true on the same day.` }
      : { ko: `${span.ko} 한 번도 사지 않았습니다. 사는 조건이 맞은 날에 한 번에 쓰는 돈이 한 주 값보다 적었는지, 파는 조건도 함께 맞았는지 보세요.`, en: `It never bought ${span.en}. On the days when the buying rule was true, check whether one share cost more than one purchase may use, or the selling rule was true too.` } }];
  }
  if (sells === 0 && chain.exits.length > 0) {
    const never = exits.length > 0 && exits.every((exit) => daysOf(exit) === 0) ? exits[0]! : null;
    return [{ key: "no_sells", nodeId: never?.nodeId ?? null, text: never
      ? { ko: `${span.ko} 사기만 하고 한 번도 팔지 않았습니다. ‘${say(never.nodeId)}’ 조건이 맞은 날이 하루도 없습니다.`, en: `It bought but never sold ${span.en}. “${say(never.nodeId)}” was not true on any day.` }
      : { ko: `${span.ko} 사기만 하고 한 번도 팔지 않았습니다. 파는 조건이 너무 드물지 않은지 보세요.`, en: `It bought but never sold ${span.en}. The selling rule may be too rare.` } }];
  }
  return [];
}
