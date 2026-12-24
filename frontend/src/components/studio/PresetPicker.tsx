"use client";

import { Badge } from "@astryxdesign/core/Badge";
import { Dialog, DialogHeader } from "@astryxdesign/core/Dialog";
import { Layout, LayoutContent } from "@astryxdesign/core/Layout";
import { Search } from "lucide-react";
import { useState } from "react";

import { Input } from "@/components/ui";
import { useI18n } from "@/design-system/i18n";
import { PRESET_CATEGORIES, searchPresets, type PresetCategory } from "@/lib/strategy-library";
import { STRATEGY_PRESETS, type StrategyPreset } from "@/lib/workflow-graph";

interface PresetPickerProps {
  onPick: (preset: StrategyPreset) => void;
  onClose: () => void;
}

/** Mount it to open it. A fresh mount starts with every category and an empty search. */
export function PresetPicker({ onPick, onClose }: PresetPickerProps) {
  const { locale, messages: { studio } } = useI18n();
  const ko = locale === "ko";
  const [query, setQuery] = useState("");
  const [category, setCategory] = useState<PresetCategory | null>(null);
  const matches = searchPresets(STRATEGY_PRESETS, query);
  const groups = PRESET_CATEGORIES
    .map(({ key, ...name }) => ({ key, name: name[locale], presets: matches.filter((preset) => preset.category === key) }));
  const shown = groups.filter(({ key, presets }) => presets.length > 0 && (category === null || key === category));
  const chips = [{ key: null, name: ko ? "전체" : "All", presets: matches }, ...groups];
  const onOpenChange = (open: boolean) => { if (!open) onClose(); };

  return (
    <Dialog isOpen onOpenChange={onOpenChange} width={760} aria-label={studio.presetsTitle}>
      <Layout
        header={<DialogHeader title={studio.presetsTitle} onOpenChange={onOpenChange} />}
        content={
          <LayoutContent>
            <div className="space-y-4" data-testid="preset-picker">
              <div className="relative">
                <Search size={16} aria-hidden className="pointer-events-none absolute top-1/2 left-3 -translate-y-1/2 text-muted-foreground" />
                <Input type="search" autoFocus className="pl-9" aria-label={studio.presetsSearch}
                  placeholder={studio.presetsSearch} value={query} onChange={({ target }) => setQuery(target.value)} />
              </div>
              <div role="group" aria-label={ko ? "전략 분류" : "Strategy category"} className="flex flex-wrap gap-2">
                {chips.map(({ key, name, presets }) => (
                  <button key={key ?? "all"} type="button" aria-pressed={category === key} onClick={() => setCategory(key)}
                    className={`rounded-full border px-3 py-1 text-xs font-medium focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none ${
                      category === key ? "border-accent bg-accent text-accent-foreground"
                        : "border-border-strong bg-surface text-muted-foreground hover:text-foreground"}`}>
                    {name} {presets.length}
                  </button>
                ))}
              </div>
              {!shown.length && <p role="status" className="text-sm text-muted-foreground">
                {ko ? "맞는 전략이 없어요. 다른 단어나 분류로 찾아보세요." : "No matching strategy. Try another word or category."}
              </p>}
              {shown.map(({ key, name, presets }) => (
                <section key={key} aria-label={name}>
                  <h3 className="mb-1.5 text-xs font-semibold text-muted-foreground">{name}</h3>
                  <div className="grid gap-2 sm:grid-cols-2">
                    {presets.map((preset) => (
                      <button key={preset.key} type="button" data-testid={`preset-${preset.key}`} onClick={() => onPick(preset)}
                        className="rounded-lg border border-border-strong bg-surface p-3 text-left hover:border-accent hover:bg-surface-elevated focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none">
                        <span className="flex items-start justify-between gap-2">
                          <span className="text-sm font-semibold text-foreground">{ko ? preset.labelKo : preset.labelEn}</span>
                          <Badge label={preset.currency === "KRW" ? (ko ? "한국" : "KR") : (ko ? "미국" : "US")} />
                        </span>
                        <span className="mt-1 block text-xs text-muted-foreground">{ko ? preset.summaryKo : preset.summaryEn}</span>
                      </button>
                    ))}
                  </div>
                </section>
              ))}
            </div>
          </LayoutContent>
        }
      />
    </Dialog>
  );
}
