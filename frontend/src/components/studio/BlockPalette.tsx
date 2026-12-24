"use client";

import { Dialog, DialogHeader } from "@astryxdesign/core/Dialog";
import { Layout, LayoutContent } from "@astryxdesign/core/Layout";
import { Search } from "lucide-react";
import { useState } from "react";

import { Input } from "@/components/ui";
import { useI18n } from "@/design-system/i18n";
import { localized, searchBlocks, type Block } from "@/lib/workflow-blocks";
import { NodeCategorySchema } from "@/lib/workflow-schemas";

interface BlockPaletteProps {
  /** Every block that can be picked here. */
  blocks: readonly Block[];
  /** The block the pick will follow, when opened from a node's "+". */
  after: string | null;
  onPick: (type: string) => void;
  onClose: () => void;
}

/** Mount it to open it. A fresh mount starts with an empty search. */
export function BlockPalette({ blocks, after, onPick, onClose }: BlockPaletteProps) {
  const { locale, messages: { studio } } = useI18n();
  const ko = locale === "ko";
  const [query, setQuery] = useState("");
  const found = searchBlocks(blocks, query);
  const title = after ? `${studio.blocks.addAfter} · ${after}` : studio.blocks.add;
  const onOpenChange = (open: boolean) => { if (!open) onClose(); };

  return (
    <Dialog isOpen onOpenChange={onOpenChange} width={620} aria-label={title}>
      <Layout
        header={<DialogHeader title={title} onOpenChange={onOpenChange} />}
        content={
          <LayoutContent>
            <form className="space-y-4" data-testid="block-palette"
              onSubmit={(event) => {
                event.preventDefault();
                if (query.trim() && found[0]) onPick(found[0].type);
              }}>
              <div className="relative">
                <Search size={16} aria-hidden className="pointer-events-none absolute top-1/2 left-3 -translate-y-1/2 text-muted-foreground" />
                <Input type="search" autoFocus className="pl-9" aria-label={studio.blocks.search}
                  placeholder={studio.blocks.search} value={query} onChange={({ target }) => setQuery(target.value)} />
              </div>
              {after && <p className="text-xs text-muted-foreground">{studio.blocks.nextHint}</p>}
              {!found.length && <p role="status" className="text-sm text-muted-foreground">{studio.blocks.noMatch}</p>}
              {NodeCategorySchema.options.map((category) => {
                const group = found.filter((block) => block.category === category);
                return group.length > 0 && (
                  <section key={category} aria-label={studio.categories[category]}>
                    <h3 className="mb-1.5 text-xs font-semibold text-muted-foreground">{studio.categories[category]}</h3>
                    <div className="grid gap-2 sm:grid-cols-2">
                      {group.map((block) => (
                        <button key={block.type} type="button" data-testid={`block-${block.type}`}
                          onClick={() => onPick(block.type)}
                          className="rounded-lg border border-border-strong bg-surface p-3 text-left hover:border-accent hover:bg-surface-elevated focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none">
                          <span className="block text-sm font-semibold text-foreground">{localized(block.label, ko)}</span>
                          <span className="mt-0.5 block text-xs text-muted-foreground">{localized(block.description, ko)}</span>
                        </button>
                      ))}
                    </div>
                  </section>
                );
              })}
            </form>
          </LayoutContent>
        }
      />
    </Dialog>
  );
}
