import type { ReactNode } from "react";

import { SectionHeader } from "@/components/ui";

interface PanelProps { title: string; hint?: ReactNode; count?: number; actions?: ReactNode; children: ReactNode }

/** One bordered group of settings. Children draw their own padding, so tables reach the edge. */
export function Panel({ title, hint, count, actions, children }: PanelProps) {
  return (
    <section aria-label={title} className="@container min-w-0 rounded-lg border border-border bg-surface">
      <div className="border-b border-border px-3 py-1"><SectionHeader title={title} hint={hint} count={count} actions={actions} /></div>
      {children}
    </section>
  );
}
