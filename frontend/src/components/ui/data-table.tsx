"use client";

import { ArrowDown, ArrowUp } from "lucide-react";
import { useMemo, useRef, useState, type KeyboardEvent, type ReactNode } from "react";

import { useRovingFocus } from "@/components/ui/roving";
import { cn } from "@/lib/utils";

export interface DataColumn<Row> {
  id: string;
  header: string;
  /** Numbers and money go to the end so digits line up. */
  align?: "start" | "end";
  cell: (row: Row) => ReactNode;
  /** Ascending order. A column without it cannot be sorted. */
  compare?: (left: Row, right: Row) => number;
  /** Takes the leftover width and cuts long text. The cell should carry a `title`. */
  grow?: boolean;
  /** Heads the card on phones, without its column name. */
  title?: boolean;
  /** Left out when the work area is too narrow for every column. Phone cards still show it. */
  optional?: boolean;
  /** Stays in view at the right edge while the table scrolls sideways. */
  actions?: boolean;
}

export interface DataSort {
  id: string;
  direction: "asc" | "desc";
}

interface DataTableProps<Row> {
  /** Accessible name. */
  label: string;
  rows: readonly Row[];
  columns: readonly DataColumn<Row>[];
  rowKey: (row: Row) => string;
  /** Without it, rows keep the given order until a header is pressed. */
  defaultSort?: DataSort;
  onRowOpen?: (row: Row) => void;
  selectedKey?: string | null;
  empty?: ReactNode;
}

/**
 * Dense table: 32 px rows, 13 px tabular text, sticky header, sortable columns. Sorting is stable
 * and compares real values, never the formatted text. The table is one Tab stop, and arrow keys
 * move between its rows and controls. On phones each row becomes a card.
 */
export function DataTable<Row>({
  label, rows, columns, rowKey, defaultSort, onRowOpen, selectedKey, empty,
}: DataTableProps<Row>) {
  const root = useRef<HTMLTableElement>(null);
  const roving = useRovingFocus(root, "grid");
  const [sort, setSort] = useState<DataSort | undefined>(defaultSort);
  const sorted = useMemo(() => {
    const compare = columns.find(({ id }) => id === sort?.id)?.compare;
    if (!compare) return rows;
    const factor = sort?.direction === "desc" ? -1 : 1;
    return [...rows].sort((left, right) => factor * compare(left, right));
  }, [columns, rows, sort]);

  if (rows.length === 0 && empty) return <>{empty}</>;

  function press(id: string) {
    setSort((current) => ({ id, direction: current?.id === id && current.direction === "desc" ? "asc" : "desc" }));
  }

  return (
    <table ref={root} className="sl-data-table" aria-label={label} {...roving}>
      <thead>
        <tr>
          {columns.map((column) => {
            const active = sort?.id === column.id;
            const Arrow = sort?.direction === "asc" ? ArrowUp : ArrowDown;
            return (
              <th key={column.id} scope="col" data-align={column.align} data-actions={column.actions || undefined}
                data-grow={column.grow || undefined} data-optional={column.optional || undefined}
                aria-sort={active ? (sort?.direction === "asc" ? "ascending" : "descending") : undefined}>
                {column.compare ? (
                  <button type="button" onClick={() => press(column.id)}>
                    {column.header}
                    <Arrow size={12} aria-hidden className={active ? "" : "opacity-0"} />
                  </button>
                ) : column.actions ? <span className="sr-only">{column.header}</span> : column.header}
              </th>
            );
          })}
        </tr>
      </thead>
      <tbody>
        {sorted.map((row) => {
          const key = rowKey(row);
          return (
            <tr key={key} aria-selected={selectedKey === undefined ? undefined : selectedKey === key}
              className={cn(onRowOpen && "cursor-pointer")}
              {...(onRowOpen && {
                tabIndex: 0,
                onClick: () => onRowOpen(row),
                onKeyDown: (event: KeyboardEvent) => {
                  if (event.key === "Enter" && event.target === event.currentTarget) onRowOpen(row);
                },
              })}>
              {columns.map((column) => (
                <td key={column.id} data-label={column.header} data-align={column.align}
                  data-actions={column.actions || undefined} data-grow={column.grow || undefined} data-title={column.title || undefined}
                    data-optional={column.optional || undefined}
                  onClick={column.actions ? (event) => event.stopPropagation() : undefined}>
                  {column.cell(row)}
                </td>
              ))}
            </tr>
          );
        })}
      </tbody>
    </table>
  );
}
