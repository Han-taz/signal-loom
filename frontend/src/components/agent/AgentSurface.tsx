"use client";

import Link from "next/link";
import { useId, type ReactNode } from "react";

import { Button, Input, Label, Select } from "@/components/ui";
import { useCopy, useI18n } from "@/design-system/i18n";
import { resolvePropValue, setFormPointer } from "@/lib/a2ui-pointer";
import type { A2UIComponentNode, A2UISurfaceState } from "@/lib/a2ui-schemas";
import { plainChanges } from "@/lib/plain-change";

const text = (value: unknown): string => (typeof value === "string" ? value : typeof value === "number" || typeof value === "boolean" ? String(value) : "");
const texts = (value: unknown): string[] => (Array.isArray(value) ? value.filter((item): item is string => typeof item === "string") : []);

function pointerOf(raw: unknown): string | null {
  return typeof raw === "object" && raw !== null && "@path" in raw && typeof raw["@path"] === "string" ? raw["@path"] : null;
}
function optionsOf(raw: unknown): { value: string; label: string }[] {
  return (Array.isArray(raw) ? raw : []).flatMap((item: unknown) => {
    if (typeof item !== "object" || item === null || !("value" in item)) return [];
    const value = text(item.value);
    return value ? [{ value, label: "label" in item ? text(item.label) || value : value }] : [];
  });
}

interface AgentSurfaceProps {
  surface: A2UISurfaceState;
  busy: boolean;
  onChange: (surface: A2UISurfaceState) => void;
  onAction: (componentId: string, name: string, context: Record<string, unknown>) => void;
}

/**
 * Draws the server's `signalloom.v1` cards from a fixed list of components. Anything else in a
 * surface draws nothing. Order drafts and edits of an open strategy have their own cards.
 */
export function AgentSurface({ surface, busy, onChange, onAction }: AgentSurfaceProps) {
  const { locale } = useI18n();
  const ko = locale === "ko";
  const t = useCopy();
  const fieldPrefix = useId();
  const model = surface.dataModel;
  const root = surface.components.root;

  function draw(node: A2UIComponentNode | undefined, seen: readonly string[]): ReactNode {
    if (!node || seen.includes(node.id)) return null;
    const prop = (name: string) => resolvePropValue(model, node.props[name]);
    const field = `${fieldPrefix}-${node.id}`;
    const pointer = pointerOf(node.props.value);
    const write = (value: string) => { if (pointer) onChange({ ...surface, dataModel: setFormPointer(model, pointer, value) }); };

    switch (node.component) {
      case "Card":
        return (
          <Box key={node.id} title={text(prop("title"))}>
            {node.children.map((id) => draw(surface.components[id], [...seen, node.id]))}
          </Box>
        );
      case "Text":
        return <p key={node.id} className={`text-xs break-words ${node.props.tone === "secondary" ? "text-muted-foreground" : ""}`}>{text(prop("text"))}</p>;
      case "MetricRow":
        return (
          <dl key={node.id} className="flex justify-between gap-3 text-xs">
            <dt className="text-muted-foreground">{text(prop("label"))}</dt><dd className="sl-tabular text-right font-medium">{text(prop("value"))}</dd>
          </dl>
        );
      case "TextInput":
      case "DecimalInput":
        return (
          <div key={node.id} className="space-y-1">
            <Label htmlFor={field}>{text(prop("label"))}</Label>
            <Input id={field} value={text(prop("value"))} disabled={busy} inputMode={node.component === "DecimalInput" ? "decimal" : undefined} onChange={({ target }) => write(target.value)} />
          </div>
        );
      case "AllocationSlider": {
        // The model holds a fraction as text, so the percent is moved two digits, never multiplied.
        const percent = Math.min(100, Math.max(1, Math.round(Number(text(prop("value")) || "0.15") * 100)));
        return (
          <div key={node.id} className="space-y-1">
            <div className="flex justify-between"><Label htmlFor={field}>{text(prop("label"))}</Label><output htmlFor={field} className="sl-tabular text-xs font-medium">{percent}%</output></div>
            <input id={field} type="range" min={1} max={100} value={percent} disabled={busy} className="w-full accent-accent"
              onChange={({ target }) => write(target.value === "100" ? "1.00" : `0.${target.value.padStart(2, "0")}`)} />
          </div>
        );
      }
      case "ChoiceGroup":
        return (
          <div key={node.id} className="space-y-1">
            <Label htmlFor={field}>{text(prop("label"))}</Label>
            <Select id={field} value={text(prop("value"))} disabled={busy} onChange={({ target }) => write(target.value)}>
              {optionsOf(node.props.options).map(({ value, label }) => <option key={value} value={value}>{label}</option>)}
            </Select>
          </div>
        );
      case "ActionBar": {
        const name = text(node.props.actionName);
        const bindings = typeof node.props.contextBindings === "object" && node.props.contextBindings !== null ? node.props.contextBindings : {};
        return (
          <Button key={node.id} size="sm" disabled={busy || !name}
            onClick={() => onAction(node.id, name, Object.fromEntries(Object.entries(bindings).map(([key, value]) => [key, resolvePropValue(model, value)])))}>
            {text(prop("primaryLabel")) || t("적용", "Apply")}
          </Button>
        );
      }
      case "WorkflowDiffCard": {
        const proposal = { proposalId: prop("proposalId"), proposalSignature: prop("proposalSignature") };
        return (
          <Box key={node.id} title={text(prop("workflowName")) || text(prop("title"))} label={text(prop("title"))}>
            <ul className="space-y-0.5 text-xs text-muted-foreground">
              {plainChanges(texts(prop("changes")), ko).map((line, index) => <li key={index} className="break-words">{line}</li>)}
            </ul>
            <div className="flex flex-wrap gap-1.5">
              <Button size="sm" disabled={busy} onClick={() => onAction(node.id, "apply_proposal", proposal)}>{t("편집기에서 열기", "Open in the editor")}</Button>
              <Button size="sm" variant="outline" disabled={busy} onClick={() => onAction(node.id, "discard_proposal", { proposalId: proposal.proposalId })}>{t("버리기", "Discard")}</Button>
            </div>
            <p className="text-xs text-muted-foreground">{t("열어도 저장되거나 실행되지 않습니다.", "Opening it does not save or start anything.")}</p>
          </Box>
        );
      }
      case "ConfirmDangerCard":
        // Deleting by chat is easy to do by mistake, so the strategy list is the only place for it.
        return (
          <Box key={node.id} title={text(prop("targetName"))} label={t("삭제할 전략", "Strategy to delete")}>
            <p className="text-xs text-warning-text">{text(prop("warning"))}</p>
            <Link href="/strategies" className="text-xs font-medium underline underline-offset-2">{t("전략 목록에서 삭제하기", "Delete it in the strategy list")}</Link>
          </Box>
        );
      case "DiagnosticsCard":
        return (
          <Box key={node.id} title={text(prop("title"))}>
            <ul className="list-disc space-y-1 pl-4 text-xs">{texts(prop("reasons")).map((reason, index) => <li key={index} className="break-words">{reason}</li>)}</ul>
          </Box>
        );
      default:
        return null;
    }
  }
  return <>{draw(root, [])}</>;
}

function Box({ title, label, children }: { title: string; label?: string; children: ReactNode }) {
  return (
    <section aria-label={label ?? title} className="space-y-2 rounded-md border border-border-strong p-2.5">
      {title && <h4 className="text-xs font-semibold break-words">{title}</h4>}
      {children}
    </section>
  );
}
