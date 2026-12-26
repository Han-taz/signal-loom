"use client";

import { GripVertical, Search } from "lucide-react";
import { useId, useRef, useState, type KeyboardEvent } from "react";

import { Popover } from "@/components/strategy/Popover";
import { BLOCK_MIME } from "@/components/strategy/RuleGraph";
import { useCopy, useI18n } from "@/design-system/i18n";
import type { ConditionStart } from "@/lib/rule-actions";
import { localized, searchBlocks, type Block } from "@/lib/workflow-blocks";
import type { NodeCategory } from "@/lib/workflow-schemas";
import { cn } from "@/lib/utils";

interface BlockPaletteProps {
  label: string;
  /** Whole conditions. They come before the blocks where a condition is what usually follows. */
  starts?: readonly ConditionStart[];
  blocksFirst?: boolean;
  blocks: readonly Block[];
  anchor: { x: number; y: number };
  /** What the pick will connect to. */
  hint: string;
  onPickStart?: (start: ConditionStart) => void;
  onPick: (type: string) => void;
  onClose: () => void;
  /** Rows can be dragged onto the graph only when the pick is not already tied to a place. */
  draggable?: boolean;
}

const ORDER: readonly NodeCategory[] = ["data", "indicator", "signal", "sizing", "execution", "rebalance"];
const NO_STARTS: readonly ConditionStart[] = [];

/** Find a block or a whole condition by an everyday word, then Enter, click or drag it. */
export function BlockPalette({ label, starts = NO_STARTS, blocksFirst = false, blocks, anchor, hint, onPickStart, onPick, onClose, draggable = false }: BlockPaletteProps) {
  const t = useCopy();
  const { locale, messages } = useI18n();
  const ko = locale === "ko";
  const listId = useId();
  const list = useRef<HTMLUListElement>(null);
  const [query, setQuery] = useState("");
  const [active, setActive] = useState(0);
  const [dragging, setDragging] = useState(false);
  const words = query.toLowerCase().split(/\s+/).filter(Boolean);
  const conditions = starts.filter((start) => words.every((word) => `${start.label.ko} ${start.label.en} ${start.words}`.toLowerCase().includes(word)));
  const found = [...searchBlocks(blocks, query)].sort((a, b) => ORDER.indexOf(a.category) - ORDER.indexOf(b.category));
  const count = conditions.length + found.length;
  const firstStart = blocksFirst ? found.length : 0;
  const firstBlock = blocksFirst ? 0 : conditions.length;

  function pick(index: number) {
    const start = conditions[index - firstStart];
    const block = found[index - firstBlock];
    if (start) onPickStart?.(start);
    else if (block) onPick(block.type);
  }

  function onKeyDown(event: KeyboardEvent) {
    if (event.nativeEvent.isComposing) return;
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      const next = Math.max(0, Math.min(count - 1, active + (event.key === "ArrowDown" ? 1 : -1)));
      setActive(next);
      list.current?.querySelector(`[id="${listId}-${next}"]`)?.scrollIntoView?.({ block: "nearest" });
    } else if (event.key === "Enter") {
      event.preventDefault();
      pick(active);
    }
  }

  const row = "flex cursor-pointer items-start gap-1.5 rounded-sm px-1.5 py-1.5 aria-selected:bg-surface-muted";
  const group = (text: string) => <li role="presentation" className="px-1.5 pt-2 pb-0.5 text-xs font-medium text-muted-foreground">{text}</li>;

  const conditionRows = <>
        {conditions.length > 0 && found.length > 0 && group(t("바로 쓰는 조건 (지표까지 함께)", "Ready conditions, with their indicator"))}
        {conditions.map((start, position) => {
          const index = firstStart + position;
          return <li key={start.key} id={`${listId}-${index}`} role="option" aria-selected={index === active} data-testid={`start-${start.key}`}
            onMouseEnter={() => setActive(index)} onClick={() => pick(index)} className={cn(row, "font-medium")}>{localized(start.label, ko)}</li>;
        })}
  </>;
  const blockRows = <>
        {conditions.length > 0 && found.length > 0 && group(t("블록 하나씩", "Single blocks"))}
        {found.map((block, position) => {
          const index = firstBlock + position;
          return (
            <li key={block.type} id={`${listId}-${index}`} role="option" aria-selected={index === active} data-testid={`add-block-${block.type}`}
              draggable={draggable} onDragStart={(event) => {
                event.dataTransfer.setData(BLOCK_MIME, block.type);
                event.dataTransfer.effectAllowed = "copy";
                // Hiding at once would cancel the drag in Chrome.
                window.setTimeout(() => setDragging(true));
              }} onDragEnd={onClose} onMouseEnter={() => setActive(index)} onClick={() => pick(index)} className={row}>
              {draggable && <GripVertical size={14} className="mt-0.5 shrink-0 text-muted-foreground" aria-hidden />}
              <span className="min-w-0">
                <span className="font-medium">{localized(block.label, ko)}</span>
                <span className="ml-1.5 text-xs text-muted-foreground">{messages.studio.categories[block.category]}</span>
                <span className="block text-xs text-muted-foreground">{localized(block.description, ko)}</span>
              </span>
            </li>
          );
        })}
  </>;

  return (
    <Popover anchor={anchor} label={label} onClose={onClose} className={cn("w-80", dragging && "pointer-events-none opacity-0")}>
      <div className="sticky top-0 z-10 border-b border-border bg-surface p-2">
        <p className="mb-1.5 text-xs text-muted-foreground">{hint}</p>
        <div className="relative">
          <Search size={14} aria-hidden className="pointer-events-none absolute top-1/2 left-2.5 -translate-y-1/2 text-muted-foreground" />
          <input autoFocus type="search" role="combobox" aria-expanded aria-controls={listId} aria-label={t("찾기", "Find")} placeholder={t("평균, RSI, 손절 …", "average, RSI, stop …")}
            aria-activedescendant={count ? `${listId}-${active}` : undefined}
            value={query} onChange={({ target }) => { setQuery(target.value); setActive(0); }} onKeyDown={onKeyDown}
            className="h-8 w-full rounded-md border border-border bg-canvas pr-2 pl-8 text-sm focus-visible:border-ring focus-visible:outline-none" />
        </div>
      </div>
      <ul ref={list} id={listId} role="listbox" aria-label={label} className="p-1">
        {count === 0 && <li className="px-2 py-3 text-xs text-muted-foreground">{t("맞는 것이 없습니다.", "Nothing matches.")}</li>}
        {blocksFirst ? <>{blockRows}{conditionRows}</> : <>{conditionRows}{blockRows}</>}
      </ul>
    </Popover>
  );
}
