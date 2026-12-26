"use client";

import { useState } from "react";

import { FamousHoldings } from "@/components/discover/FamousHoldings";
import { InsiderFilings } from "@/components/discover/InsiderFilings";
import { TabStrip } from "@/components/frame/TabStrip";
import { useCopy } from "@/design-system/i18n";

const SOURCES = ["13f", "us", "kr"] as const;
export type PeopleSource = (typeof SOURCES)[number];

export function PeopleTab({ initialSource, onSource }: { initialSource: PeopleSource; onSource: (source: PeopleSource) => void }) {
  const t = useCopy();
  const [source, setSource] = useState<PeopleSource>(initialSource);
  const labels: Record<PeopleSource, string> = {
    "13f": t("유명 투자자 보유 종목", "Famous investors"), us: t("미국 임원 매수", "US insiders"), kr: t("국내 대량보유·임원", "Korean filings"),
  };
  return (
    <div className="sl-screen">
      <section aria-label={labels[source]} className="min-w-0 rounded-lg border border-border bg-surface">
        <div className="flex h-9 items-stretch border-b border-border px-1">
          <TabStrip idPrefix="people" label={t("자료", "Source")} tabs={SOURCES.map((id) => ({ id, label: labels[id] }))} active={source}
            onSelect={(next) => { setSource(next); onSource(next); }} />
        </div>
        <div role="tabpanel" id={`people-panel-${source}`} aria-labelledby={`people-tab-${source}`} className="@container">
          {source === "13f" ? <FamousHoldings /> : <InsiderFilings key={source} country={source} />}
        </div>
      </section>
    </div>
  );
}
