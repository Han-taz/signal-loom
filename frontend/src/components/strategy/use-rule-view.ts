"use client";

import { useMemo, useRef } from "react";

import type { RulePreviewState } from "@/components/strategy/use-rule-preview";
import { useSymbolNames } from "@/components/strategy/use-symbol-names";
import { useI18n } from "@/design-system/i18n";
import { isCondition, leavesOf, readRuleFlow, type RuleFlow } from "@/lib/rule-flow";
import { layoutRule, type RuleLayout } from "@/lib/rule-layout";
import { readOutline, symbolsOf, type OutlineSection } from "@/lib/rule-outline";
import { describeNode, nodeHint, partsText, type Part, type TextContext } from "@/lib/rule-text";
import { SymbolSchema } from "@/lib/schemas";
import { symbolKey } from "@/lib/symbols";
import { localized, type BlockCatalog } from "@/lib/workflow-blocks";
import type { EditorDoc } from "@/lib/workflow-editor";
import type { StrategyFlowNode } from "@/lib/workflow-graph";
import { validateDoc, type Issue } from "@/lib/workflow-validate";

export type BlockChange = "added" | "changed" | "removed";

export interface MatchView { readonly ready: number; readonly matched: number; readonly old: boolean }

/** Everything a block shows. The object stays the same while its content does, so only changed blocks redraw. */
export interface BlockView extends Record<string, unknown> {
  readonly nodeId: string;
  readonly nodeType: string;
  readonly title: string;
  readonly role: "buy" | "sell" | null;
  readonly parts: readonly Part[];
  readonly hint: string | null;
  /** What happens when the condition is true, and when it is not. */
  readonly effect: string | null;
  readonly issue: { readonly severity: Issue["severity"]; readonly text: string; readonly more: number } | null;
  readonly match: MatchView | null;
  readonly counts: boolean;
  readonly change: BlockChange | null;
}

export interface RuleView {
  readonly doc: EditorDoc;
  readonly catalog: BlockCatalog;
  readonly flow: RuleFlow;
  readonly layout: RuleLayout;
  readonly outline: readonly OutlineSection[];
  readonly blocks: ReadonlyMap<string, BlockView>;
  readonly issues: readonly Issue[];
  readonly matches: ReadonlyMap<string, MatchView>;
  readonly names: ReadonlyMap<string, string>;
  readonly changes: ReadonlyMap<string, BlockChange>;
}

/** A proposed strategy with the blocks it takes away still in the picture. */
export interface ComparedDoc { readonly doc: EditorDoc; readonly changes: ReadonlyMap<string, BlockChange> }

export function compareDocs(before: EditorDoc, after: EditorDoc): ComparedDoc {
  const changes = new Map<string, BlockChange>();
  const inputs = (doc: EditorDoc, id: string) => doc.edges.filter(({ target }) => target === id).map(({ source }) => source).sort().join();
  const old = new Map(before.nodes.map((node) => [node.id, node]));
  for (const node of after.nodes) {
    const was = old.get(node.id);
    if (!was) changes.set(node.id, "added");
    else if (was.data.nodeType !== node.data.nodeType || JSON.stringify(was.data.config) !== JSON.stringify(node.data.config)
      || inputs(before, node.id) !== inputs(after, node.id)) changes.set(node.id, "changed");
  }
  const kept = new Set(after.nodes.map(({ id }) => id));
  const removed = before.nodes.filter(({ id }) => !kept.has(id));
  for (const { id } of removed) changes.set(id, "removed");
  return { doc: { ...after, nodes: [...after.nodes, ...removed] }, changes };
}

const NONE: ReadonlyMap<string, BlockChange> = new Map();
const NO_ISSUES: readonly Issue[] = [];

interface RuleViewInput {
  doc: EditorDoc;
  catalog: BlockCatalog;
  preview?: RulePreviewState;
  /** Problems the server reported for exactly this document. */
  serverIssues?: readonly Issue[];
  changes?: ReadonlyMap<string, BlockChange>;
}

export function useRuleView({ doc, catalog, preview, serverIssues = NO_ISSUES, changes = NONE }: RuleViewInput): RuleView {
  const ko = useI18n().locale === "ko";
  const names = useSymbolNames(useMemo(() => symbolsOf(doc.nodes), [doc.nodes]));

  const rule = useMemo(() => {
    const flow = readRuleFlow(doc, catalog);
    const chained = flow.chains.flatMap(({ priceId }) => symbolOf(doc.nodes.find(({ id }) => id === priceId)) ?? []);
    // Before the blocks lead to an order, the only stock there is counts as the traded one.
    const traded = new Set(chained.length ? chained : doc.nodes.flatMap((node) => node.data.nodeType === "ohlcv_data" ? symbolOf(node) ?? [] : []));
    const context: TextContext = { ko, doc, names, traded: traded.size === 1 ? [...traded][0] ?? null : null };
    const issues = [...serverIssues, ...validateDoc(doc, catalog)].filter(({ nodeId }) => nodeId === null || changes.get(nodeId) !== "removed");
    const problems = new Set(issues.flatMap(({ nodeId }) => nodeId ?? []));
    return { flow, context, issues, layout: layoutRule(doc, catalog, flow, problems), outline: readOutline(context, flow, catalog) };
  }, [catalog, changes, doc, ko, names, serverIssues]);

  const matches = useMemo(() => {
    const data = preview?.kind === "ready" ? preview.data : preview?.kind === "loading" ? preview.last : null;
    return new Map(data?.conditions.map((item): [string, MatchView] => [item.node_id, { ready: item.ready_days, matched: item.matched_days, old: preview?.kind === "loading" }]));
  }, [preview]);

  const kept = useRef(new Map<string, { key: string; view: BlockView }>());
  const blocks = useMemo(() => {
    const { flow, context, issues } = rule;
    const buys = new Set(flow.chains.flatMap(({ entry }) => leavesOf(entry).map(({ nodeId }) => nodeId)));
    const next = new Map<string, BlockView>();
    const cache = new Map<string, { key: string; view: BlockView }>();
    for (const node of doc.nodes) {
      const { id, data: { nodeType } } = node;
      const own = issues.filter(({ nodeId }) => nodeId === id);
      const main = own.find(({ severity }) => severity === "error") ?? own[0];
      const block = catalog.get(nodeType);
      const counts = isCondition(nodeType) && flow.used.has(id);
      const view: BlockView = {
        nodeId: id, nodeType,
        title: block ? localized(block.label, ko) : nodeType,
        role: isCondition(nodeType) || nodeType === "position_guard" || nodeType === "ai_signal"
          ? (buys.has(id) && !sellsWhenTrue(node) ? "buy" : flow.exitIds.has(id) ? "sell" : null) : null,
        parts: describeNode(context, node),
        hint: nodeHint(context, node),
        effect: isCondition(nodeType) ? effectOf(node, ko) : null,
        issue: main ? { severity: main.severity, text: localized(main.text, ko), more: own.length - 1 } : null,
        match: counts ? matches.get(id) ?? null : null,
        counts,
        change: changes.get(id) ?? null,
      };
      const key = JSON.stringify(view);
      const before = kept.current.get(id);
      const entry = before?.key === key ? before : { key, view };
      cache.set(id, entry);
      next.set(id, entry.view);
    }
    kept.current = cache;
    return next;
  }, [catalog, changes, doc.nodes, ko, matches, rule]);

  return useMemo(() => ({
    doc, catalog, names, changes, blocks, matches, flow: rule.flow, layout: rule.layout, outline: rule.outline, issues: rule.issues,
  }), [blocks, catalog, changes, doc, matches, names, rule]);
}

function symbolOf(node: StrategyFlowNode | undefined): string | null {
  const symbol = SymbolSchema.safeParse(node?.data.config.symbol).data;
  return symbol ? symbolKey(symbol) : null;
}

const sellsWhenTrue = ({ data: { config } }: StrategyFlowNode) => config.emit_direction === "bearish";

function effectOf({ data: { config } }: StrategyFlowNode, ko: boolean): string {
  const words: Record<string, string> = ko ? { bullish: "매수", bearish: "매도", neutral: "그대로" } : { bullish: "buy", bearish: "sell", neutral: "wait" };
  const pass = words[String(config.emit_direction ?? "bullish")] ?? "?";
  const fail = words[String(config.else_direction ?? "neutral")] ?? "?";
  return ko ? `맞으면 ${pass} · 아니면 ${fail}` : `True: ${pass} · Not: ${fail}`;
}

/** A short name for the block, as the agent pane and the connect menu use it. */
export function blockLabel(view: BlockView | undefined, id: string): string {
  return view ? `${view.title}: ${partsText(view.parts)}` : id;
}
