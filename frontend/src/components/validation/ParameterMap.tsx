"use client";

import { useMemo, useState, type CSSProperties } from "react";

import { useSymbolNames } from "@/components/strategy/use-symbol-names";
import { useCopy } from "@/design-system/i18n";
import { decimalSign, signedPercent } from "@/lib/format";
import type { ParameterAxis, ParameterPlane } from "@/lib/quant";
import { fallText, fieldValue, missingText } from "@/lib/quant-text";
import { symbolsOf } from "@/lib/rule-outline";
import { settingName } from "@/lib/rule-traits";
import { docFromGraph } from "@/lib/workflow-editor";
import type { WorkflowGraph } from "@/lib/workflow-schemas";

type Cell = ParameterPlane["cells"][number];

/** Names a setting in the words of the rule, with the stock names from the server. */
export function useSettingName(graph: WorkflowGraph | null): (axis: Pick<ParameterAxis, "node_id" | "field">) => string {
  const t = useCopy();
  const names = useSymbolNames(useMemo(() => graph ? symbolsOf(docFromGraph(graph).nodes) : [], [graph]));
  return (axis) => settingName(axis, graph, names, t);
}

/** Stronger color for a better result. The number is always in the cell, so color never stands alone. */
function shade(cell: Cell | undefined, strongest: number): CSSProperties | undefined {
  const raw = cell?.sharpe.value;
  if (raw === null || raw === undefined || strongest === 0) return undefined;
  const strength = Math.round((Math.abs(Number(raw)) / strongest) * 45);
  return { background: `color-mix(in oklab, var(${decimalSign(raw) < 0 ? "--sl-chart-3" : "--sl-chart-1"}) ${strength}%, var(--sl-surface))` };
}

/** Return per unit of risk for every pair of settings. A good rule sits in a wide patch, not on a lone peak. */
export function ParameterMap({ plane, graph }: { plane: ParameterPlane; graph: WorkflowGraph | null }) {
  const t = useCopy();
  const nameOf = useSettingName(graph);
  const [pointed, setPointed] = useState<Cell | null>(null);
  const [rows, columns] = plane.axes;
  if (!rows) return null;
  const cellAt = (row: number, column: number) => plane.cells.find((cell) => cell.row === row && cell.column === column);
  const strongest = Math.max(...plane.cells.map(({ sharpe }) => Math.abs(Number(sharpe.value ?? "0"))));
  const shown = pointed ?? cellAt(plane.chosen[0], plane.chosen[1]);
  // One setting reads best from left to right, so its values become the columns.
  const across = columns ?? rows;
  const down = columns ? rows : null;

  const cell = (row: number, column: number) => {
    const found = cellAt(row, column);
    const own = plane.chosen[0] === row && plane.chosen[1] === column;
    return (
      <td key={`${row}-${column}`} style={shade(found, strongest)} onPointerEnter={() => found && setPointed(found)}
        className={`sl-tabular h-8 min-w-12 border border-surface px-1 text-center text-xs ${own ? "font-semibold outline-2 -outline-offset-2 outline-foreground" : ""}`}>
        {found?.sharpe.value ? Number(found.sharpe.value).toFixed(2) : "—"}
        {own && <span className="sr-only"> {t("지금 값", "current setting")}</span>}
      </td>
    );
  };
  return (
    <div className="space-y-1.5">
      <div className="overflow-x-auto">
        <table className="border-collapse" onPointerLeave={() => setPointed(null)}>
          <caption className="pb-1 text-left text-xs text-muted-foreground">{t("칸의 숫자는 샤프(위험 1을 감수하고 얻은 수익), 테두리는 지금 값", "Each number is the Sharpe ratio (return per unit of risk). The outline is the current setting")}</caption>
          <thead>
            <tr>
              {down && <th scope="col" className="pr-2 text-left text-xs font-normal text-muted-foreground">{nameOf(down)} ↓ / {nameOf(across)} →</th>}
              {across.values.map((value) => <th key={value} scope="col" className="sl-tabular h-6 px-1 text-xs font-medium">{fieldValue(across.field, value)}</th>)}
            </tr>
          </thead>
          <tbody>
            {down ? down.values.map((value, row) => (
              <tr key={value}>
                <th scope="row" className="sl-tabular pr-2 text-right text-xs font-medium">{fieldValue(down.field, value)}</th>
                {across.values.map((_, column) => cell(row, column))}
              </tr>
            )) : <tr>{across.values.map((_, row) => cell(row, 0))}</tr>}
          </tbody>
        </table>
      </div>
      {!down && <p className="text-xs text-muted-foreground">{nameOf(across)}</p>}
      {shown && (
        <p className="sl-tabular min-h-4 text-xs text-muted-foreground">
          {plane.axes.map((axis, index) => `${nameOf(axis)} ${fieldValue(axis.field, axis.values[index === 0 ? shown.row : shown.column] ?? "0")}`).join(", ")}{": "}
          {t("연", "yearly")} {shown.cagr.value ? signedPercent(shown.cagr.value) : missingText(shown.cagr.missing_reason, t)}
          {" · "}{t("낙폭", "drawdown")} {shown.max_drawdown.value ? fallText(shown.max_drawdown.value) : "—"}
          {" · "}{t(`거래 ${shown.closed_trades}회`, `${shown.closed_trades} trades`)}
        </p>
      )}
      {plane.test.chosen_on_edge && <p className="text-xs text-warning-text">{t("지금 값이 지도 가장자리에 있습니다. 바깥쪽 값도 넣어 다시 보세요.", "The current setting is on the edge of the map. Add values beyond it.")}</p>}
    </div>
  );
}
