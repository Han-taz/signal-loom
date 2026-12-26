"use client";

import { useEffect, useMemo, useState } from "react";

import { useTrading } from "@/components/frame/trading";
import { Button } from "@/components/ui";
import { useCopy } from "@/design-system/i18n";
import { freeName, staleName } from "@/lib/strategy-name";
import { suggestStrategyName } from "@/lib/strategy-list-api";
import type { EditorDoc } from "@/lib/workflow-editor";
import type { WorkflowGraph } from "@/lib/workflow-schemas";

interface NameNoticeProps {
  doc: EditorDoc;
  /** Null while the rule cannot be read. */
  graph: WorkflowGraph | null;
  /** Names of the stocks in the rule. They may hold numbers. */
  stocks: readonly string[];
  /** Names of the other strategies. */
  taken: ReadonlySet<string>;
  /** One undo step, also when it changes both. */
  onChange: (texts: { name?: string; description?: string }) => void;
}

/** One line under the header when the name or the description states a number the rule no longer has, or belongs to another strategy. */
export function NameNotice({ doc, graph, stocks, taken, onChange }: NameNoticeProps) {
  const t = useCopy();
  const { client } = useTrading();
  const name = doc.meta.name;
  const stale = useMemo(() => staleName(name, doc.nodes, stocks), [doc.nodes, name, stocks]);
  const { description } = doc.meta;
  const staleText = useMemo(() => staleName(description, doc.nodes, stocks), [description, doc.nodes, stocks]);
  const [keptText, setKeptText] = useState<string | null>(null);
  const [kept, setKept] = useState<string | null>(null);
  const asks = stale !== null && stale.corrected === null && kept !== name;
  const rule = useMemo(() => asks && graph ? JSON.stringify(graph) : null, [asks, graph]);
  const [suggested, setSuggested] = useState<string | null>(null);
  useEffect(() => {
    setSuggested(null);
    if (!rule) return;
    const controller = new AbortController();
    const timer = window.setTimeout(() => {
      // Without an answer the owner still learns that the name is out of date.
      suggestStrategyName(client, rule, controller.signal).then((found) => { if (!controller.signal.aborted) setSuggested(found); }, () => undefined);
    }, 400);
    return () => { window.clearTimeout(timer); controller.abort(); };
  }, [client, rule]);

  if (stale && kept !== name) {
    const next = stale.corrected ?? suggested;
    const offer = next === null ? null : freeName(next, taken);
    return (
      <div role="status" data-testid="name-notice" className="flex shrink-0 flex-wrap items-center gap-2 border-b border-warning-border bg-warning-surface px-3 py-1 text-xs text-warning-text">
        <span>{t(`이름에 있는 숫자(${stale.missing.join(", ")})가 지금 규칙에는 없습니다.`, `The name says ${stale.missing.join(", ")}, which the rule no longer has.`)}</span>
        {offer && <Button size="sm" variant="outline" onClick={() => onChange({ name: offer, ...(staleText && { description: staleText.corrected ?? "" }) })}>{t(`‘${offer}’로 바꾸기`, `Rename to “${offer}”`)}</Button>}
        <Button size="sm" variant="ghost" onClick={() => setKept(name)}>{t("이름 그대로 두기", "Keep the name")}</Button>
      </div>
    );
  }
  if (staleText && keptText !== description) {
    const { corrected, missing } = staleText;
    return (
      <div role="status" data-testid="description-notice" className="flex shrink-0 flex-wrap items-center gap-2 border-b border-warning-border bg-warning-surface px-3 py-1 text-xs text-warning-text">
        <span>{t(`설명에 있는 숫자(${missing.join(", ")})가 지금 규칙에는 없습니다.`, `The description says ${missing.join(", ")}, which the rule no longer has.`)}</span>
        <Button size="sm" variant="outline" onClick={() => onChange({ description: corrected ?? "" })}>{corrected ? t("설명을 지금 규칙에 맞추기", "Match it to the rule") : t("설명 지우기", "Clear the description")}</Button>
        <Button size="sm" variant="ghost" onClick={() => setKeptText(description)}>{t("설명 그대로 두기", "Keep it")}</Button>
      </div>
    );
  }
  if (taken.has(name.trim())) {
    return (
      <p role="status" data-testid="name-notice" className="shrink-0 border-b border-border bg-surface-elevated px-3 py-1 text-xs">
        {t(`같은 이름의 전략이 있습니다. 저장하면 ‘${freeName(name.trim(), taken)}’가 됩니다.`, `Another strategy has this name. It will be saved as “${freeName(name.trim(), taken)}”.`)}
      </p>
    );
  }
  return null;
}
