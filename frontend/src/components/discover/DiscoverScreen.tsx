"use client";

import { useState } from "react";

import { PeopleTab, type PeopleSource } from "@/components/discover/PeopleTab";
import { RankTab } from "@/components/discover/RankTab";
import { SignalsTab } from "@/components/discover/SignalsTab";
import { TabbedScreen } from "@/components/frame/TabbedScreen";
import { useCopy } from "@/design-system/i18n";

const TABS = ["signals", "rank", "people"] as const;
export type DiscoverTab = (typeof TABS)[number];

interface DiscoverScreenProps { initialTab: DiscoverTab; initialSource: PeopleSource }

/** 발굴. Each tab is one way to find a symbol. A new way is one more entry in `TABS`. */
export function DiscoverScreen({ initialTab, initialSource }: DiscoverScreenProps) {
  const t = useCopy();
  const [tab, setTab] = useState<DiscoverTab>(initialTab);
  const labels: Record<DiscoverTab, string> = { signals: t("조건 검색", "Signals"), rank: t("순위 매기기", "Rank"), people: t("유명인·내부자", "Investors and insiders") };
  const remember = (query: string) => window.history.replaceState(null, "", `/discover${query}`);
  return (
    <TabbedScreen title={t("발굴", "Discover")} idPrefix="discover" tabsLabel={t("발굴 방법", "Ways to find ideas")} tabs={TABS.map((id) => ({ id, label: labels[id] }))} active={tab} onSelect={(next) => {
      setTab(next);
      remember(next === "signals" ? "" : `?tab=${next}`);
    }}>
      {tab === "signals" && <SignalsTab />}
      {tab === "rank" && <RankTab />}
      {tab === "people" && <PeopleTab initialSource={initialSource} onSource={(source) => remember(`?tab=people&source=${source}`)} />}
    </TabbedScreen>
  );
}
