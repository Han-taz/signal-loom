"use client";

import {
  Background, EdgeLabelRenderer, Panel, Position, ReactFlow, getSmoothStepPath, useReactFlow, useViewport,
  type Connection, type Edge, type EdgeProps, type EdgeChangeset, type EdgeTypes, type FinalConnectionState, type NodeChangeset, type NodeTypes, type ReactFlowInstance,
} from "@xyflow/react";
import { Maximize, Minus, Plus } from "lucide-react";
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, type DragEvent, type KeyboardEvent } from "react";

import { GraphContext, PromptNote, RuleBlock, RuleMirror, type GraphActions, type GraphNode } from "@/components/strategy/RuleBlock";
import type { RuleView } from "@/components/strategy/use-rule-view";
import { useCopy } from "@/design-system/i18n";
import { BLOCK_WIDTH, blockHeight, GRAPH_WIDTH, ISSUE_HEIGHT, mirrorId, NOTE_HEIGHT, portShare, PROMPT_HEIGHT } from "@/lib/rule-layout";
import { partsText } from "@/lib/rule-text";
import { canvasEdges, type CanvasEdge, type Link } from "@/lib/workflow-editor";
import { cn } from "@/lib/utils";

const NODE_TYPES: NodeTypes = { block: RuleBlock, mirror: RuleMirror, prompt: PromptNote };
const EDGE_TYPES: EdgeTypes = { rule: RuleLine };
/** The type a palette row carries while it is dragged. */
export const BLOCK_MIME = "application/x-signalloom-block";

interface Point { readonly x: number; readonly y: number }

const DOT = 12;
/**
 * Where a node's lines start and end. React Flow would otherwise measure them from the page, and a
 * node that is rebuilt before it is measured loses its lines.
 */
function dots(height: number, inputs: readonly { id: string; share: number }[], from: Position = Position.Top) {
  const size = { width: DOT, height: DOT };
  return {
    measured: { width: BLOCK_WIDTH, height },
    handles: [
      ...inputs.map(({ id, share }) => ({
        ...size, id, type: "target" as const, position: from,
        x: (from === Position.Left ? 0 : BLOCK_WIDTH * share) - DOT / 2, y: (from === Position.Left ? height / 2 : 0) - DOT / 2,
      })),
      { ...size, id: "out", type: "source" as const, position: Position.Bottom, x: (BLOCK_WIDTH - DOT) / 2, y: height - DOT / 2 },
    ],
  };
}

type RuleEdge = Edge<{ points: readonly Point[] | null; kind: "data" | "signal" | "exit" | "loose"; canvas: CanvasEdge | null; label: string | null; onAdd: ((edge: CanvasEdge, at: Point) => void) | null }, "rule">;

export interface RuleGraphProps {
  view: RuleView;
  actions: GraphActions;
  selectedIds: readonly string[];
  onSelect: (ids: readonly string[]) => void;
  /** Changes when another picture is shown, so the graph returns to its start. */
  viewKey: number | string;
  onMove?: (positions: ReadonlyMap<string, Point>) => void;
  onConnect?: (link: Link) => void;
  onRewire?: (edge: CanvasEdge, link: Link) => void;
  onRemoveLines?: (edges: readonly CanvasEdge[], ids: readonly string[]) => void;
  /** Whether a block fits on this line. */
  canInsert?: (edge: CanvasEdge) => boolean;
  onInsert?: (edge: CanvasEdge, at: Point) => void;
  /** A line dropped on empty space. */
  onConnectToNew?: (sourceId: string, at: Point) => void;
  onDropBlock?: (type: string, target: { kind: "edge"; edge: CanvasEdge } | { kind: "block"; id: string } | { kind: "empty"; position: Point }) => void;
  onKey?: (event: KeyboardEvent<HTMLDivElement>) => void;
}

/** Rounded corners along a routed line. */
function pathThrough(points: readonly Point[]): string {
  const [first, ...rest] = points;
  if (!first) return "";
  return rest.reduce((path, point, index) => {
    const next = rest[index + 1];
    if (!next) return `${path} L ${point.x} ${point.y}`;
    const before = points[index]!;
    const size = Math.min(6, Math.hypot(point.x - before.x, point.y - before.y) / 2, Math.hypot(next.x - point.x, next.y - point.y) / 2);
    const toward = (to: Point) => {
      const length = Math.hypot(to.x - point.x, to.y - point.y) || 1;
      return `${point.x + ((to.x - point.x) / length) * size} ${point.y + ((to.y - point.y) / length) * size}`;
    };
    return `${path} L ${toward(before)} Q ${point.x} ${point.y} ${toward(next)}`;
  }, `M ${first.x} ${first.y}`);
}

/** The middle of the longest stretch, where the add button does the least harm. */
function middleOf(points: readonly Point[]): Point {
  let best = { length: -1, x: 0, y: 0 };
  points.slice(1).forEach((to, index) => {
    const from = points[index]!;
    const length = Math.hypot(to.x - from.x, to.y - from.y);
    if (length > best.length) best = { length, x: (from.x + to.x) / 2, y: (from.y + to.y) / 2 };
  });
  return best;
}

function RuleLine({ sourceX, sourceY, targetX, targetY, sourcePosition, targetPosition, data, selected, markerEnd }: EdgeProps<RuleEdge>) {
  const t = useCopy();
  const [near, setNear] = useState(false);
  const [smooth, labelX, labelY] = getSmoothStepPath({ sourceX, sourceY, targetX, targetY, sourcePosition, targetPosition, borderRadius: 6 });
  const points = data?.points;
  const path = points ? pathThrough(points) : smooth;
  const middle = points ? middleOf(points) : { x: labelX, y: labelY };
  const kind = data?.kind ?? "data";
  const canvas = data?.canvas ?? null;
  return (
    <g onMouseEnter={() => setNear(true)} onMouseLeave={() => setNear(false)}>
      <path d={path} fill="none" markerEnd={markerEnd} className={cn("react-flow__edge-path !stroke-[1.5px]",
        selected || near ? "!stroke-ring !stroke-2" : kind === "data" ? "!stroke-border-strong" : "!stroke-muted-foreground",
        kind === "exit" && "[stroke-dasharray:5_4]", kind === "loose" && "!stroke-warning [stroke-dasharray:3_3]")} />
      {kind !== "exit" && <path d={path} fill="none" strokeOpacity={0} strokeWidth={16} className="react-flow__edge-interaction" />}
      <EdgeLabelRenderer>
        {data?.label && (
          <span className="pointer-events-none absolute rounded-sm bg-canvas px-1 text-xs text-muted-foreground" style={{ transform: `translate(-50%, -50%) translate(${middle.x}px, ${middle.y}px)` }}>{data.label}</span>
        )}
        {canvas && data?.onAdd && (
          <button type="button" data-testid={`insert-on-${canvas.id}`} data-line={canvas.id} aria-label={t("이 연결선에 블록 끼우기", "Insert a block on this line")} title={t("이 연결선에 블록 끼우기", "Insert a block on this line")}
            onMouseEnter={() => setNear(true)} onMouseLeave={() => setNear(false)}
            onClick={(event) => {
              const box = event.currentTarget.getBoundingClientRect();
              data.onAdd?.(canvas, { x: box.left, y: box.bottom });
            }}
            style={{ transform: `translate(-50%, -50%) translate(${middle.x}px, ${middle.y}px)` }}
            className={cn("nodrag nopan pointer-events-auto absolute grid size-5 place-items-center rounded-full border border-border-strong bg-surface text-muted-foreground hover:border-accent hover:text-foreground focus-visible:opacity-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
              near || selected ? "opacity-100" : "opacity-0 pointer-coarse:opacity-100")}>
            <Plus size={12} aria-hidden />
          </button>
        )}
      </EdgeLabelRenderer>
    </g>
  );
}

export function RuleGraph(props: RuleGraphProps) {
  const { view, actions, selectedIds, onSelect, viewKey, onMove, onConnect, onRewire, onRemoveLines, canInsert, onInsert, onConnectToNew, onDropBlock, onKey } = props;
  const { doc, catalog, layout, blocks, flow } = view;
  const t = useCopy();
  const { readOnly } = actions;
  const surface = useRef<HTMLDivElement>(null);
  const flowRef = useRef<ReactFlowInstance<GraphNode, RuleEdge> | null>(null);
  const [selectedLines, setSelectedLines] = useState<ReadonlySet<string>>(new Set());
  /** Where blocks are while they are being dragged. The document changes once, when they land. */
  const [moving, setMoving] = useState<ReadonlyMap<string, Point> | null>(null);
  const [dropTarget, setDropTarget] = useState<string | null>(null);

  const placed = useMemo(() => new Map(doc.nodes.map(({ id, position }) => [id, doc.arranged ? position : layout.positions.get(id) ?? position])), [doc, layout]);
  const selected = useMemo(() => new Set(selectedIds), [selectedIds]);

  const nodes = useMemo((): GraphNode[] => {
    const place = (id: string): Point => moving?.get(id) ?? placed.get(id) ?? { x: 0, y: 0 };
    const drawn: GraphNode[] = doc.nodes.flatMap((node): GraphNode[] => {
      const data = blocks.get(node.id);
      if (!data) return [];
      const height = blockHeight(node.data.nodeType, node.data.config) + (data.issue ? ISSUE_HEIGHT : 0);
      const ports = catalog.get(data.nodeType)?.inputs ?? [];
      return [{
        id: node.id, type: "block", ...dots(height, ports.length ? ports.map(({ port }) => ({ id: port, share: portShare(catalog, data.nodeType, port) })) : [{ id: "in", share: 0.5 }]), position: place(node.id), data, selected: selected.has(node.id), width: BLOCK_WIDTH,
        height, draggable: !readOnly, ariaLabel: `${data.title}: ${partsText(data.parts)}`,
        deletable: !readOnly,
      }];
    });
    for (const mirror of layout.mirrors) {
      const parent = place(mirror.nodeId);
      const base = layout.positions.get(mirror.nodeId) ?? parent;
      drawn.push({
        id: mirror.id, type: "mirror", ...dots(NOTE_HEIGHT, [{ id: "from", share: 0 }], Position.Left), position: { x: parent.x + mirror.x - base.x, y: parent.y + mirror.y - base.y }, width: BLOCK_WIDTH, height: NOTE_HEIGHT,
        data: { nodeId: mirror.nodeId, parts: [] }, draggable: false, selectable: false, connectable: false, deletable: false, focusable: false,
      });
    }
    for (const [side, position] of [["entry", layout.noEntry], ["exit", layout.noExit]] as const) {
      if (!position || doc.arranged) continue;
      drawn.push({
        id: `::no-${side}`, type: "prompt", position, width: BLOCK_WIDTH, height: PROMPT_HEIGHT, data: { side, ready: side === "entry" || (flow.chains.length === 1 && flow.chains[0]?.entry !== null) },
        draggable: false, selectable: false, connectable: false, deletable: false, focusable: false,
      });
    }
    return drawn;
  }, [blocks, catalog, doc, flow, layout, moving, placed, readOnly, selected]);

  const insertable = onInsert ?? null;
  const title = useCallback((id: string) => blocks.get(id)?.title ?? "", [blocks]);
  const edges = useMemo((): RuleEdge[] => {
    const routed = !doc.arranged && moving === null;
    const lines = canvasEdges(doc, catalog);
    const mirrored = new Set(layout.mirrors.map(({ nodeId }) => nodeId));
    const drawn = lines.map((edge): RuleEdge => {
      const signal = catalog.get(doc.nodes.find(({ id }) => id === edge.source)?.data.nodeType ?? "")?.category === "signal";
      return {
        id: edge.id, type: "rule", ariaLabel: `${title(edge.source)} → ${title(edge.target)}`, source: edge.source, target: edge.target, sourceHandle: "out", targetHandle: edge.targetHandle,
        selected: selectedLines.has(edge.id), deletable: !readOnly, reconnectable: readOnly ? false : "target",
        data: {
          points: routed ? layout.routes.get(edge.id) ?? null : null, canvas: edge, label: null,
          kind: edge.data.port === null ? "loose" : signal || catalog.get(doc.nodes.find(({ id }) => id === edge.target)?.data.nodeType ?? "")?.category === "execution" ? "signal" : "data",
          onAdd: insertable && canInsert?.(edge) ? insertable : null,
        },
      };
    });
    for (const id of mirrored) {
      drawn.push({ id: `${id}::else`, type: "rule", ariaLabel: `${title(id)} →`, source: id, sourceHandle: "out", target: mirrorId(id), targetHandle: "from", selectable: false, focusable: false, reconnectable: false, deletable: false,
        data: { points: elsePath(placed.get(id), blocks.get(id), layout, id, moving), canvas: null, label: null, kind: "exit", onAdd: null } });
    }
    for (const edge of lines) {
      if (!mirrored.has(edge.source)) continue;
      drawn.push({ id: mirrorId(edge.id), type: "rule", ariaLabel: `${title(edge.source)} → ${title(edge.target)}`, source: mirrorId(edge.source), sourceHandle: "out", target: edge.target, targetHandle: edge.targetHandle, selectable: false, focusable: false, reconnectable: false, deletable: false,
        data: { points: routed ? layout.routes.get(mirrorId(edge.id)) ?? null : null, canvas: null, label: null, kind: "exit", onAdd: null } });
    }
    return drawn;
  }, [blocks, canInsert, catalog, doc, insertable, layout, moving, placed, readOnly, selectedLines, title]);

  // ---- View: 100% zoom from the top, kept centered while the window changes size ----
  const width = useRef(0);
  const home = useCallback(() => {
    const box = surface.current?.getBoundingClientRect();
    if (!box) return;
    const xs = [...placed.values()].map(({ x }) => x);
    const [left, right] = doc.arranged && xs.length ? [Math.min(...xs), Math.max(...xs) + BLOCK_WIDTH] : [0, GRAPH_WIDTH];
    // A picture to look at may shrink to its place. What is edited stays readable at full size.
    const zoom = readOnly ? Math.max(0.6, Math.min(1, box.width / (right - left))) : 1;
    const wide = (right - left) * zoom;
    // A graph wider than the screen starts at its left edge, where buying is.
    void flowRef.current?.setViewport({ x: wide <= box.width ? (box.width - wide) / 2 - left * zoom : 8 - left * zoom, y: 0, zoom });
  }, [doc.arranged, placed, readOnly]);
  const goHome = useRef(home);
  goHome.current = home;
  useLayoutEffect(() => goHome.current(), [viewKey]);
  useEffect(() => {
    const element = surface.current;
    if (!element || typeof ResizeObserver === "undefined") return;
    width.current = element.clientWidth;
    const observer = new ResizeObserver(() => {
      const change = element.clientWidth - width.current;
      if (!change || !element.clientWidth) return;
      const hidden = width.current === 0;
      width.current = element.clientWidth;
      const now = flowRef.current?.getViewport();
      if (hidden || !now) goHome.current();
      else void flowRef.current?.setViewport({ ...now, x: now.x + change / 2 });
    });
    observer.observe(element);
    return () => observer.disconnect();
  }, []);

  // Selecting in the outline brings the block into view. A visible block never moves the picture.
  const target = selectedIds.at(-1);
  const where = useRef(placed);
  where.current = placed;
  useEffect(() => {
    const place = target === undefined ? undefined : where.current.get(target);
    const box = surface.current?.getBoundingClientRect();
    const now = flowRef.current?.getViewport();
    if (!place || !box || !now || !box.height) return;
    const top = place.y * now.zoom + now.y;
    const left = place.x * now.zoom + now.x;
    const inside = top >= 28 && top + 80 * now.zoom <= box.height && left >= -20 && left + BLOCK_WIDTH * now.zoom <= box.width + 20;
    if (!inside) void flowRef.current?.setViewport({ zoom: now.zoom, x: left < -20 || left + BLOCK_WIDTH * now.zoom > box.width + 20 ? box.width / 2 - (place.x + BLOCK_WIDTH / 2) * now.zoom : now.x, y: box.height / 3 - place.y * now.zoom }, { duration: 160 });
  }, [target]);

  // Undo or a deletion can leave the view over empty space. An edit of a value never moves it.
  const members = doc.nodes.map(({ id }) => id).join();
  useEffect(() => {
    const box = surface.current?.getBoundingClientRect();
    const now = flowRef.current?.getViewport();
    if (!box?.height || !now) return;
    const seen = [...where.current.values()].filter(({ x, y }) => {
      const left = x * now.zoom + now.x;
      const top = y * now.zoom + now.y;
      return left + BLOCK_WIDTH * now.zoom > 40 && left < box.width - 40 && top > -20 && top < box.height - 40;
    });
    if (seen.length < Math.min(2, where.current.size)) goHome.current();
  }, [members]);

  function onNodesChange(changes: NodeChangeset<GraphNode>) {
    const selections = changes.getByType("select");
    if (selections.length) {
      const next = new Set(selected);
      for (const { id, selected: on } of selections) {
        if (on) next.add(id);
        else next.delete(id);
      }
      onSelect([...next]);
    }
  }

  function onEdgesChange(changes: EdgeChangeset<RuleEdge>) {
    const selections = changes.getByType("select");
    if (!selections.length) return;
    setSelectedLines((before) => {
      const next = new Set(before);
      for (const { id, selected: on } of selections) {
        if (on) next.add(id);
        else next.delete(id);
      }
      return next;
    });
  }

  const linkOf = ({ source, target: to, targetHandle }: Connection | RuleEdge): Link => ({ source, target: to, port: targetHandle ?? "" });

  function onConnectEnd(event: MouseEvent | TouchEvent, state: FinalConnectionState) {
    const { fromHandle, toNode, toHandle, isValid } = state;
    if (!fromHandle || fromHandle.type !== "source" || (toHandle && isValid)) return;
    const point = "changedTouches" in event ? event.changedTouches[0] : event;
    if (toNode && toNode.type === "block") {
      if (toNode.id !== fromHandle.nodeId) props.onConnect?.({ source: fromHandle.nodeId, target: toNode.id, port: "" });
    } else if (point) {
      const over = document.elementFromPoint(point.clientX, point.clientY)?.closest(".react-flow__node")?.getAttribute("data-id");
      if (over && over !== fromHandle.nodeId) onConnect?.({ source: fromHandle.nodeId, target: over, port: "" });
      else if (!over) onConnectToNew?.(fromHandle.nodeId, { x: point.clientX, y: point.clientY });
    }
  }

  function targetOf(event: DragEvent): { key: string; hit: Parameters<NonNullable<typeof onDropBlock>>[1] } {
    const element = document.elementFromPoint(event.clientX, event.clientY);
    const block = element?.closest(".react-flow__node")?.getAttribute("data-id");
    if (block && doc.nodes.some(({ id }) => id === block)) return { key: block, hit: { kind: "block", id: block } };
    // The add button lies over the middle of its line.
    const line = element?.closest(".react-flow__edge")?.getAttribute("data-id") ?? element?.closest("[data-line]")?.getAttribute("data-line");
    const edge = edges.find(({ id }) => id === line)?.data?.canvas;
    if (edge) return { key: edge.id, hit: { kind: "edge", edge } };
    const position = flowRef.current?.screenToFlowPosition({ x: event.clientX - BLOCK_WIDTH / 2, y: event.clientY - 30 }) ?? { x: 0, y: 0 };
    return { key: "", hit: { kind: "empty", position } };
  }

  return (
    <GraphContext.Provider value={actions}>
      <div ref={surface} data-testid="rule-graph" className="sl-rule-graph relative h-full min-h-0 w-full bg-canvas" onKeyDown={onKey}
        onKeyDownCapture={(event) => {
          // React Flow drops the focus on Escape. The keyboard should stay on the block.
          if (event.key !== "Escape" || !(event.target instanceof HTMLElement) || !event.target.matches(".react-flow__node")) return;
          event.stopPropagation();
          onSelect([]);
        }}
        onDragOver={(event) => {
          if (!onDropBlock || !event.dataTransfer.types.includes(BLOCK_MIME)) return;
          event.preventDefault();
          event.dataTransfer.dropEffect = "copy";
          setDropTarget(targetOf(event).key);
        }}
        onDragLeave={() => setDropTarget(null)}
        onDrop={(event) => {
          const type = event.dataTransfer.getData(BLOCK_MIME);
          setDropTarget(null);
          if (!type || !onDropBlock) return;
          event.preventDefault();
          onDropBlock(type, targetOf(event).hit);
        }}>
        {dropTarget && <style>{`.react-flow__node[data-id="${CSS.escape(dropTarget)}"] > div { outline: 2px solid var(--sl-ring); } .react-flow__edge[data-id="${CSS.escape(dropTarget)}"] path:first-child { stroke: var(--sl-ring) !important; stroke-width: 3px !important; }`}</style>}
        <ReactFlow<GraphNode, RuleEdge> nodes={nodes} edges={edges} nodeTypes={NODE_TYPES} edgeTypes={EDGE_TYPES}
          onInit={(instance) => { flowRef.current = instance; goHome.current(); }}
          onNodesChange={onNodesChange} onEdgesChange={onEdgesChange}
          onNodeClick={(_, node) => { if (node.type === "mirror") onSelect([node.data.nodeId]); }}
          onNodeDoubleClick={(_, node) => { if (node.type === "block") actions.onSettings(node.id); }}
          onNodeDrag={(_, _node, dragged) => setMoving(new Map([...placed, ...dragged.map(({ id, position }): [string, Point] => [id, position])]))}
          onNodeDragStop={(_, _node, dragged) => {
            setMoving(null);
            const moved = dragged.filter(({ id, position }) => { const was = placed.get(id); return !was || Math.abs(was.x - position.x) > 1 || Math.abs(was.y - position.y) > 1; });
            if (moved.length) onMove?.(new Map([...placed, ...moved.map(({ id, position }): [string, Point] => [id, position])]));
          }}
          onPaneClick={() => { onSelect([]); setSelectedLines(new Set()); }}
          isValidConnection={(connection) => !actions.refusal(connection.source, connection.target) || connection.source === connection.target}
          onConnect={(connection) => onConnect?.(linkOf(connection))} onConnectEnd={onConnectEnd}
          onReconnect={(edge, connection) => { if (edge.data?.canvas) onRewire?.(edge.data.canvas, linkOf(connection)); }}
          onBeforeDelete={async ({ nodes: gone, edges: lines }) => {
            const ids = gone.filter(({ type }) => type === "block").map(({ id }) => id);
            const cut = lines.flatMap(({ id, source, target: to, data }) => selectedLines.has(id) && data?.canvas && !ids.includes(source) && !ids.includes(to) ? [data.canvas] : []);
            if (ids.length || cut.length) onRemoveLines?.(cut, ids);
            // The editor deletes, so references and lines change in one undo step.
            return false;
          }}
          deleteKeyCode={readOnly ? null : ["Backspace", "Delete"]} multiSelectionKeyCode={["Shift", "Meta", "Control"]} selectionKeyCode="Shift"
          nodesDraggable={!readOnly} nodesConnectable={!readOnly} nodesFocusable edgesFocusable={!readOnly} elementsSelectable
          connectionRadius={34} reconnectRadius={14} nodeDragThreshold={4} connectOnClick={false} zoomOnDoubleClick={false}
          panOnScroll preventScrolling minZoom={0.3} maxZoom={1.75} elevateNodesOnSelect autoPanOnNodeFocus={false}
          ariaLabelConfig={{ "node.a11yDescription.keyboardDisabled": t("블록", "Block"), "node.a11yDescription.default": t("Enter로 설정을 열고, 방향키로 이웃 블록에 가고, Delete로 지웁니다.", "Press Enter for settings, arrows to move between blocks, Delete to remove."), "edge.a11yDescription.default": t("Enter로 선을 고르고, Delete로 지웁니다.", "Press Enter to select the line, Delete to remove it.") }}>
          <Background gap={20} size={1} />
          <ZoomBar onHome={() => home()} />
        </ReactFlow>
      </div>
    </GraphContext.Provider>
  );
}

/** The short line from a condition to its selling side. */
function elsePath(place: Point | undefined, block: { nodeType: string } | undefined, layout: RuleView["layout"], id: string, moving: ReadonlyMap<string, Point> | null): Point[] | null {
  const mirror = layout.mirrors.find(({ nodeId }) => nodeId === id);
  const base = layout.positions.get(id);
  if (!place || !block || !mirror || !base) return null;
  const now = moving?.get(id) ?? place;
  const shift = { x: now.x - base.x, y: now.y - base.y };
  const from = { x: now.x + BLOCK_WIDTH, y: now.y + NOTE_HEIGHT / 2 };
  const to = { x: mirror.x + shift.x, y: mirror.y + shift.y + NOTE_HEIGHT / 2 };
  if (Math.abs(from.y - to.y) < 1) return [from, to];
  const middle = (from.x + to.x) / 2;
  return [from, { x: middle, y: from.y }, { x: middle, y: to.y }, to];
}

function ZoomBar({ onHome }: { onHome: () => void }) {
  const t = useCopy();
  const { zoomIn, zoomOut, fitView } = useReactFlow();
  const zoom = useViewport().zoom;
  const button = "grid h-7 min-w-7 place-items-center px-1.5 text-xs text-foreground hover:bg-surface-elevated focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring";
  return (
    <Panel position="bottom-left" className="!m-2 flex overflow-hidden rounded-md border border-border-strong bg-surface">
      <button type="button" className={button} aria-label={t("축소", "Zoom out")} onClick={() => void zoomOut()}><Minus size={13} aria-hidden /></button>
      <button type="button" className={button} title={t("원래 크기로 처음부터 보기", "Actual size from the top")} onClick={onHome}>{Math.round(zoom * 100)}%</button>
      <button type="button" className={button} aria-label={t("확대", "Zoom in")} onClick={() => void zoomIn()}><Plus size={13} aria-hidden /></button>
      <button type="button" className={button} aria-label={t("전체 보기", "Show everything")} title={t("전체 보기", "Show everything")} onClick={() => void fitView({ padding: "4%", maxZoom: 1 })}><Maximize size={13} aria-hidden /></button>
    </Panel>
  );
}
