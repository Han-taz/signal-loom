"use client";

import { Search } from "lucide-react";
import { useRef, useState, type KeyboardEvent } from "react";

import type { Candidate } from "@/components/strategy/NewStrategyScreen";
import { Input } from "@/components/ui";
import { useCopy, useI18n } from "@/design-system/i18n";
import { PRESET_CATEGORIES, searchPresets, type PresetCategory } from "@/lib/strategy-library";
import { STRATEGY_PRESETS, type StrategyPreset } from "@/lib/workflow-graph";
import type { WorkflowGraph } from "@/lib/workflow-schemas";
import { cn } from "@/lib/utils";

const CHIP = "h-6.5 rounded-md border px-2 text-xs font-medium focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring aria-pressed:border-accent aria-pressed:bg-accent aria-pressed:text-accent-foreground border-border-strong text-muted-foreground hover:text-foreground max-[759px]:h-10";

/** The ready-made strategies. One click shows a strategy, Enter or a double click opens it. */
export function LibraryStart({ onCandidate, onOpen }: { onCandidate: (candidate: Candidate) => void; onOpen: (graph: WorkflowGraph) => void }) {
  const t = useCopy();
  const { locale } = useI18n();
  const ko = locale === "ko";
  const list = useRef<HTMLUListElement>(null);
  const [query, setQuery] = useState("");
  const [category, setCategory] = useState<PresetCategory | null>(null);
  const [market, setMarket] = useState<StrategyPreset["currency"] | null>(null);
  const [chosen, setChosen] = useState<string | null>(null);
  const matches = searchPresets(STRATEGY_PRESETS, query).filter(({ currency }) => market === null || currency === market);
  const shown = matches.filter((preset) => category === null || preset.category === category);

  function choose(preset: StrategyPreset) {
    setChosen(preset.key);
    onCandidate({ graph: preset.graph });
  }

  function onKeyDown(event: KeyboardEvent<HTMLUListElement>) {
    const step = event.key === "ArrowDown" ? 1 : event.key === "ArrowUp" ? -1 : 0;
    if (!step) return;
    event.preventDefault();
    const rows = [...list.current?.querySelectorAll<HTMLButtonElement>("button[data-key]") ?? []];
    const next = rows[rows.findIndex((row) => row === document.activeElement) + step];
    const preset = shown.find(({ key }) => key === next?.dataset.key);
    if (!next || !preset) return;
    next.focus();
    choose(preset);
  }

  return (
    <div className="flex h-full flex-col">
      <div className="shrink-0 space-y-2 border-b border-border p-3">
        <div className="relative">
          <Search size={14} aria-hidden className="pointer-events-none absolute top-1/2 left-2.5 -translate-y-1/2 text-muted-foreground" />
          <Input type="search" className="pl-8" aria-label={t("전략 찾기", "Find a strategy")} placeholder={t("이름, 방법, 종목 코드", "Name, method or ticker")} value={query} onChange={({ target }) => setQuery(target.value)}
            onKeyDown={(event) => { if (event.key === "ArrowDown") { event.preventDefault(); list.current?.querySelector<HTMLButtonElement>("button[data-key]")?.focus(); } }} />
        </div>
        <div role="group" aria-label={t("시장", "Market")} className="flex gap-1">
          {([[null, t("모든 시장", "All markets")], ["KRW", t("한국", "Korea")], ["USD", t("미국", "US")]] as const).map(([value, name]) => (
            <button key={name} type="button" aria-pressed={market === value} onClick={() => setMarket(value)} className={CHIP}>{name}</button>
          ))}
        </div>
        <div role="group" aria-label={t("방법", "Method")} className="flex flex-wrap gap-1">
          <button type="button" aria-pressed={category === null} onClick={() => setCategory(null)} className={CHIP}>{t("전체", "All")} {matches.length}</button>
          {PRESET_CATEGORIES.map(({ key, ...name }) => (
            <button key={key} type="button" aria-pressed={category === key} onClick={() => setCategory(key)} className={CHIP}>{name[locale]} {matches.filter((preset) => preset.category === key).length}</button>
          ))}
        </div>
      </div>
      <ul ref={list} aria-label={t("전략 모음", "Strategy library")} data-testid="strategy-library" className="min-h-0 flex-1 overflow-y-auto" onKeyDown={onKeyDown}>
        {shown.length === 0 && <li role="status" className="px-3 py-6 text-center text-sm text-muted-foreground">{t("맞는 전략이 없습니다. 다른 말이나 분류로 찾아보세요.", "No strategy matches. Try another word or filter.")}</li>}
        {shown.map((preset) => (
          <li key={preset.key} className="border-b border-border">
            <button type="button" data-key={preset.key} data-testid={`preset-${preset.key}`} aria-pressed={chosen === preset.key} onClick={() => { if (chosen !== preset.key) choose(preset); }} onDoubleClick={() => onOpen(preset.graph)}
              onKeyDown={(event) => { if (event.key === "Enter" && chosen === preset.key) { event.preventDefault(); onOpen(preset.graph); } }}
              className={cn("block w-full border-l-2 border-transparent px-3 py-2 text-left hover:bg-surface-elevated focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-inset", chosen === preset.key && "border-l-ring bg-surface-muted")}>
              <span className="flex items-baseline gap-2">
                <span className="text-sm font-medium">{ko ? preset.labelKo : preset.labelEn}</span>
                <span className="ml-auto shrink-0 text-xs text-muted-foreground">{preset.currency === "KRW" ? t("한국", "KR") : t("미국", "US")}</span>
              </span>
              <span className="mt-0.5 block text-xs leading-relaxed text-muted-foreground">{ko ? preset.summaryKo : preset.summaryEn}</span>
            </button>
          </li>
        ))}
      </ul>
    </div>
  );
}
