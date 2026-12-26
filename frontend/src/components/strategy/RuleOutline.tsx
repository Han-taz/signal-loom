"use client";

import { CircleAlert, Plus, Settings2, TriangleAlert, X } from "lucide-react";
import { memo, useEffect, useRef, type MouseEvent, type ReactNode } from "react";

import { Sentence, type ChangeValue } from "@/components/strategy/Sentence";
import type { BlockChange, MatchView, RuleView } from "@/components/strategy/use-rule-view";
import { Button } from "@/components/ui";
import { useCopy, useI18n } from "@/design-system/i18n";
import type { ConditionRole, GuardField } from "@/lib/rule-actions";
import { sectionName, type OutlineLine, type SectionId } from "@/lib/rule-outline";
import { localized } from "@/lib/workflow-blocks";
import type { Issue } from "@/lib/workflow-validate";
import { cn } from "@/lib/utils";

export type OutlineAdd = { kind: "condition"; role: ConditionRole; anchor: { x: number; y: number } } | { kind: "guard"; field: GuardField } | { kind: "sell_when_entry_fails" };

interface RuleOutlineProps {
  view: RuleView;
  selectedIds: readonly string[];
  onSelect: (id: string) => void;
  /** Without these the outline is for reading. */
  onChange?: ChangeValue;
  onRemove?: (line: OutlineLine) => void;
  onAdd?: (add: OutlineAdd) => void;
  onSettings?: (id: string) => void;
}

/** The strategy in sentences. Five sections, always all of them, in the order a rule is read. */
export function RuleOutline({ view, selectedIds, onSelect, onChange, onRemove, onAdd, onSettings }: RuleOutlineProps) {
  const t = useCopy();
  const ko = useI18n().locale === "ko";
  const root = useRef<HTMLDivElement>(null);
  const selected = selectedIds.at(-1);
  useEffect(() => {
    if (selected === undefined) return;
    const line = root.current?.querySelector(`[data-covers~="${CSS.escape(selected)}"]`);
    line?.scrollIntoView?.({ block: "nearest" });
  }, [selected]);

  const whole = view.issues.filter(({ nodeId }) => nodeId === null);
  const chain = view.flow.chains.length === 1 ? view.flow.chains[0] : undefined;
  const acts = view.flow.standalone.length > 0;
  const guard = chain?.exits.find((clause) => clause.kind === "guard");
  const guardConfig = guard && view.doc.nodes.find(({ id }) => id === guard.nodeId)?.data.config;
  const canSell = chain?.entry ?? null;

  function tools(section: SectionId): ReactNode {
    if (!onAdd || acts || (view.flow.chains.length > 1)) return null;
    const button = (label: string, onClick: (event: MouseEvent<HTMLButtonElement>) => void) => (
      <Button key={label} size="sm" variant="ghost" className="-ml-1.5" onClick={onClick}><Plus size={13} aria-hidden />{label}</Button>
    );
    const add = (label: string, what: OutlineAdd) => button(label, () => onAdd(what));
    const condition = (label: string, role: ConditionRole) => button(label, ({ currentTarget }) => {
      const box = currentTarget.getBoundingClientRect();
      onAdd({ kind: "condition", role, anchor: { x: box.left, y: box.bottom } });
    });
    if (section === "entry") return condition(chain?.entry ? t("조건 추가", "Add a condition") : t("사는 조건 추가", "Add a buying rule"), "entry");
    if (section !== "exit" || !canSell) return null;
    const guards: [GuardField, string][] = [["stop_loss_pct", t("손절", "Stop-loss")], ["take_profit_pct", t("익절", "Take-profit")], ["trailing_stop_pct", t("추적 손절", "Trailing stop")]];
    return <>
      {!chain?.exits.length && add(t("사는 조건이 깨지면 팔기", "Sell when the buying rule ends"), { kind: "sell_when_entry_fails" })}
      {condition(t("파는 조건", "Selling rule"), "exit")}
      {guards.filter(([field]) => guardConfig?.[field] === undefined || guardConfig[field] === null).map(([field, label]) => add(label, { kind: "guard", field }))}
    </>;
  }

  return (
    <div ref={root} data-testid="rule-outline" className="min-h-full bg-surface pb-3 text-sm">
      {whole.length > 0 && (
        <ul className="space-y-1 border-b border-warning-border bg-warning-surface px-3 py-2 text-xs text-warning-text">
          {whole.map(({ text }, index) => <li key={index} className="flex gap-1.5"><CircleAlert size={13} className="mt-0.5 shrink-0" aria-hidden />{localized(text, ko)}</li>)}
        </ul>
      )}
      {view.outline.map(({ id, lines, missing, pending }) => (
        <section key={id} aria-labelledby={`outline-${id}`} data-testid={`section-${id}`} className="border-b border-border px-3 py-2">
          <h3 id={`outline-${id}`} className="text-xs font-medium text-muted-foreground">{sectionName(id, ko)}</h3>
          {missing && (
            <p data-testid={`missing-${id}`} className="my-1 flex items-center gap-1.5 rounded-sm border border-warning-border bg-warning-surface px-2 py-1 font-medium text-warning-text">
              <TriangleAlert size={14} className="shrink-0" aria-hidden />{missing}
            </p>
          )}
          {pending && <p className="py-0.5 text-muted-foreground">{pending}</p>}
          {lines.length > 0 && (
            <ul className="mt-0.5">
              {lines.map((line) => (
                <Line key={line.key} line={line} selected={line.nodeId !== null && (line.nodeId === selected || (selected !== undefined && line.covers.includes(selected)))}
                  issues={issuesOf(view.issues, line)} change={changeOf(view, line)} match={line.match ? view.matches.get(line.match.nodeId) ?? null : null}
                  onSelect={onSelect} onChange={onChange} onRemove={onRemove} onSettings={onSettings} />
              ))}
            </ul>
          )}
          <div className="flex flex-wrap gap-x-1">{tools(id)}</div>
        </section>
      ))}
    </div>
  );
}

function issuesOf(issues: readonly Issue[], line: OutlineLine): readonly Issue[] {
  // A block can speak through several lines. Its problem is said once, on the first of them.
  return issues.filter(({ nodeId }) => nodeId !== null && line.covers.includes(nodeId));
}

function changeOf(view: RuleView, line: OutlineLine): BlockChange | null {
  const own = line.nodeId === null ? undefined : view.changes.get(line.nodeId);
  return own ?? (line.covers.some((id) => view.changes.has(id)) ? "changed" : null);
}

interface LineProps extends Pick<RuleOutlineProps, "onSelect" | "onChange" | "onRemove" | "onSettings"> {
  line: OutlineLine;
  selected: boolean;
  issues: readonly Issue[];
  change: BlockChange | null;
  match: MatchView | null;
}

const Line = memo(function Line({ line, selected, issues, change, match, onSelect, onChange, onRemove, onSettings }: LineProps) {
  const t = useCopy();
  const ko = useI18n().locale === "ko";
  const { nodeId } = line;
  const days = match && line.match ? (line.match.when === "pass" ? match.matched : match.ready - match.matched) : null;
  const small = "grid size-6 shrink-0 place-items-center rounded-sm text-muted-foreground opacity-0 hover:bg-surface-elevated hover:text-foreground focus-visible:opacity-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring group-hover:opacity-100 pointer-coarse:opacity-100";
  return (
    <li data-covers={line.covers.join(" ")} data-selected={selected || undefined} data-change={change ?? undefined}
      style={{ marginLeft: line.depth * 14 }}
      className={cn("group -mx-1.5 rounded-sm border-l-2 border-transparent px-1.5 py-0.5", selected && "border-l-ring bg-surface-muted", nodeId !== null && "cursor-pointer hover:bg-surface-elevated",
        change === "removed" && "line-through opacity-60", change && change !== "removed" && "border-l-signal bg-signal-surface")}
      onClick={() => { if (nodeId !== null) onSelect(nodeId); }}>
      <div className="flex items-start gap-1">
        <div className="min-w-0 flex-1">
          <Sentence parts={line.parts} onChange={change === "removed" ? undefined : onChange} />
          {line.match && (
            <span className={cn("sl-tabular ml-2 text-xs whitespace-nowrap text-muted-foreground", match?.old && "opacity-50")} data-testid={`match-${line.key}`}>
              {match && days !== null ? t(`${match.ready}일 중 ${days}일`, `${days} of ${match.ready} days`) : t("맞은 날 —", "days —")}
            </span>
          )}
        </div>
        {selected && nodeId !== null && onSettings && (
          <button type="button" className={cn(small, "opacity-100")} aria-label={t("모든 설정", "All settings")} title={t("모든 설정", "All settings")} onClick={(event) => { event.stopPropagation(); onSettings(nodeId); }}><Settings2 size={14} aria-hidden /></button>
        )}
        {line.remove && onRemove && (
          <button type="button" className={cn(small, selected && "opacity-100")} aria-label={t("이 줄 빼기", "Remove this line")} title={t("이 줄 빼기", "Remove this line")} onClick={(event) => { event.stopPropagation(); onRemove(line); }}><X size={14} aria-hidden /></button>
        )}
      </div>
      {issues.map(({ severity, text }, index) => (
        <p key={index} data-severity={severity} className="mt-0.5 flex items-start gap-1 text-xs text-warning-text">
          {severity === "error" ? <CircleAlert size={13} className="mt-0.5 shrink-0" aria-hidden /> : <TriangleAlert size={13} className="mt-0.5 shrink-0" aria-hidden />}
          {localized(text, ko)}
        </p>
      ))}
    </li>
  );
});
