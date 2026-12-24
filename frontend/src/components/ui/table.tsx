"use client";

import { Table as AstryxTable } from "@astryxdesign/core/Table";
import { useLayoutEffect, useRef, type ReactNode } from "react";

export {
  TableBody,
  TableCell,
  TableHeaderCell as TableHead,
  TableHeader,
  TableRow,
} from "@astryxdesign/core/Table";

export function Table({ children, className }: { children: ReactNode; className?: string }) {
  const root = useRef<HTMLDivElement>(null);
  // Narrow screens hide the header row and print each cell's column name from data-label.
  useLayoutEffect(() => {
    const labels = [...(root.current?.querySelectorAll("thead th") ?? [])].map((th) => th.textContent ?? "");
    root.current?.querySelectorAll("tbody tr").forEach((row) =>
      row.querySelectorAll("td").forEach((cell, column) => {
        cell.dataset.label = labels[column] ?? "";
      }),
    );
  });
  return (
    <div ref={root} className="sl-table sl-tabular min-w-0 rounded-lg bg-surface">
      <AstryxTable hasHover density="balanced" className={className}>{children}</AstryxTable>
    </div>
  );
}
