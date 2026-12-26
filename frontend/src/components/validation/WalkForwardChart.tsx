"use client";

import { useSettingName } from "@/components/validation/ParameterMap";
import { useCopy } from "@/design-system/i18n";
import { addDecimal, changeFraction, directionClass, roundDecimal, signedPercent } from "@/lib/format";
import type { WalkForward } from "@/lib/quant";
import { fieldValue, missingText, type Copy } from "@/lib/quant-text";
import type { WorkflowGraph } from "@/lib/workflow-schemas";

const day = (iso: string) => Date.parse(iso);

function chosenValues(axes: WalkForward["axes"], cellId: string | null, t: Copy): string {
  if (cellId === null) return t("고를 값 없음", "nothing qualified");
  const picks = cellId.split("-").map(Number);
  return axes.map((axis, index) => fieldValue(axis.field, axis.values[picks[index] ?? 0] ?? "0")).join(" / ");
}

/** Return of each test year, read from the joined curve of total returns. */
export function foldReturns(test: WalkForward["test"]): (string | null)[] {
  let base = "1";
  return test.choices.map(({ fold }) => {
    const inside = test.test_curve.filter(({ day: date, value }) => value !== null && date >= fold.test_start && date < fold.test_end);
    const last = inside.at(-1)?.value;
    if (last === null || last === undefined) return null;
    const end = addDecimal(last, "1");
    const change = changeFraction(end, base);
    base = end;
    return change;
  });
}

/** Each row picks its settings on the gray years and is judged on the colored one after them. */
export function WalkForwardChart({ result, graph }: { result: WalkForward; graph: WorkflowGraph | null }) {
  const t = useCopy();
  const nameOf = useSettingName(graph);
  const { choices } = result.test;
  const start = choices[0]?.fold.train_start;
  const end = choices.at(-1)?.fold.test_end;
  if (!start || !end) return <p className="text-xs text-muted-foreground">{t("나눌 수 있는 기간이 없습니다.", "The history is too short to split.")}</p>;
  const span = day(end) - day(start);
  const at = (iso: string) => ((day(iso) - day(start)) / span) * 100;
  const returns = foldReturns(result.test);
  return (
    <div className="space-y-1.5">
      <p className="flex flex-wrap gap-x-4 text-xs text-muted-foreground">
        <span className="inline-flex items-center gap-1.5"><span aria-hidden className="h-2 w-4 rounded-sm bg-border-strong" />{t("값을 고른 기간", "Settings chosen here")}</span>
        <span className="inline-flex items-center gap-1.5"><span aria-hidden className="h-2 w-4 rounded-sm bg-chart-2" />{t("고른 값으로 시험한 기간", "Tested with them here")}</span>
      </p>
      <p className="text-xs text-muted-foreground">{t("고른 값", "Chosen values")}: {result.axes.map((axis) => nameOf(axis)).join(" / ")}</p>
      <table className="w-full table-fixed text-xs">
        <thead className="sr-only"><tr><th>{t("기간", "Period")}</th><th>{t("고른 값과 시험 수익", "Settings and test return")}</th></tr></thead>
        <tbody>
          {choices.map(({ fold, cell_id, train_sharpe }, index) => {
            const change = returns[index];
            return (
              <tr key={fold.test_start} className="border-b border-border last:border-0">
                <td className="w-2/5 py-1.5 pr-3 align-middle">
                  <span className="relative block h-3" role="img" aria-label={t(`${fold.train_start}부터 고르고 ${fold.test_start}부터 ${fold.test_end}까지 시험`, `Chosen from ${fold.train_start}, tested ${fold.test_start} to ${fold.test_end}`)}>
                    <span className="absolute h-full rounded-sm bg-border-strong" style={{ left: `${at(fold.train_start)}%`, width: `calc(${at(fold.test_start) - at(fold.train_start)}% - 2px)` }} />
                    <span className="absolute h-full rounded-sm bg-chart-2" style={{ left: `${at(fold.test_start)}%`, width: `${at(fold.test_end) - at(fold.test_start)}%` }} />
                  </span>
                </td>
                <td className="sl-tabular py-1.5">
                  <span className="flex flex-wrap justify-between gap-x-2">
                    <span>{fold.test_start.slice(0, 7)} <span className="text-muted-foreground">{chosenValues(result.axes, cell_id, t)}
                      {train_sharpe.value === null ? ` · ${missingText(train_sharpe.missing_reason, t)}` : ""}</span></span>
                    <span className={`font-medium ${directionClass(change)}`}>{change ? signedPercent(change) : t("거래 없음", "no trades")}</span>
                  </span>
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
      <p className="sl-tabular text-xs text-muted-foreground">
        {t("고른 기간의 샤프", "Sharpe while choosing")} {result.test.train_sharpe.value ? roundDecimal(result.test.train_sharpe.value, 2) : "—"}
        {" → "}{t("시험한 기간의 샤프", "Sharpe when tested")} {result.test.test_sharpe.value ? roundDecimal(result.test.test_sharpe.value, 2) : missingText(result.test.test_sharpe.missing_reason, t)}
        {` · ${t(`시험한 거래일 ${result.test.test_sharpe.sample.toLocaleString("en-US")}일`, `${result.test.test_sharpe.sample.toLocaleString("en-US")} tested days`)}`}
      </p>
    </div>
  );
}
