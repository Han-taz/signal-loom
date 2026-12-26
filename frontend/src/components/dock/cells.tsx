"use client";

import { SymbolLabel } from "@/components/frame/symbol-name";
import { useWorkbench } from "@/components/frame/workbench";
import { useCopy, useI18n } from "@/design-system/i18n";
import type { OrderRecord, SymbolId } from "@/lib/schemas";
import { symbolCode } from "@/lib/symbols";
import { compareDecimal } from "@/lib/format";

/** A symbol that opens its chart. */
export function SymbolCell({ symbol }: { symbol: SymbolId }) {
  const { openChart } = useWorkbench();
  const t = useCopy();
  const { locale } = useI18n();
  return (
    <button type="button" className="rounded-sm text-left hover:underline" aria-label={t(`${symbolCode(symbol, locale)} 차트 열기`, `Open the ${symbolCode(symbol, locale)} chart`)}
      onClick={(event) => { event.stopPropagation(); openChart(symbol); }}>
      <SymbolLabel symbol={symbol} />
    </button>
  );
}

export function TimeCell({ iso }: { iso: string }) {
  const { locale } = useI18n();
  const date = new Date(iso);
  const text = date.toLocaleString(locale, { month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", hourCycle: "h23" });
  return <time dateTime={iso} title={date.toLocaleString(locale)} className="text-muted-foreground">{text}</time>;
}

export function SideCell({ order }: { order: Pick<OrderRecord, "side" | "order_kind"> }) {
  const { messages } = useI18n();
  return (
    <span>
      <span className="font-medium">{messages.orderSide[order.side]}</span>{" "}
      <span className="text-muted-foreground">{messages.orderKind[order.order_kind]}</span>
    </span>
  );
}

export const byText = <Row,>(read: (row: Row) => string) => (a: Row, b: Row) => read(a).localeCompare(read(b));
export const byDecimal = <Row,>(read: (row: Row) => string | null) => (a: Row, b: Row) => {
  const left = read(a);
  const right = read(b);
  if (left === null || right === null) return left === right ? 0 : left === null ? -1 : 1;
  return compareDecimal(left, right);
};
