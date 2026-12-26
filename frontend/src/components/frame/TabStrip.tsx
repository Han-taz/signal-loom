"use client";

import type { KeyboardEvent } from "react";

interface TabStripProps<Id extends string> {
  /** Tab ids become `{idPrefix}-tab-{id}` and panels `{idPrefix}-panel-{id}`. */
  idPrefix: string;
  label: string;
  tabs: readonly { id: Id; label: string; count?: number }[];
  /** null when every panel is closed. */
  active: Id | null;
  onSelect: (id: Id) => void;
}

/** 32 px tabs with arrow keys. */
export function TabStrip<Id extends string>({ idPrefix, label, tabs, active, onSelect }: TabStripProps<Id>) {
  function onKeyDown(event: KeyboardEvent<HTMLDivElement>) {
    const step = event.key === "ArrowRight" ? 1 : event.key === "ArrowLeft" ? -1 : 0;
    if (!step) return;
    const index = tabs.findIndex(({ id }) => id === active);
    const next = tabs[(index + step + tabs.length) % tabs.length];
    if (!next) return;
    event.preventDefault();
    onSelect(next.id);
    document.getElementById(`${idPrefix}-tab-${next.id}`)?.focus();
  }
  return (
    <div role="tablist" aria-label={label} onKeyDown={onKeyDown} className="flex h-full min-w-0 items-stretch overflow-x-auto [scrollbar-width:none]">
      {tabs.map(({ id, label: text, count }, index) => {
        const selected = id === active;
        return (
          <button key={id} type="button" role="tab" id={`${idPrefix}-tab-${id}`} aria-selected={selected}
            aria-controls={selected ? `${idPrefix}-panel-${id}` : undefined}
            tabIndex={selected || (active === null && index === 0) ? 0 : -1} onClick={() => onSelect(id)}
            className="relative inline-flex items-center shrink-0 gap-1 px-3 text-xs max-[759px]:px-2 font-medium whitespace-nowrap text-muted-foreground hover:text-foreground aria-selected:text-foreground aria-selected:after:absolute aria-selected:after:inset-x-2 aria-selected:after:bottom-0 aria-selected:after:h-0.5 aria-selected:after:bg-foreground">
            {text}
            {count !== undefined && <span className="sl-tabular font-normal text-muted-foreground">{count}</span>}
          </button>
        );
      })}
    </div>
  );
}
