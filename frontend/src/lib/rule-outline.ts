/** The strategy as sentences in five fixed sections: 대상, 살 때, 팔 때, 크기, 실행. */
import { SymbolSchema, type SymbolId } from "@/lib/schemas";
import { symbolKey } from "@/lib/symbols";
import { clauseIds, type Clause, type RuleChain, type RuleFlow } from "@/lib/rule-flow";
import {
  conditionParts, cooldownParts, describeNode, guardLines, rankFactorName, rebalanceWeights, symbolText, valueParts, type Part, type TextContext,
} from "@/lib/rule-text";
import { localized, type BlockCatalog } from "@/lib/workflow-blocks";
import type { StrategyFlowNode } from "@/lib/workflow-graph";

export const SECTIONS = ["universe", "entry", "exit", "size", "run"] as const;
export type SectionId = (typeof SECTIONS)[number];

export interface OutlineLine {
  readonly key: string;
  /** The block that the line selects, or null for a plain statement. */
  readonly nodeId: string | null;
  /** Every block the line speaks for. A problem of any of them shows on this line. */
  readonly covers: readonly string[];
  readonly parts: readonly Part[];
  readonly depth: number;
  /** The condition whose matched days belong here, and which way. */
  readonly match: { readonly nodeId: string; readonly when: "pass" | "fail" } | null;
  /** How the line can be taken out of the strategy. */
  readonly remove: { readonly kind: "block" } | { readonly kind: "guard"; readonly field: string } | { readonly kind: "exit-side" } | null;
}

export interface OutlineSection {
  readonly id: SectionId;
  readonly lines: readonly OutlineLine[];
  /** Said in amber when the section is empty and that changes what the strategy does. */
  readonly missing: string | null;
  /** Said quietly while there is no rule yet, so a new strategy does not start with a list of complaints. */
  readonly pending: string | null;
}

export function readOutline(context: TextContext, flow: RuleFlow, catalog: BlockCatalog): OutlineSection[] {
  const { ko, doc } = context;
  const nodes = new Map(doc.nodes.map((node) => [node.id, node]));
  const text = (value: string, tight = false): Part => ({ kind: "text", text: value, tight });
  const covered = new Set<string>();
  const lines: Record<SectionId, OutlineLine[]> = { universe: [], entry: [], exit: [], size: [], run: [] };
  const several = flow.chains.length > 1;

  /** Indicators and price blocks that only feed this condition speak through its sentence. */
  function feeders(node: StrategyFlowNode): string[] {
    const { left_node_id: left, right_node_id: right } = node.data.config;
    return [left, right].filter((id): id is string => typeof id === "string" && nodes.get(id)?.data.nodeType === "indicator");
  }
  function add(section: SectionId, line: Omit<OutlineLine, "covers" | "match" | "remove" | "depth"> & Partial<OutlineLine>) {
    const covers = line.covers ?? (line.nodeId === null ? [] : [line.nodeId]);
    covers.forEach((id) => covered.add(id));
    lines[section].push({ depth: 0, match: null, remove: null, ...line, covers });
  }
  const traded = (chain: RuleChain): TextContext => {
    const symbol = SymbolSchema.safeParse(chain.priceId === null ? null : nodes.get(chain.priceId)?.data.config.symbol).data;
    return symbol ? { ...context, traded: symbolKey(symbol) } : context;
  };

  function clauseLines(chain: RuleChain, section: "entry" | "exit", clause: Clause, depth: number, last: boolean) {
    const node = nodes.get(clause.nodeId);
    if (!node) return;
    const at = traded(chain);
    const verb = section === "entry" ? (ko ? "삽니다" : "buy") : (ko ? "모두 팝니다" : "sell all");
    const end = last ? [text(ko ? verb : `: ${verb}`, !ko)] : [];
    const key = `${section}:${chain.sizerId}:${clause.nodeId}`;
    if (clause.kind === "group") {
      const isGate = node.data.nodeType === "logic_gate";
      const mode = isGate && section === "entry"
        ? valueParts(at, node).choice("operator", ko ? "통과 조건" : "Pass when", ko ? { and: "모두", or: "하나라도" } : { and: "all", or: "any" }, "and")
        : text(clause.mode === "all" ? (ko ? "모두" : "all") : (ko ? "하나라도" : "any"));
      add(section, { key: `${key}:group`, nodeId: clause.nodeId, covers: [clause.nodeId, ...clause.merged], depth, parts: ko ? [text("아래가"), mode, text("맞으면"), ...end] : [text("When"), mode, text("of these hold"), ...end] });
      clause.items.forEach((item) => clauseLines(chain, section, item, depth + 1, false));
      return;
    }
    if (clause.kind === "guard") {
      for (const { key: field, parts } of guardLines(at, node)) {
        add(section, { key: `${key}:${field}`, nodeId: node.id, depth, parts: [...parts, ...end], remove: { kind: "guard", field } });
      }
      const wait = cooldownParts(at, node);
      add(section, { key: `${key}:wait`, nodeId: node.id, depth, parts: wait });
      return;
    }
    if (clause.kind === "ai") {
      add(section, { key, nodeId: node.id, depth, parts: [...describeNode(at, node), ...end], remove: { kind: "block" } });
      return;
    }
    add(section, {
      key, nodeId: node.id, depth, covers: [node.id, ...feeders(node)],
      parts: [...conditionParts(at, node, clause.when), ...end],
      match: { nodeId: node.id, when: clause.when },
      remove: section === "exit" && clause.when === "fail" ? { kind: "exit-side" } : { kind: "block" },
    });
  }

  for (const chain of flow.chains) {
    const sizer = nodes.get(chain.sizerId)!;
    const price = chain.priceId === null ? undefined : nodes.get(chain.priceId);
    if (price && !covered.has(price.id)) add("universe", { key: price.id, nodeId: price.id, parts: describeNode(traded(chain), price) });
    if (several) {
      const symbol = SymbolSchema.safeParse(price?.data.config.symbol).data;
      const name = symbol ? symbolText(symbol, context.names, ko) : chain.sizerId;
      for (const section of ["entry", "exit"] as const) add(section, { key: `${section}:${chain.sizerId}:title`, nodeId: null, parts: [text(`${name}:`)] });
    }
    if (chain.entry) clauseLines(chain, "entry", chain.entry, 0, true);
    else if (several) add("entry", { key: `entry:${chain.sizerId}:none`, nodeId: null, parts: [text(ko ? "사지 않습니다" : "Never buys")] });
    chain.exits.forEach((clause) => clauseLines(chain, "exit", clause, 0, true));
    if (chain.exits.length) add("exit", { key: `${sizer.id}:whose`, nodeId: sizer.id, parts: [whoseShares(context, sizer)] });
    if (several && !chain.exits.length) add("exit", { key: `exit:${chain.sizerId}:none`, nodeId: null, parts: [text(ko ? "팔지 않습니다" : "Never sells")] });
    add("size", { key: sizer.id, nodeId: sizer.id, parts: describeNode(traded(chain), sizer) });
  }

  for (const id of flow.standalone) {
    const node = nodes.get(id)!;
    const { config, nodeType } = node.data;
    const at = valueParts(context, node);
    const say = (section: SectionId, key: string, parts: readonly Part[]) => add(section, { key: `${id}:${key}`, nodeId: id, parts });
    if (nodeType === "rebalance_allocator") {
      const drift = at.percent("drift_threshold", ko ? "허용 편차" : "Drift threshold", "0.02");
      for (const { key } of rebalanceWeights(config)) {
        const [exchange, ticker] = key.split(":");
        const symbol = SymbolSchema.safeParse({ exchange, ticker }).data;
        say("universe", key, [text(symbol ? symbolText(symbol, context.names, ko) : key || (ko ? "종목 없음" : "No stock")), at.percent(`target_weights/${key}`, ko ? "목표 비중" : "Target weight")]);
      }
      say("entry", "buy", ko ? [text("목표보다"), drift, text("p 이상 모자라면 채워서 삽니다", true)] : [text("Buys back to target when"), drift, text("points or more under")]);
      say("exit", "sell", ko ? [text("목표보다"), drift, text("p 이상 넘치면 넘친 만큼 팝니다", true)] : [text("Sells the excess when"), drift, text("points or more over")]);
      say("exit", "whose", [whoseShares(context, node)]);
      say("size", "size", [text(ko ? "종목마다 위 목표 비중. 남는 몫은 현금으로 둡니다" : "The weights above. The rest stays in cash")]);
      say("run", "kind", orderKind(context, node));
    } else if (nodeType === "universe_rank") {
      const symbols = SymbolSchema.array().safeParse(config.symbols).data ?? [];
      say("universe", "symbols", [text(symbols.length ? `${symbols.length}${ko ? "종목" : " stocks"}: ${symbols.map((symbol) => symbolText(symbol, context.names, ko)).join(", ")}` : (ko ? "순위를 매길 종목을 고르세요" : "Choose stocks to rank"))]);
      say("entry", "rule", describeNode(context, node));
      const factors = Array.isArray(config.factors) ? config.factors : [];
      factors.forEach((factor: Record<string, unknown>, index) => {
        const names = Object.fromEntries(["momentum", "low_volatility", "drawdown", "trend_distance"].map((kind) => [kind, rankFactorName(kind, ko)]));
        const weight = at.percent(`factors/${index}/weight`, ko ? "점수 비중" : "Score weight");
        const skip = Number(factor.skip_recent ?? 0) > 0 ? [text(ko ? "최근" : "skipping the last"), at.integer(`factors/${index}/skip_recent`, ko ? "최근 제외 일수" : "Days to skip", 0, 42), text(ko ? "일 제외" : "days", ko)] : [];
        add("entry", { key: `${id}:factor:${index}`, nodeId: id, depth: 1, parts: [
          text(ko ? "점수:" : "Score:"), at.integer(`factors/${index}/lookback`, ko ? "기간(거래일)" : "Period", 20, 504), text(ko ? "일" : "-day", true),
          at.choice(`factors/${index}/kind`, ko ? "순위 기준" : "Factor", names, "momentum"), ...skip, weight,
        ] });
      });
      if (config.require_positive_momentum === true) say("entry", "rising", [text(ko ? "수익률이 0보다 큰 종목만 삽니다" : "Buys only stocks whose return is above 0")]);
      say("exit", "sell", ko ? [at.integer("keep_rank", "계속 보유할 순위", 1, 50), text("위 밖으로 밀린 종목을 팝니다", true)] : [text("Sells stocks that fall below rank"), at.integer("keep_rank", "Rank to keep", 1, 50)]);
      say("size", "size", [at.choice("weighting", ko ? "비중 방식" : "Weighting", ko ? { equal: "똑같이", inverse_volatility: "덜 흔들리는 종목에 더 많이" } : { equal: "Equal weights", inverse_volatility: "More in calmer stocks" }, "equal"),
        text(ko ? "나누고 현금" : "with"), at.percent("cash_buffer", ko ? "남겨 둘 현금" : "Cash buffer", "0.02"), text(ko ? "는 남깁니다" : "kept in cash", ko)]);
      say("run", "kind", orderKind(context, node));
    } else {
      const wait = at.integer("hold_calendar_days", ko ? "보유 기간" : "Holding period", 1, 730, 90);
      say("universe", "symbol", [at.symbol()]);
      say("entry", "buy", [text(ko ? "공시가 나온 다음 거래일에 삽니다" : "Buys the trading day after the filing")]);
      say("exit", "sell", ko ? [text("산 뒤"), wait, text("일이 지나면 모두 팝니다", true)] : [text("Sells all after"), wait, text("days")]);
      say("size", "size", ko ? [text("계좌의"), at.percent("allocation_weight", "투자 비중", "0.90"), text("까지", true)] : [text("Up to"), at.percent("allocation_weight", "Weight", "0.90"), text("of the account")]);
      say("run", "note", [text(ko ? "과거를 시험하는 블록입니다. 실제 주문은 내지 않습니다" : "For testing the past. It places no real order")]);
    }
  }
  for (const id of flow.orders) {
    const node = nodes.get(id)!;
    add("run", { key: id, nodeId: id, parts: describeNode(context, node) });
  }

  // Gates are said through their group. Whatever is left still has to be findable here.
  for (const chain of flow.chains) {
    for (const id of [...(chain.entry ? clauseIds(chain.entry) : []), ...chain.exits.flatMap(clauseIds)]) covered.add(id);
  }
  const acts = flow.standalone.length > 0;
  const onlyPrices = doc.nodes.every(({ data }) => data.nodeType === "ohlcv_data");
  const home: Readonly<Record<string, SectionId>> = { data: "universe", indicator: "entry", signal: "entry", sizing: "size", execution: "run", rebalance: "universe" };
  for (const node of doc.nodes) {
    if (covered.has(node.id)) continue;
    const { nodeType } = node.data;
    const block = catalog.get(nodeType);
    const used = flow.used.has(node.id);
    if (nodeType === "logic_gate" && used) continue;
    const prefix = nodeType === "ohlcv_data" && used ? (ko ? "참고 시세:" : "Also reads:") : used || onlyPrices ? "" : (ko ? "쓰이지 않음:" : "Not used:");
    const own = nodeType === "indicator" || nodeType === "ohlcv_data" || nodeType === "condition_filter" ? "" : block ? `${localized(block.label, ko)}.` : "";
    add(home[block?.category ?? node.data.category] ?? "entry", {
      key: node.id, nodeId: node.id, remove: onlyPrices ? null : { kind: "block" },
      parts: [...[prefix, own].filter(Boolean).map((part) => text(part)), ...describeNode(context, node)],
    });
  }

  const started = flow.chains.length > 0 || acts || flow.orders.length > 0;
  const missing: Record<SectionId, string | null> = {
    universe: ko ? "종목을 고르세요" : "Choose a stock",
    entry: ko ? "사지 않습니다" : "Never buys",
    exit: ko ? "팔지 않습니다" : "Never sells",
    size: ko ? "얼마나 살지 정해지지 않았습니다" : "No size is set",
    run: ko ? "주문을 내는 블록이 없습니다" : "Nothing places an order",
  };
  const has: Record<SectionId, boolean> = {
    universe: lines.universe.length > 0,
    entry: acts || flow.chains.some(({ entry }) => entry),
    exit: acts || flow.chains.some(({ exits }) => exits.length > 0),
    size: acts || flow.chains.length > 0,
    run: acts || flow.orders.length > 0,
  };
  const waits = (id: SectionId) => !started && (id === "exit" || id === "size" || id === "run");
  return SECTIONS.map((id) => ({
    id, lines: lines[id], missing: has[id] || waits(id) ? null : missing[id],
    pending: !has[id] && waits(id) ? (ko ? "사는 조건을 넣으면 정해집니다" : "Set once there is a buying rule") : null,
  }));
}

/** Shares bought by hand, or by another strategy, are in the same position at the broker. */
function whoseShares({ ko }: TextContext, node: StrategyFlowNode): Part {
  return { kind: "text", text: node.data.config.own_shares_only !== false
    ? (ko ? "이 전략이 산 주식만 팝니다" : "Sells only shares this strategy bought")
    : (ko ? "직접 산 주식도 함께 팝니다" : "Also sells shares you bought yourself") };
}

function orderKind(context: TextContext, node: StrategyFlowNode): Part[] {
  const { ko } = context;
  const kind = valueParts(context, node).choice("order_kind", ko ? "주문 방식" : "Order type", ko ? { market: "시장가", limit: "지정가" } : { market: "market", limit: "limit" }, "market");
  return ko ? [kind, { kind: "text", text: "로 사고, 팔 때는 항상 시장가", tight: true }] : [{ kind: "text", text: "Buys with" }, kind, { kind: "text", text: "orders and always sells at market" }];
}

/** The stocks a strategy trades or reads, for name lookups. */
export function symbolsOf(nodes: readonly StrategyFlowNode[]): SymbolId[] {
  const found = new Map<string, SymbolId>();
  for (const { data: { config } } of nodes) {
    const listed = [config.symbol, ...(Array.isArray(config.symbols) ? config.symbols : []),
      ...rebalanceWeights(config).map(({ key }) => { const [exchange, ticker] = key.split(":"); return { exchange, ticker }; })];
    for (const item of listed) {
      const symbol = SymbolSchema.safeParse(item).data;
      if (symbol) found.set(symbolKey(symbol), symbol);
    }
  }
  return [...found.values()];
}

export const sectionName = (id: SectionId, ko: boolean): string => ({
  universe: ko ? "대상" : "Universe", entry: ko ? "살 때" : "Entry", exit: ko ? "팔 때" : "Exit", size: ko ? "크기" : "Size", run: ko ? "실행" : "Execution",
})[id];
