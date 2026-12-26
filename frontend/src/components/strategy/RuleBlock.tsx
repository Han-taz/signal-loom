"use client";

import { Handle, Position, useConnection, type Node, type NodeProps } from "@xyflow/react";
import { ArrowRight, CircleAlert, Copy, Link2, Plus, Settings2, Trash2, TriangleAlert } from "lucide-react";
import { createContext, memo, useContext, useState, type ReactNode } from "react";

import { Sentence, type ChangeValue } from "@/components/strategy/Sentence";
import { partsText } from "@/lib/rule-text";
import type { BlockChange, BlockView } from "@/components/strategy/use-rule-view";
import { useCopy } from "@/design-system/i18n";
import { portShare } from "@/lib/rule-layout";
import { blocksAfter, type BlockCatalog, type LocalizedText } from "@/lib/workflow-blocks";
import { cn } from "@/lib/utils";

export interface GraphActions {
  readonly catalog: BlockCatalog;
  readonly readOnly: boolean;
  onChange: ChangeValue;
  onSelect(id: string): void;
  onSettings(id: string): void;
  onAddAfter(id: string, at: { x: number; y: number }): void;
  onConnectFrom(id: string, at: { x: number; y: number }): void;
  onDuplicate(id: string): void;
  onRemove(id: string): void;
  /** Stops a condition from selling when it is not true. */
  onKeepWhenFalse(id: string): void;
  /** Offers whole conditions for what buys. */
  onAddEntry(at: { x: number; y: number }): void;
  onSell(how: "entry_fails" | "stop_loss"): void;
  canFollow(type: string): boolean;
  /** Why `source` cannot connect to `target`, or null when it can. */
  refusal(source: string, target: string): LocalizedText | null;
}

export const GraphContext = createContext<GraphActions | null>(null);

function useGraph(): GraphActions {
  const value = useContext(GraphContext);
  if (!value) throw new Error("Blocks are drawn inside RuleGraph");
  return value;
}

export type BlockNode = Node<BlockView, "block">;
export type MirrorNode = Node<{ nodeId: string; parts: BlockView["parts"] }, "mirror">;
export type PromptNode = Node<{ side: "entry" | "exit"; ready: boolean }, "prompt">;
export type GraphNode = BlockNode | MirrorNode | PromptNode;

const CHANGE_STYLE: Record<BlockChange, string> = {
  added: "border-signal ring-2 ring-signal", changed: "border-signal border-dashed ring-1 ring-signal", removed: "border-dashed border-border-strong opacity-50",
};

const HANDLE = "!h-3 !w-3 !min-w-0 !rounded-full !border-2 !border-surface !bg-muted-foreground hover:!bg-accent";

function at(target: HTMLElement) {
  const box = target.getBoundingClientRect();
  return { x: box.left, y: box.bottom };
}

function Tool({ label, onClick, children }: { label: string; onClick: (at: { x: number; y: number }) => void; children: ReactNode }) {
  return (
    <button type="button" aria-label={label} title={label} onClick={(event) => { event.stopPropagation(); onClick(at(event.currentTarget)); }}
      className="grid size-6 place-items-center rounded-sm text-muted-foreground hover:bg-surface-elevated hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring">
      {children}
    </button>
  );
}

export const RuleBlock = memo(function RuleBlock({ id, data, selected }: NodeProps<BlockNode>) {
  const t = useCopy();
  const graph = useGraph();
  const dragged = useConnection((connection) => connection.inProgress && connection.fromHandle.type === "source" ? connection.fromNode.id : null);
  const [over, setOver] = useState(false);
  const refused = dragged !== null && dragged !== id ? graph.refusal(dragged, id) : null;
  const fits = dragged !== null && dragged !== id && !refused;
  const inputs = graph.catalog.get(data.nodeType)?.inputs ?? [];
  /** Whether anything can read this block. An order ends the strategy. */
  const leads = blocksAfter([...graph.catalog.values()], data.nodeType).length > 0;
  const portNames: Record<string, string> = { left_node_id: t("왼쪽 값", "Left value"), right_node_id: t("비교 값", "Compared value") };
  const { issue, match, role, change } = data;
  const changeName = change && { added: t("추가", "Added"), changed: t("변경", "Changed"), removed: t("삭제", "Removed") }[change];

  return (
    <div data-testid={`block-${id}`} data-change={change ?? undefined} data-refused={refused ? true : undefined} onPointerEnter={() => setOver(true)} onPointerLeave={() => setOver(false)}
      className={cn("group relative flex h-full w-full flex-col rounded-md border bg-surface px-2.5 pt-1.5 pb-1.5 text-[13px] text-foreground",
        change ? CHANGE_STYLE[change] : issue?.severity === "error" ? "border-warning" : issue ? "border-warning-border" : "border-border-strong",
        selected && !change && "border-ring ring-2 ring-ring", fits && "border-signal bg-signal-surface", refused && "border-dashed [&>*:not([role=status])]:opacity-40")}>
      {inputs.map(({ port }) => (
        <Handle key={port} id={port} type="target" position={Position.Top} isConnectable={!graph.readOnly} className={HANDLE}
          aria-label={portNames[port]} title={inputs.length > 1 ? portNames[port] : undefined} style={{ left: `${portShare(graph.catalog, data.nodeType, port) * 100}%` }} />
      ))}
      {!inputs.length && <Handle id="in" type="target" position={Position.Top} isConnectable={false} className="!opacity-0" />}

      <div className="flex h-[18px] shrink-0 items-center gap-1.5 text-xs text-muted-foreground">
        <span className="truncate">{data.title}</span>
        {role && <span className="shrink-0 rounded-sm bg-surface-muted px-1 font-medium text-foreground">{role === "buy" ? t("살 때", "Entry") : t("팔 때", "Exit")}</span>}
        {changeName && <span className="ml-auto shrink-0 font-medium text-signal">{changeName}</span>}
      </div>
      <div className={cn("min-h-0 flex-1 overflow-hidden has-[input]:overflow-visible", data.nodeType === "formula_condition" && "line-clamp-2 font-mono text-xs")} title={data.nodeType === "formula_condition" ? partsText(data.parts) : undefined}>
        <Sentence parts={data.parts} onChange={graph.readOnly ? undefined : graph.onChange} className="!leading-[1.55]" />
        {data.hint && <p className="truncate text-xs text-muted-foreground" title={data.hint}>{data.hint}</p>}
      </div>
      {data.effect && (
        <div className="flex h-[18px] shrink-0 items-center justify-between gap-2 text-xs text-muted-foreground">
          <span className="truncate">{data.effect}</span>
          {data.counts && (
            <span className={cn("sl-tabular shrink-0", match?.old && "opacity-50")} title={match ? t(`${match.ready}거래일 중 ${match.matched}일에 맞았습니다`, `True on ${match.matched} of ${match.ready} trading days`) : t("맞은 날을 아직 세지 못했습니다", "Matched days are not counted yet")}>
              {match ? `${match.matched}/${match.ready}${t("일", "d")}` : "—"}
            </span>
          )}
        </div>
      )}
      {issue && (
        <p data-testid={`block-issue-${id}`} data-severity={issue.severity} title={issue.text}
          className="-mx-2.5 -mb-1.5 flex h-9 shrink-0 items-start gap-1 rounded-b-md border-t border-warning-border bg-warning-surface px-2 py-0.5 text-xs leading-4 text-warning-text">
          {issue.severity === "error" ? <CircleAlert size={12} className="mt-0.5 shrink-0" aria-hidden /> : <TriangleAlert size={12} className="mt-0.5 shrink-0" aria-hidden />}
          <span className="line-clamp-2">{issue.text}{issue.more > 0 && ` (+${issue.more})`}</span>
        </p>
      )}

      {refused && over && <BlockedReason reason={refused} />}
      <Handle id="out" type="source" position={Position.Bottom} isConnectable={!graph.readOnly && leads} className={leads ? HANDLE : "!opacity-0"} />

      {!graph.readOnly && selected && dragged === null && (
        <div role="toolbar" aria-label={t("블록 도구", "Block tools")} className="nodrag nopan absolute -top-[29px] right-0 z-10 flex rounded-md border border-border-strong bg-surface shadow-sm">
          <Tool label={t("모든 설정 (Enter)", "All settings (Enter)")} onClick={() => graph.onSettings(id)}><Settings2 size={14} /></Tool>
          {leads && <Tool label={t("다른 블록에 연결 (C)", "Connect to a block (C)")} onClick={(point) => graph.onConnectFrom(id, point)}><Link2 size={14} /></Tool>}
          <Tool label={t("복제 (⌘D)", "Duplicate (⌘D)")} onClick={() => graph.onDuplicate(id)}><Copy size={14} /></Tool>
          <Tool label={t("삭제 (Delete)", "Delete (Delete)")} onClick={() => graph.onRemove(id)}><Trash2 size={14} /></Tool>
        </div>
      )}
      {!graph.readOnly && graph.canFollow(data.nodeType) && dragged === null && (
        <button type="button" data-testid={`add-after-${id}`} aria-label={t(`다음 블록 추가: ${data.title}`, `Add a block after ${data.title}`)} title={t("다음 블록 추가 (A)", "Add the next block (A)")}
          onClick={(event) => { event.stopPropagation(); graph.onAddAfter(id, at(event.currentTarget)); }}
          className={cn("nodrag nopan absolute -bottom-3 left-[calc(50%+14px)] z-10 grid size-6 place-items-center rounded-full border border-border-strong bg-surface text-foreground opacity-0 transition-opacity hover:border-accent hover:bg-surface-elevated focus-visible:opacity-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring group-hover:opacity-100 pointer-coarse:opacity-100",
            selected && "opacity-100")}>
          <Plus size={13} aria-hidden />
        </button>
      )}
    </div>
  );
});

/** Says why a line cannot end here. */
function BlockedReason({ reason }: { reason: LocalizedText }) {
  const t = useCopy();
  return (
    <p role="status" data-testid="connection-refused" className="absolute top-full left-0 z-20 mt-1 w-full rounded-md border border-warning-border bg-warning-surface p-2 text-xs text-warning-text opacity-100 shadow-lg">
      {t(reason.ko, reason.en)}
    </p>
  );
}

/** The selling side of a condition that also buys, drawn in the exit column. */
export const RuleMirror = memo(function RuleMirror({ data }: NodeProps<MirrorNode>) {
  const t = useCopy();
  const graph = useGraph();
  return (
    <div data-testid={`exit-of-${data.nodeId}`} className="group relative flex h-full w-full flex-col justify-center rounded-md border border-dashed border-border-strong bg-surface px-2.5 py-1 text-[13px]">
      <Handle id="from" type="target" position={Position.Left} isConnectable={false} className="!opacity-0" />
      <div className="flex h-[18px] items-center gap-1.5 text-xs text-muted-foreground">
        <ArrowRight size={12} aria-hidden />{t("왼쪽 조건이 아니면", "When it is not true")}
        <span className="shrink-0 rounded-sm bg-surface-muted px-1 font-medium text-foreground">{t("팔 때", "Exit")}</span>
        {!graph.readOnly && (
          <button type="button" aria-label={t("이때 팔지 않기", "Do not sell then")} title={t("이때 팔지 않기", "Do not sell then")}
            onClick={(event) => { event.stopPropagation(); graph.onKeepWhenFalse(data.nodeId); }}
            className="nodrag nopan ml-auto grid size-5 place-items-center rounded-sm opacity-0 hover:bg-surface-elevated focus-visible:opacity-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring group-hover:opacity-100 pointer-coarse:opacity-100">
            <Trash2 size={13} aria-hidden />
          </button>
        )}
      </div>
      <p className="font-medium">{t("모두 팝니다", "Sell everything")}</p>
      <Handle id="out" type="source" position={Position.Bottom} isConnectable={false} className="!opacity-0" />
    </div>
  );
});

/** Stands where a side of the strategy is empty, and offers what usually fills it. */
export const PromptNote = memo(function PromptNote({ data }: NodeProps<PromptNode>) {
  const t = useCopy();
  const graph = useGraph();
  const button = "nodrag nopan h-6.5 rounded-sm border bg-surface px-2 text-xs font-medium text-foreground hover:bg-surface-elevated focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring";
  if (data.side === "entry") {
    return (
      <div data-testid="no-entry" className="flex h-full w-full flex-col justify-center gap-1.5 rounded-md border border-dashed border-border-strong px-2.5 text-[13px] text-muted-foreground">
        <p>{t("아직 사는 조건이 없습니다", "Nothing buys yet")}</p>
        {!graph.readOnly && <div><button type="button" className={cn(button, "border-border-strong")} onClick={({ currentTarget }) => graph.onAddEntry(at(currentTarget))}>{t("사는 조건 넣기", "Add a buying rule")}</button></div>}
      </div>
    );
  }
  return (
    <div data-testid="no-exit" className="flex h-full w-full flex-col justify-center gap-1 rounded-md border border-dashed border-warning bg-warning-surface px-2.5 text-[13px] text-warning-text">
      <p className="flex items-center gap-1.5 font-semibold"><TriangleAlert size={14} aria-hidden />{t("팔지 않습니다", "Never sells")}</p>
      {!graph.readOnly && data.ready && (
        <div className="flex gap-1.5">
          <button type="button" className={cn(button, "border-warning-border")} onClick={() => graph.onSell("entry_fails")}>{t("조건이 깨지면 팔기", "Sell when it ends")}</button>
          <button type="button" className={cn(button, "border-warning-border")} onClick={() => graph.onSell("stop_loss")}>{t("손절 추가", "Add stop-loss")}</button>
        </div>
      )}
    </div>
  );
});
