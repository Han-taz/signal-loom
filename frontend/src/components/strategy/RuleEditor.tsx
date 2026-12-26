"use client";

import { LayoutGrid, Plus, TriangleAlert, X } from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState, type KeyboardEvent } from "react";
import { createPortal } from "react-dom";
import { z } from "zod";

import { useWorkbench } from "@/components/frame/workbench";
import { BlockPalette } from "@/components/strategy/BlockPalette";
import { BlockSettings } from "@/components/strategy/BlockSettings";
import { FaceSwitch, type Face } from "@/components/strategy/FaceSwitch";
import { Popover } from "@/components/strategy/Popover";
import { PriceStrip, refusalTexts } from "@/components/strategy/PriceStrip";
import { type GraphActions } from "@/components/strategy/RuleBlock";
import { RuleGraph } from "@/components/strategy/RuleGraph";
import { RuleOutline, type OutlineAdd } from "@/components/strategy/RuleOutline";
import type { useRulePreview } from "@/components/strategy/use-rule-preview";
import { blockLabel, type RuleView } from "@/components/strategy/use-rule-view";
import { isTyping, type WorkflowEditor } from "@/components/strategy/use-workflow-editor";
import { Button } from "@/components/ui";
import { useCopy, useI18n } from "@/design-system/i18n";
import { addCondition, addGuard, CONDITION_STARTS, keepWhenFalse, removeGuard, sellWhenEntryFails, type ActionResult, type ConditionRole, type ConditionStart } from "@/lib/rule-actions";
import { tidy } from "@/lib/rule-layout";
import type { OutlineLine, SectionId } from "@/lib/rule-outline";
import { OneShareNotice } from "@/components/strategy/OneShareNotice";
import { ruleWarnings, type RuleWarning } from "@/lib/rule-warnings";
import { applyValue, partsText, symbolText, withEnoughHistory } from "@/lib/rule-text";
import { SymbolSchema } from "@/lib/schemas";
import { blocksAfter, blocksBetween, type Block, type LocalizedText } from "@/lib/workflow-blocks";
import {
  connect, connectionProblem, copyBlocks, duplicateNode, insertBlock, MAX_NODES, openPort, pasteBlocks, portStates, removalProblem, removeCanvasEdges, removeNodes, rewire,
  setSources, suggestSource, updateConfig, type BlockClip, type CanvasEdge, type EditorDoc, type Link,
} from "@/lib/workflow-editor";
import type { LlmModelsResponse } from "@/lib/workflow-schemas";
import { readPref, writePref } from "@/lib/viewer-prefs";
import { cn } from "@/lib/utils";

/** Copied blocks, kept for this visit so they can be pasted into another strategy. */
let clipboard: BlockClip | null = null;

interface Point { readonly x: number; readonly y: number }
type Open =
  | { readonly kind: "palette"; readonly anchor: Point; readonly after: string | null; readonly edge: CanvasEdge | null }
  | { readonly kind: "condition"; readonly anchor: Point; readonly role: ConditionRole }
  | { readonly kind: "connect"; readonly anchor: Point; readonly from: string };

const NOTICE_MS = 9_000;
const FULL: LocalizedText = { ko: `블록은 ${MAX_NODES}개까지 쓸 수 있습니다.`, en: `A strategy can have up to ${MAX_NODES} blocks.` };

interface RuleEditorProps {
  /** Where the buttons go: the free end of the tab row, so the graph keeps the height. */
  tools: HTMLElement | null;
  editor: WorkflowEditor;
  view: RuleView;
  preview: ReturnType<typeof useRulePreview>;
  /** Block types this server can run. */
  offered: readonly Block[];
  llmModels: LlmModelsResponse | null;
  onRefreshModels: () => void;
  /** A proposal is on screen instead of the strategy. It can be read, not edited. */
  proposed: boolean;
  onCloseProposal: () => void;
  /** False while another tab covers the editor, so its shortcuts rest. */
  active: boolean;
}

/** The graph and the outline of one strategy, side by side, with one selection. */
export function RuleEditor({ tools, editor, view, preview, offered, llmModels, onRefreshModels, proposed, onCloseProposal, active }: RuleEditorProps) {
  const t = useCopy();
  const { phone } = useWorkbench();
  const { doc, edit, selectedIds, selectedId, selectNode, selectNodes } = editor;
  const { catalog } = view;
  const root = useRef<HTMLDivElement>(null);
  const [face, setFace] = useState<Face>(() => typeof window === "undefined" ? "graph" : readPref("rule.face", z.enum(["graph", "outline"])) ?? (phone ? "outline" : "graph"));
  const [settings, setSettings] = useState(false);
  const [open, setOpen] = useState<Open | null>(null);
  const [notice, setNotice] = useState<{ doc: EditorDoc; text: LocalizedText } | null>(null);
  const close = useCallback(() => setOpen(null), []);
  // Said about one state of the strategy, so the next edit takes it away. It also leaves by itself.
  const said = notice?.doc === doc ? notice.text : null;
  const say = useCallback((text: LocalizedText | null) => setNotice(text && { doc, text }), [doc]);
  useEffect(() => setNotice(null), [doc]);
  useEffect(() => {
    if (!notice) return;
    const timer = window.setTimeout(() => setNotice(null), NOTICE_MS);
    return () => window.clearTimeout(timer);
  }, [notice]);

  /** Runs an edit built from the document on screen, and selects what it made. */
  const run = useCallback((result: ActionResult | null) => {
    if (!result) return;
    if (result.doc.nodes.length > MAX_NODES) say(FULL);
    else edit(() => result.doc, { select: result.id });
  }, [edit, say]);

  const changeValue = useCallback<GraphActions["onChange"]>((part, value) => {
    edit((current) => applyValue(current, part, value), { tag: `${part.nodeId}:${part.field}`, select: part.nodeId });
  }, [edit]);

  const focusBlock = useCallback((id: string) => {
    window.requestAnimationFrame(() => root.current?.querySelector<HTMLElement>(`.react-flow__node[data-id="${CSS.escape(id)}"]`)?.focus({ preventScroll: true }));
  }, []);

  const remove = useCallback((ids: readonly string[], lines: readonly CanvasEdge[] = []) => {
    const cut = removeCanvasEdges(doc, catalog, lines);
    const problem = removalProblem(cut, catalog, ids);
    say(problem);
    if (problem) return;
    const next = removeNodes(cut, catalog, ids);
    edit(() => next);
    // The keyboard stays in the graph, on a block that read or fed the one that went.
    if (!root.current?.querySelector(".sl-rule-graph-pane")?.contains(document.activeElement)) return;
    const near = doc.edges.find(({ source, target }) => ids.includes(source) !== ids.includes(target) && next.nodes.some(({ id }) => id === (ids.includes(source) ? target : source)));
    const to = near ? (ids.includes(near.source) ? near.target : near.source) : next.nodes[0]?.id;
    if (to) focusBlock(to);
  }, [catalog, doc, edit, focusBlock, say]);

  const duplicate = useCallback((id: string) => {
    if (doc.nodes.length >= MAX_NODES) say(FULL);
    else run(duplicateNode(doc, catalog, id));
  }, [catalog, doc, run, say]);

  const chain = view.flow.chains.length === 1 ? view.flow.chains[0] : undefined;
  const sell = useCallback((how: "entry_fails" | "stop_loss") => {
    if (!chain) return;
    if (how === "entry_fails") edit((current) => sellWhenEntryFails(current, catalog, chain));
    else run(addGuard(doc, catalog, chain, "stop_loss_pct"));
  }, [catalog, chain, doc, edit, run]);

  const refusal = useCallback((source: string, target: string): LocalizedText | null => {
    if (openPort(doc, catalog, source, target)) return null;
    const ports = catalog.get(doc.nodes.find(({ id }) => id === target)?.data.nodeType ?? "")?.inputs ?? [];
    return connectionProblem(doc, catalog, { source, target, port: ports[0]?.port ?? "" });
  }, [catalog, doc]);

  /** Connects to the named input, or to the one that fits when a block was hit instead of a dot. */
  const link = useCallback((wanted: Link) => {
    const exact = wanted.port !== "" && !connectionProblem(doc, catalog, wanted) ? wanted : openPort(doc, catalog, wanted.source, wanted.target);
    if (exact) edit(() => connect(doc, catalog, exact), { select: wanted.target });
    else say(refusal(wanted.source, wanted.target));
  }, [catalog, doc, edit, refusal, say]);

  const openSettings = useCallback((id: string) => {
    selectNode(id);
    setSettings(true);
    window.requestAnimationFrame(() => root.current?.querySelector<HTMLElement>("[data-testid=block-settings] :is(select, input, textarea)")?.focus({ preventScroll: true }));
  }, [selectNode]);

  const actions = useMemo((): GraphActions => ({
    catalog, readOnly: proposed, onChange: changeValue, onSelect: selectNode, refusal,
    onSettings: openSettings,
    onAddAfter: (after, anchor) => setOpen({ kind: "palette", anchor, after, edge: null }),
    onConnectFrom: (from, anchor) => setOpen({ kind: "connect", anchor, from }),
    onDuplicate: duplicate, onRemove: (id) => remove([id]),
    onKeepWhenFalse: (id) => edit((current) => keepWhenFalse(current, id), { select: id }),
    onAddEntry: (anchor) => setOpen({ kind: "condition", role: "entry", anchor }), onSell: sell, canFollow: (type) => blocksAfter(offered, type).length > 0,
  }), [catalog, changeValue, duplicate, edit, offered, openSettings, proposed, refusal, remove, selectNode, sell]);

  /** Puts the focus on the first value of a sentence, ready to change. */
  function focusLine(id: string, field?: string) {
    const value = field === undefined ? "[data-field]" : `[data-field="${field}"]`;
    window.requestAnimationFrame(() => root.current?.querySelector<HTMLElement>(`[data-covers~="${CSS.escape(id)}"] ${value}`)?.focus());
  }
  function focusSection(id: SectionId) {
    window.requestAnimationFrame(() => root.current?.querySelector<HTMLElement>(`[data-testid="section-${id}"] :is(button, select)`)?.focus());
  }

  function add(type: string, place: { after: string | null; edge?: CanvasEdge | null; position?: Point; loose?: boolean }) {
    setOpen(null);
    if (doc.nodes.length >= MAX_NODES) {
      say(FULL);
      return;
    }
    const { edge, after, position, loose } = place;
    if (edge) {
      const between = insertBlock(doc, catalog, { type, after: edge.source, between: { source: edge.source, target: edge.target, port: edge.targetHandle ?? "" } });
      run(between);
      focusBlock(between.id);
      return;
    }
    const near = loose ? { after: null } : after ? { after } : suggestSource(doc, catalog, type, selectedId);
    const added = insertBlock(doc, catalog, { type, ...near, position });
    run(added);
    focusBlock(added.id);
  }

  function addStart(start: ConditionStart, from: "graph" | "outline") {
    setOpen(null);
    const added = addCondition(doc, catalog, start, chain);
    run(added);
    if (added.doc.nodes.length > MAX_NODES) return;
    if (from === "graph") focusBlock(added.id);
    else focusLine(added.id);
  }

  function addFromOutline(what: OutlineAdd) {
    if (what.kind === "condition") setOpen({ kind: "condition", role: what.role, anchor: what.anchor });
    else if (what.kind === "sell_when_entry_fails") {
      sell("entry_fails");
      focusSection("exit");
    } else if (chain) {
      const added = addGuard(doc, catalog, chain, what.field);
      run(added);
      if (added) focusLine(added.id, what.field);
    }
  }

  function removeLine({ key, nodeId, covers, remove: how }: OutlineLine) {
    if (nodeId === null || !how) return;
    const section = view.outline.find(({ lines }) => lines.some((line) => line.key === key))?.id;
    if (section) focusSection(section);
    if (how.kind === "exit-side") edit((current) => keepWhenFalse(current, nodeId));
    else if (how.kind === "guard") edit((current) => removeGuard(current, catalog, nodeId, how.field));
    else {
      // Indicators that only this sentence used go with it.
      const helpers = covers.filter((id) => id !== nodeId && doc.edges.every(({ source, target }) => source !== id || target === nodeId));
      remove([nodeId, ...helpers]);
    }
  }

  function onGraphKey(event: KeyboardEvent<HTMLDivElement>) {
    if (isTyping(event.target) || event.metaKey || event.ctrlKey || proposed) return;
    const inBlock = event.target instanceof HTMLElement ? event.target.closest<HTMLElement>(".react-flow__node") : null;
    const id = selectedId ?? inBlock?.dataset.id;
    if (!id) return;
    const anchor = () => {
      const box = root.current?.querySelector(`.react-flow__node[data-id="${CSS.escape(id)}"]`)?.getBoundingClientRect();
      return { x: box?.left ?? 80, y: box?.bottom ?? 80 };
    };
    const onControl = event.target instanceof HTMLButtonElement;
    const type = doc.nodes.find((node) => node.id === id)?.data.nodeType ?? "";
    if (event.key === "Enter" && !onControl) openSettings(id);
    else if (event.key === " " && !onControl) selectNode(id); else if ((event.key === "a" || event.key === "A" || event.key === "+") && blocksAfter(offered, type).length) {
      setOpen({ kind: "palette", anchor: anchor(), after: id, edge: null });
    } else if (event.key === "c" || event.key === "C") {
      setOpen({ kind: "connect", anchor: anchor(), from: id });
    } else if (event.key.startsWith("Arrow")) {
      if (event.altKey) {
        const step = { ArrowLeft: [-10, 0], ArrowRight: [10, 0], ArrowUp: [0, -10], ArrowDown: [0, 10] }[event.key];
        if (step) move(new Map(doc.nodes.map((node) => {
          const at = placeOf(node.id) ?? node.position;
          return [node.id, selectedIds.includes(node.id) ? { x: at.x + step[0]!, y: at.y + step[1]! } : at];
        })), "move");
      } else {
        const next = connected(id, event.key) ?? neighbour(id, event.key);
        if (next) { selectNode(next); focusBlock(next); }
      }
    } else return;
    event.preventDefault();
    event.stopPropagation();
  }

  const placeOf = (id: string): Point | undefined => doc.arranged ? doc.nodes.find((node) => node.id === id)?.position : view.layout.positions.get(id);
  /** Up and down follow the lines, to the topmost block they lead to. */
  function connected(id: string, key: string): string | null {
    if (key !== "ArrowUp" && key !== "ArrowDown") return null;
    const ends = doc.edges.flatMap(({ source, target }) => key === "ArrowDown" ? (source === id ? [target] : []) : target === id ? [source] : []);
    return ends.sort((a, b) => (placeOf(a)?.y ?? 0) - (placeOf(b)?.y ?? 0) || (placeOf(a)?.x ?? 0) - (placeOf(b)?.x ?? 0))[0] ?? null;
  }
  /** The nearest block in the direction of an arrow key. */
  function neighbour(id: string, key: string): string | null {
    const from = placeOf(id);
    if (!from) return null;
    const vertical = key === "ArrowUp" || key === "ArrowDown";
    const sign = key === "ArrowDown" || key === "ArrowRight" ? 1 : -1;
    let best: { id: string; cost: number } | null = null;
    for (const node of doc.nodes) {
      const to = placeOf(node.id);
      if (!to || node.id === id) continue;
      const along = sign * (vertical ? to.y - from.y : to.x - from.x);
      const across = Math.abs(vertical ? to.x - from.x : to.y - from.y);
      if (along <= 1) continue;
      const cost = along + across * 2;
      if (!best || cost < best.cost) best = { id: node.id, cost };
    }
    return best?.id ?? null;
  }

  function move(positions: ReadonlyMap<string, Point>, tag?: string) {
    edit((current) => ({
      ...current, arranged: true,
      nodes: current.nodes.map((node) => { const at = positions.get(node.id); return at ? { ...node, position: { x: Math.round(at.x), y: Math.round(at.y) } } : node; }),
    }), { tag });
  }

  // Copy, cut, paste and duplicate work wherever the focus is, except inside a field.
  useEffect(() => {
    if (!active || proposed) return;
    function onKeyDown(event: globalThis.KeyboardEvent) {
      if (!(event.metaKey || event.ctrlKey) || event.altKey || event.shiftKey || isTyping(event.target)) return;
      const key = event.key.toLowerCase();
      if ((key === "c" || key === "x") && window.getSelection()?.toString()) return;
      if ((key === "c" || key === "x") && selectedIds.length) {
        clipboard = copyBlocks(doc, catalog, selectedIds);
        if (key === "x") remove(selectedIds);
      } else if (key === "v" && clipboard) {
        const pasted = pasteBlocks(doc, catalog, clipboard);
        if (pasted) edit(() => pasted.doc, { select: pasted.ids });
        else say(FULL);
      } else if (key === "d" && selectedId) duplicate(selectedId);
      else return;
      event.preventDefault();
    }
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [active, catalog, doc, duplicate, edit, proposed, remove, say, selectedId, selectedIds]);

  const node = doc.nodes.find(({ id }) => id === selectedId);
  const showSettings = settings && node !== undefined && !proposed;
  const update = (id: string, changes: Record<string, unknown>) => edit((current) => {
    const next = updateConfig(current, id, changes);
    return "period" in changes || "indicator" in changes ? withEnoughHistory(next) : next;
  }, { tag: `${id}:${Object.keys(changes).join()}` });

  const traded = chain?.priceId ? SymbolSchema.safeParse(doc.nodes.find(({ id }) => id === chain.priceId)?.data.config.symbol).data ?? null : null;
  const { locale } = useI18n();
  const data = preview.state.kind === "ready" ? preview.state.data : null;
  const warnings = useMemo(() => ruleWarnings({
    doc, catalog, chain, preview: data, say: (id) => partsText(view.blocks.get(id)?.parts ?? []), refusals: refusalTexts(data, locale),
  }), [catalog, chain, data, doc, locale, view.blocks]);
  const ruleNodes = useMemo(() => doc.nodes.map(({ id, data: block }) => ({ id, type: block.nodeType, config: block.config })), [doc.nodes]);
  const blockNames = useMemo(() => new Map(doc.nodes.map(({ id }) => [id, blockLabel(view.blocks.get(id), id)])), [doc.nodes, view.blocks]);
  const errors = view.issues.filter(({ severity }) => severity === "error");
  const palette = open?.kind === "palette" ? open : null;
  const paletteBlocks = !palette ? [] : palette.edge
    ? blocksBetween(offered, catalog, typeOf(doc, palette.edge.source), typeOf(doc, palette.edge.target), palette.edge.targetHandle ?? "")
    : palette.after ? blocksAfter(offered, typeOf(doc, palette.after)) : offered;
  // Whole conditions fit after prices, or anywhere when no place was chosen.
  const singleRule = view.flow.chains.length <= 1 && !view.flow.standalone.length;
  const paletteStarts = !palette || palette.edge || !singleRule || (palette.after && typeOf(doc, palette.after) !== "ohlcv_data") ? []
    : CONDITION_STARTS.filter(({ role }) => role === "entry" || chain?.entry);
  const title = (id: string) => view.blocks.get(id)?.title ?? id;

  function changeFace(next: Face) {
    setFace(next);
    writePref("rule.face", next);
  }

  return (
    <div ref={root} className="sl-rule-tab" data-face={face} data-settings={showSettings || undefined} data-proposed={proposed || undefined}>
      {tools && createPortal(<>
        <span className="sl-rule-switch mr-1"><FaceSwitch face={face} onChange={changeFace} /></span>
        <Button size="sm" variant="outline" data-testid="open-palette" disabled={proposed || doc.nodes.length >= MAX_NODES} onClick={(event) => {
          const box = event.currentTarget.getBoundingClientRect();
          setOpen({ kind: "palette", anchor: { x: box.left, y: box.bottom }, after: null, edge: null });
        }}><Plus size={14} aria-hidden />{t("블록 추가", "Add a block")}</Button>
        <Button size="sm" variant="ghost" className="max-[759px]:hidden" data-testid="auto-layout" disabled={proposed || !doc.arranged} title={t("블록을 위에서 아래로 다시 놓습니다", "Places the blocks top to bottom again")}
          onClick={() => edit((current) => tidy(current, catalog), { refit: true })}><LayoutGrid size={14} aria-hidden />{t("자동 정렬", "Tidy up")}</Button>
        {errors.length > 0 && !proposed && (
          <button type="button" className="ml-auto truncate rounded-sm px-1.5 text-xs font-medium text-warning-text underline-offset-2 hover:underline" onClick={() => { const first = errors.find(({ nodeId }) => nodeId !== null); if (first?.nodeId) selectNode(first.nodeId); }}>
            {t(`고칠 점 ${errors.length}개`, `${errors.length} to fix`)}
          </button>
        )}
      </>, tools)}
      {proposed && (
        <div role="status" data-testid="proposal-bar" className="flex min-h-8 shrink-0 items-center gap-2 border-b border-signal bg-signal-surface px-3 text-xs font-medium">
          <span>{t("AI가 제안한 모습입니다. 아직 적용되지 않았습니다.", "This is what the AI proposes. It is not applied.")}</span>
          <button type="button" className="ml-auto flex shrink-0 items-center gap-1 underline underline-offset-2" onClick={onCloseProposal}><X size={13} aria-hidden />{t("미리 보기 닫기", "Close preview")}</button>
        </div>
      )}
      <div className="sl-rule-body">
        <div className="sl-rule-graph-pane">
          <RuleGraph view={view} actions={actions} selectedIds={selectedIds} onSelect={selectNodes} viewKey={proposed ? "proposal" : editor.view}
            onMove={move} onConnect={link} onRewire={(edge, wanted) => {
              const next = rewire(doc, catalog, edge, wanted);
              if (next === doc) say(refusal(wanted.source, wanted.target) ?? connectionProblem(doc, catalog, wanted));
              else edit(() => next, { select: wanted.target });
            }}
            onRemoveLines={(lines, ids) => remove(ids, lines)}
            canInsert={(edge) => !proposed && blocksBetween(offered, catalog, typeOf(doc, edge.source), typeOf(doc, edge.target), edge.targetHandle ?? "").length > 0}
            onInsert={(edge, anchor) => setOpen({ kind: "palette", anchor, after: null, edge })}
            onConnectToNew={(after, anchor) => { if (blocksAfter(offered, typeOf(doc, after)).length) setOpen({ kind: "palette", anchor, after, edge: null }); }}
            onDropBlock={(type, target) => {
              if (target.kind === "edge" && blocksBetween(offered, catalog, typeOf(doc, target.edge.source), typeOf(doc, target.edge.target), target.edge.targetHandle ?? "").some((block) => block.type === type)) {
                add(type, { after: null, edge: target.edge });
              } else if (target.kind === "block" && blocksAfter(offered, typeOf(doc, target.id)).some((block) => block.type === type)) add(type, { after: target.id });
              else if (target.kind === "empty") add(type, { after: null, loose: true, position: target.position });
              else say({ ko: `‘${catalog.get(type)?.label.ko ?? type}’ 블록은 거기에 이을 수 없습니다. 빈 곳에 놓고 나중에 연결하세요.`, en: `“${catalog.get(type)?.label.en ?? type}” does not fit there. Drop it on empty space and connect it later.` });
            }}
            onKey={onGraphKey} />
          {said && <p role="alert" data-testid="graph-notice" className="absolute bottom-12 left-1/2 z-10 w-max max-w-[90%] -translate-x-1/2 rounded-md border border-warning-border bg-warning-surface px-3 py-1.5 text-xs font-medium text-warning-text shadow-sm">{t(said.ko, said.en)}</p>}
        </div>
        <div className="sl-rule-outline-pane">
          {said && <p role="status" className="sl-rule-said border-b border-warning-border bg-warning-surface px-3 py-1.5 text-xs font-medium text-warning-text">{t(said.ko, said.en)}</p>}
          <RuleOutline view={view} selectedIds={selectedIds} onSelect={selectNode} onChange={proposed ? undefined : changeValue}
            onRemove={proposed ? undefined : removeLine} onAdd={proposed ? undefined : addFromOutline} onSettings={proposed ? undefined : actions.onSettings} />
        </div>
        {showSettings && (
          <aside aria-label={t("블록 설정", "Block settings")} className="sl-rule-settings" onKeyDown={(event) => { if (event.key === "Escape") { setSettings(false); focusBlock(node.id); } }}>
            <BlockSettings key={node.id} node={node} catalog={catalog} ports={portStates(doc, catalog, node.id)} issues={view.issues.filter(({ nodeId }) => nodeId === node.id)} names={view.names} blockNames={blockNames}
              llmModels={llmModels} onRefreshModels={onRefreshModels} onUpdate={(changes) => update(node.id, changes)}
              onSetSources={(port, sources, extra = {}) => edit((current) => updateConfig(setSources(current, catalog, node.id, port, sources), node.id, extra))}
              onNeedHistory={(bars) => edit((current) => {
                const source = current.nodes.find(({ id }) => id === node.data.config.source_node_id);
                return source && Number(source.data.config.lookback ?? 60) < bars ? updateConfig(current, source.id, { lookback: Math.min(2000, bars + 10) }) : current;
              }, { tag: `${node.id}:expression` })}
              onReplaceConfig={(config) => edit((current) => ({ ...current, nodes: current.nodes.map((item) => item.id === node.id ? { ...item, data: { ...item.data, config } } : item) }))}
              onDuplicate={() => duplicate(node.id)} onDelete={() => remove([node.id])} onClose={() => setSettings(false)} />
          </aside>
        )}
      </div>
      {!proposed && <RuleWarningLines warnings={warnings} onSelect={selectNode} />}
      {!proposed && <OneShareNotice nodes={ruleNodes} />}
      <PriceStrip symbol={traded} name={traded && symbolText(traded, view.names, t("ko", "en") === "ko")} preview={preview.state} onRetry={preview.retry} onFetchPrices={(symbols) => void preview.fetchPrices(symbols)} />
      {palette && (
        <BlockPalette label={t("블록 추가", "Add a block")} starts={paletteStarts} blocksFirst={!palette.after} onPickStart={(start) => addStart(start, "graph")} blocks={paletteBlocks} anchor={palette.anchor} draggable={!palette.after && !palette.edge} onClose={close}
          hint={palette.edge ? t(`‘${title(palette.edge.source)}’과 ‘${title(palette.edge.target)}’ 사이에 넣기`, `Between “${title(palette.edge.source)}” and “${title(palette.edge.target)}”`)
            : palette.after ? t(`‘${title(palette.after)}’ 다음에 잇기`, `After “${title(palette.after)}”`) : t("누르면 맞는 블록에 이어집니다. 끌어서 블록이나 선 위에 놓으면 그 자리에 들어갑니다", "Click to connect it where it fits, or drag it onto a block or a line")}
          onPick={(type) => add(type, { after: palette.after, edge: palette.edge })} />
      )}
      {open?.kind === "condition" && (
        <BlockPalette label={open.role === "entry" ? t("사는 조건", "Buying rule") : t("파는 조건", "Selling rule")} anchor={open.anchor} onClose={close}
          starts={CONDITION_STARTS.filter(({ role }) => role === open.role)} blocks={[]} onPickStart={(start) => addStart(start, "outline")} onPick={() => undefined}
          hint={open.role === "exit" ? t("하나라도 맞으면 모두 팝니다. 값은 넣은 뒤에 바꿉니다.", "Any one of them sells everything. Change the values afterwards.")
            : chain?.entry ? t("앞의 조건과 함께 모두 맞아야 삽니다. 값은 넣은 뒤에 바꿉니다.", "All conditions must hold to buy. Change the values afterwards.")
              : t("고른 뒤 숫자를 눌러 바꿉니다.", "Pick one, then click its numbers to change them.")} />
      )}
      {open?.kind === "connect" && (
        <Popover anchor={open.anchor} label={t("연결할 블록", "Block to connect to")} onClose={close} className="w-80 p-1">
          <p className="px-2 py-1 text-xs text-muted-foreground">{t(`‘${title(open.from)}’의 결과를 읽을 블록`, `Which block reads “${title(open.from)}”`)}</p>
          <ul>
            {doc.nodes.filter(({ id }) => id !== open.from).map(({ id }) => ({ id, why: refusal(open.from, id) })).sort((a, b) => Number(a.why !== null) - Number(b.why !== null)).map(({ id, why }, index) => (
              <li key={id}>
                <button type="button" autoFocus={index === 0} disabled={why !== null} onClick={() => { setOpen(null); link({ source: open.from, target: id, port: "" }); focusBlock(id); }}
                  className={cn("w-full rounded-sm px-2 py-1 text-left hover:bg-surface-elevated focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:hover:bg-transparent", why && "text-muted-foreground")}>
                  <span className="block truncate text-sm">{blockLabel(view.blocks.get(id), id)}</span>
                  {why && <span className="block text-xs">{t(why.ko, why.en)}</span>}
                </button>
              </li>
            ))}
          </ul>
        </Popover>
      )}
    </div>
  );
}

/** Always in view, also while the price strip is closed: a rule that never trades looks finished. */
function RuleWarningLines({ warnings, onSelect }: { warnings: readonly RuleWarning[]; onSelect: (id: string) => void }) {
  const t = useCopy();
  if (warnings.length === 0) return null;
  return (
    <ul data-testid="rule-warnings" className="shrink-0 border-t border-warning-border bg-warning-surface px-3 py-1.5 text-xs text-warning-text">
      {warnings.map(({ key, text, nodeId }) => (
        <li key={key} role="status" className="flex items-start gap-1.5">
          <TriangleAlert size={13} aria-hidden className="mt-0.5 shrink-0" />
          <span>{t(text.ko, text.en)}</span>
          {nodeId !== null && <button type="button" className="ml-auto shrink-0 underline underline-offset-2" onClick={() => onSelect(nodeId)}>{t("그 블록 보기", "Show the block")}</button>}
        </li>
      ))}
    </ul>
  );
}

const typeOf = (doc: EditorDoc, id: string) => doc.nodes.find((node) => node.id === id)?.data.nodeType ?? "";
