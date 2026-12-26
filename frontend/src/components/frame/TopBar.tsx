"use client";

import { ChartNoAxesCombined, Keyboard, PanelRight, Search, TriangleAlert, X } from "lucide-react";
import Link from "next/link";
import { useState } from "react";

import { HaltControl } from "@/components/frame/HaltControl";
import { MarketHours } from "@/components/frame/MarketHours";
import { SymbolSearch } from "@/components/frame/SymbolSearch";
import { useTrading } from "@/components/frame/trading";
import { useWorkbench } from "@/components/frame/workbench";
import { RiskShieldPill } from "@/components/risk/RiskShieldPill";
import { NightGuardPill } from "@/components/sleep/NightGuardPill";
import { Badge, Button } from "@/components/ui";
import { useCopy, useI18n } from "@/design-system/i18n";

function BrokerState() {
  const { account, safety } = useTrading();
  const { locale } = useI18n();
  const t = useCopy();
  const broker = safety.broker?.toUpperCase() ?? t("증권사", "Broker");
  const failed = account.kind === "error" || account.kind === "stale";
  const detail = failed ? account.error
    : account.kind === "ready" ? `${t("계좌를 읽은 시각", "Account read at")} ${new Date(account.loadedAt).toLocaleTimeString(locale)}` : undefined;
  return (
    <span className={`sl-top-item sl-top-optional ${failed ? "text-warning-text" : ""}`} title={detail} data-testid="broker-state">
      {failed && <TriangleAlert size={13} aria-hidden />}
      {broker} {failed ? t("응답 없음", "no answer") : account.kind === "ready" ? t("계좌 연결됨", "account connected") : t("확인 중", "checking")}
    </span>
  );
}

/** Mode and halt come first in every layout. Nothing here depends on the screen below it. */
export function TopBar({ onHelp }: { onHelp?: () => void }) {
  const { safety } = useTrading();
  const { pane, togglePane, openChart, phone } = useWorkbench();
  const { messages } = useI18n();
  const t = useCopy();
  const [searching, setSearching] = useState(false);
  const mode = safety.mode ?? "connecting";
  const search = (
    <SymbolSearch global label={t("종목 검색", "Search symbols")} placeholder={t("종목 검색", "Search symbols")} autoFocus={phone}
      onSelect={(symbol) => { setSearching(false); openChart(symbol); }} />
  );

  return (
    <header className="sl-topbar" data-crowded={safety.halt.kind === "unknown"}>
      <Link href="/" aria-label="SignalLoom" className="sl-topbar-mark"><ChartNoAxesCombined size={20} aria-hidden /></Link>
      {phone ? searching && (
        // Takes the place of the badge, never of the halt button.
        <div className="flex min-w-0 flex-1 items-center gap-1">
          {search}
          <Button variant="ghost" className="px-2" aria-label={t("검색 닫기", "Close search")} onClick={() => setSearching(false)}><X size={18} aria-hidden /></Button>
        </div>
      ) : <div className="w-60 shrink">{search}</div>}
      <span data-testid="trading-mode-badge" className="shrink-0" hidden={phone && searching}>
        <Badge tone={mode === "live" ? "live" : "neutral"} className="h-6 px-2">{safety.mode === null && safety.error ? t("매매 모드 확인 안 됨", "Mode unknown") : messages.tradingMode[mode]}</Badge>
      </span>
      <div className="sl-topbar-states">
        <MarketHours />
        <BrokerState />
        <RiskShieldPill />
        <NightGuardPill />
      </div>
      <div className="ml-auto flex shrink-0 items-center gap-2">
        {phone && !searching && (
          <Button variant="ghost" className="px-2" aria-label={t("종목 검색", "Search symbols")} onClick={() => setSearching(true)}><Search size={18} aria-hidden /></Button>
        )}
        <HaltControl short={phone} buttonOnly={phone && searching} />
        {!phone && onHelp && (
          <Button variant="ghost" className="w-8 px-0" aria-label={t("단축키 보기 (?)", "Keyboard shortcuts (?)")} title={t("단축키 ?", "Shortcuts ?")} onClick={onHelp}><Keyboard size={17} aria-hidden /></Button>
        )}
        {!phone && (
          <Button variant="ghost" className="w-8 px-0" aria-pressed={pane.open} aria-keyshortcuts="Meta+. Control+."
            aria-label={pane.open ? t("오른쪽 패널 닫기 (⌘.)", "Close side panel (⌘.)") : t("오른쪽 패널 열기 (⌘.)", "Open side panel (⌘.)")}
            title={t("오른쪽 패널 ⌘.", "Side panel ⌘.")} data-testid="toggle-pane" onClick={togglePane}>
            <PanelRight size={17} aria-hidden />
          </Button>
        )}
      </div>
    </header>
  );
}
