import { describe, expect, it } from "vitest";

import { addCondition, addGuard, blankGraph, changeStock, CONDITION_STARTS, keepWhenFalse, removeGuard, sellWhenEntryFails, type ConditionStart } from "@/lib/rule-actions";
import { readRuleFlow, type RuleChain } from "@/lib/rule-flow";
import { readOutline, type SectionId } from "@/lib/rule-outline";
import { applyValue, partsText, type TextContext } from "@/lib/rule-text";
import { BUILTIN_BLOCKS as catalog, defaultConfig } from "@/lib/workflow-blocks";
import { docFromGraph, type EditorDoc } from "@/lib/workflow-editor";
import { STRATEGY_PRESETS } from "@/lib/workflow-graph";
import { validateDoc } from "@/lib/workflow-validate";

const KODEX = { exchange: "KRX", ticker: "069500" } as const;
const blank = () => docFromGraph(blankGraph(KODEX, "새 전략", "new"));
const start = (key: string): ConditionStart => CONDITION_STARTS.find((item) => item.key === key)!;
const chainOf = (doc: EditorDoc): RuleChain | undefined => readRuleFlow(doc, catalog).chains[0];
const add = (doc: EditorDoc, ...keys: string[]) => keys.reduce((next, key) => addCondition(next, catalog, start(key), chainOf(next)).doc, doc);

function outline(doc: EditorDoc, ko = true) {
  const context: TextContext = { ko, doc, names: new Map([["KRX:069500", "KODEX 200"], ["NASDAQ:NVDA", "엔비디아"]]), traded: null };
  const sections = readOutline(context, readRuleFlow(doc, catalog), catalog);
  return Object.fromEntries(sections.map(({ id, lines, missing, pending }) =>
    [id, lines.length ? lines.map(({ parts, depth }) => `${"  ".repeat(depth)}${partsText(parts)}`) : missing ?? pending])) as Record<SectionId, string[] | string | null>;
}

describe("building a rule from whole conditions", () => {
  it("starts with a stock and says calmly what is still open", () => {
    expect(outline(blank())).toEqual({
      universe: ["KODEX 200 일봉 60일치"], entry: "사지 않습니다", exit: "사는 조건을 넣으면 정해집니다", size: "사는 조건을 넣으면 정해집니다", run: "사는 조건을 넣으면 정해집니다",
    });
    expect(validateDoc(blank(), catalog)).toEqual([]);
  });

  it("reads back as it was built, with one RSI for both sides", () => {
    let doc = add(blank(), "buy-rsi", "sell-rsi");
    doc = addGuard(doc, catalog, chainOf(doc)!, "stop_loss_pct")!.doc;
    expect(outline(doc)).toEqual({
      universe: ["KODEX 200 일봉 60일치"],
      entry: ["14일 RSI가 30 이하면 삽니다"],
      exit: ["14일 RSI가 70 이상이면 모두 팝니다", "산 가격보다 7% 내리면 (손절) 모두 팝니다", "손절이나 익절로 판 날은 다시 사지 않고, 그 뒤 3거래일을 더 쉼", "이 전략이 산 주식만 팝니다"],
      size: ["계좌 비중 10%까지"], run: ["시장가로 사고팜"],
    });
    expect(validateDoc(doc, catalog)).toEqual([]);
  });

  it("keeps buying and selling apart, in whatever order the conditions come", () => {
    const doc = add(blank(), "buy-rsi", "sell-low", "buy-average", "sell-macd", "buy-high");
    expect(outline(doc)).toMatchObject({
      entry: ["아래가 모두 맞으면 삽니다", "  14일 RSI가 30 이하면", "  종가가 20일 평균보다 높으면", "  종가가 20일 최고가보다 높으면"],
      exit: ["종가가 10일 최저가보다 낮으면 모두 팝니다", "12일 MACD 힘이 0보다 낮으면 모두 팝니다", "이 전략이 산 주식만 팝니다"],
    });
    expect(doc.nodes.filter(({ data }) => data.nodeType === "logic_gate")).toHaveLength(2);
    expect(validateDoc(doc, catalog)).toEqual([]);
  });

  it.each(CONDITION_STARTS)("$key gives a rule without problems and enough history", (item) => {
    const doc = addCondition(add(blank(), "buy-average"), catalog, item, chainOf(add(blank(), "buy-average"))).doc;
    expect(validateDoc(doc, catalog)).toEqual([]);
  });

  it("sells when the buying rule ends, and stops doing so again", () => {
    const doc = add(blank(), "buy-average");
    expect(outline(doc).exit).toBe("팔지 않습니다");
    const selling = sellWhenEntryFails(doc, catalog, chainOf(doc)!);
    expect(outline(selling).exit).toEqual(["종가가 20일 평균 이하면 모두 팝니다", "이 전략이 산 주식만 팝니다"]);
    // One condition, two sentences: a change shows in both.
    const reading = selling.nodes.find(({ data }) => data.nodeType === "indicator")!;
    const longer = applyValue(selling, { nodeId: reading.id, field: "period" }, 120);
    expect(outline(longer)).toMatchObject({ entry: ["종가가 120일 평균보다 높으면 삽니다"], exit: ["종가가 120일 평균 이하면 모두 팝니다", "이 전략이 산 주식만 팝니다"], universe: ["KODEX 200 일봉 130일치"] });
    const condition = selling.nodes.find(({ data }) => data.nodeType === "condition_filter")!;
    expect(outline(keepWhenFalse(selling, condition.id)).exit).toBe("팔지 않습니다");
  });

  it("takes the guard away with its last limit", () => {
    let doc = add(blank(), "buy-rsi");
    const stop = addGuard(doc, catalog, chainOf(doc)!, "stop_loss_pct")!;
    doc = addGuard(stop.doc, catalog, chainOf(stop.doc)!, "take_profit_pct")!.doc;
    const one = removeGuard(doc, catalog, stop.id, "stop_loss_pct");
    expect(outline(one).exit).toEqual(["산 가격보다 20% 오르면 (익절) 모두 팝니다", "손절이나 익절로 판 날은 다시 사지 않고, 그 뒤 3거래일을 더 쉼", "이 전략이 산 주식만 팝니다"]);
    const none = removeGuard(one, catalog, stop.id, "take_profit_pct");
    expect(none.nodes.some(({ data }) => data.nodeType === "position_guard")).toBe(false);
    expect(validateDoc(none, catalog)).toEqual([]);
  });

  it("keeps the order type with a US stock", () => {
    const doc = changeStock(add(blank(), "buy-rsi"), catalog, { exchange: "NASDAQ", ticker: "NVDA" });
    expect(outline(doc)).toMatchObject({ universe: ["엔비디아 일봉 60일치"], run: [expect.stringContaining("시장가")] });
  });
});

describe("the outline", () => {
  it.each(STRATEGY_PRESETS)("$key: every block can be found in it, in both languages", ({ graph }) => {
    const doc = docFromGraph(graph);
    for (const ko of [true, false]) {
      const context: TextContext = { ko, doc, names: new Map(), traded: null };
      const sections = readOutline(context, readRuleFlow(doc, catalog), catalog);
      const covered = new Set(sections.flatMap(({ lines }) => lines.flatMap(({ covers }) => covers)));
      const gates = doc.nodes.filter(({ data }) => data.nodeType === "logic_gate").map(({ id }) => id);
      expect(doc.nodes.map(({ id }) => id).filter((id) => !covered.has(id) && !gates.includes(id))).toEqual([]);
      expect(sections.flatMap(({ lines }) => lines.map(({ parts }) => partsText(parts))).join("\n")).not.toMatch(/undefined|null|NaN|\[object/);
    }
  });

  it("says a volume rule in words, and any other formula as it is", () => {
    const said = (expression: string) => outline(docFromGraph({
      ...blankGraph(KODEX, "x", "x"), nodes: [{ id: "f", type: "formula_condition", config: { expression }, ui_position: { x: 0, y: 0 } }],
    })).entry;
    expect(said("volume >= 2 * sma(volume, 20)[1]")).toEqual([expect.stringContaining("거래량이 직전 20일 평균의 2배 이상이면")]);
    expect(said("close > open")).toEqual([expect.stringContaining("close > open")]);
  });

  it("speaks for the blocks that trade by themselves", () => {
    const alone = (type: string, config: Record<string, unknown>) => outline(docFromGraph({
      ...blankGraph(KODEX, "x", "x"), nodes: [{ id: "a", type, config: { ...defaultConfig(type), ...config }, ui_position: { x: 0, y: 0 } }],
    }));
    expect(alone("universe_rank", { symbols: [KODEX, { exchange: "KRX", ticker: "005930" }, { exchange: "KRX", ticker: "000660" }], top_n: 1, keep_rank: 2 })).toMatchObject({
      universe: [expect.stringMatching(/^3종목: KODEX 200/)],
      entry: [expect.stringContaining("매달 3종목 중 점수가 높은 1개를 보유"), expect.stringContaining("126일 수익률"), "수익률이 0보다 큰 종목만 삽니다"],
      exit: ["2위 밖으로 밀린 종목을 팝니다"],
    });
    expect(alone("rebalance_allocator", { target_weights: { "KRX:069500": "0.6" } })).toMatchObject({ universe: ["KODEX 200 60%"], exit: [expect.stringContaining("넘친 만큼 팝니다"), "이 전략이 산 주식만 팝니다"] });
    expect(alone("disclosure_replay", {})).toMatchObject({ exit: ["산 뒤 90일이 지나면 모두 팝니다"], run: [expect.stringContaining("실제 주문은 내지 않습니다")] });
  });
});
