"use client";

import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";

import { TabbedScreen } from "@/components/frame/TabbedScreen";
import { useTrading } from "@/components/frame/trading";
import { AIProvidersPanel } from "@/components/settings/AIProvidersPanel";
import { AlertsTab } from "@/components/settings/AlertsTab";
import { LimitsTab } from "@/components/settings/LimitsTab";
import { NightTab } from "@/components/settings/NightTab";
import { Panel } from "@/components/settings/Panel";
import { RiskCheckTab } from "@/components/settings/RiskCheckTab";
import { SETTINGS_TABS, type SettingsTab } from "@/components/settings/settings-tabs";
import { WebSearchPanel } from "@/components/settings/WebSearchPanel";
import { ThemeControls } from "@/components/ui";
import { useCopy } from "@/design-system/i18n";

/** 설정. One tab at a time, so a table never competes with the settings around it. */
export function SettingsScreen({ initialTab }: { initialTab: SettingsTab }) {
  const { client } = useTrading();
  const t = useCopy();
  const router = useRouter();
  const [tab, setTab] = useState<SettingsTab>(initialTab);
  // The risk and night guard links in the top bar change the address while this screen is open,
  // so the address has to go through the router for `initialTab` to follow both.
  useEffect(() => setTab(initialTab), [initialTab]);
  const labels: Record<SettingsTab, string> = {
    limits: t("위험 한도", "Limits"), risk: t("위험 점검", "Risk check"), night: t("야간 보호", "Night guard"),
    alerts: t("알림", "Alerts"), ai: t("AI 연결", "AI"), display: t("화면", "Display"),
  };
  return (
    <TabbedScreen title={t("설정", "Settings")} idPrefix="settings" tabsLabel={t("설정 항목", "Settings sections")} tabs={SETTINGS_TABS.map((id) => ({ id, label: labels[id] }))} active={tab} onSelect={(next) => {
      setTab(next);
      router.replace(`/settings?tab=${next}`, { scroll: false });
    }}>
      <div className="mx-auto max-w-[1400px] p-4">
        {tab === "limits" && <LimitsTab />}
        {tab === "risk" && <RiskCheckTab />}
        {tab === "night" && <NightTab />}
        {tab === "alerts" && <AlertsTab />}
        {tab === "ai" && <div className="space-y-4"><AIProvidersPanel client={client} /><WebSearchPanel /></div>}
        {tab === "display" && <DisplayTab />}
      </div>
    </TabbedScreen>
  );
}

function DisplayTab() {
  const t = useCopy();
  return (
    <div className="space-y-4">
      <Panel title={t("화면", "Display")} hint={t("이 브라우저에만 저장됩니다", "Kept in this browser only")}><div className="p-3"><ThemeControls /></div></Panel>
      <Panel title={t("오픈소스 고지", "Open-source notices")}>
        <div className="space-y-1 p-3 text-xs text-muted-foreground">
          <p>TradingView Lightweight Charts™ · Copyright (с) 2025 TradingView, Inc. ·{" "}
            <a className="underline" href="https://www.tradingview.com/" target="_blank" rel="noreferrer">https://www.tradingview.com/</a> · Apache License 2.0</p>
          <p>Pretendard · Copyright (c) 2021 Kil Hyung-jin · SIL Open Font License 1.1</p>
          <a className="underline" href="/third-party-notices.txt" target="_blank" rel="noreferrer">{t("전문 보기", "Full text")}</a>
        </div>
      </Panel>
    </div>
  );
}
