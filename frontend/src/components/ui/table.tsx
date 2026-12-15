"use client";

import { Table as AstryxTable } from "@astryxdesign/core/Table";
import type { ReactNode } from "react";

export {
  TableBody,
  TableCell,
  TableHeaderCell as TableHead,
  TableHeader,
  TableRow,
} from "@astryxdesign/core/Table";

export function Table({ children, className }: { children: ReactNode; className?: string }) {
  return (
    <div className="sl-tabular min-w-0 overflow-x-auto rounded-lg bg-surface">
      <AstryxTable hasHover density="balanced" className={className}>{children}</AstryxTable>
    </div>
  );
}
