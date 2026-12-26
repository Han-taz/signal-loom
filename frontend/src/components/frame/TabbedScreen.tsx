"use client";

import type { ReactNode } from "react";

import { TabStrip } from "@/components/frame/TabStrip";

interface TabbedScreenProps<Id extends string> {
  /** Screen name for assistive technology. The nav already shows it. */
  title: string;
  /** See `TabStrip`. */
  idPrefix: string;
  tabsLabel: string;
  tabs: readonly { id: Id; label: string }[];
  active: Id;
  onSelect: (id: Id) => void;
  children: ReactNode;
}

/** A screen of tabs. Only the panel scrolls, so its content never passes under the tab bar. */
export function TabbedScreen<Id extends string>({ title, idPrefix, tabsLabel, tabs, active, onSelect, children }: TabbedScreenProps<Id>) {
  return (
    <div className="flex h-full flex-col">
      <h1 className="sr-only">{title}</h1>
      <div className="flex h-10 flex-none items-stretch border-b border-border bg-surface px-1">
        <TabStrip idPrefix={idPrefix} label={tabsLabel} tabs={tabs} active={active} onSelect={onSelect} />
      </div>
      <div key={active} role="tabpanel" id={`${idPrefix}-panel-${active}`} aria-labelledby={`${idPrefix}-tab-${active}`} className="min-h-0 flex-1 overflow-y-auto">
        {children}
      </div>
    </div>
  );
}
