"use client";

import { ListOrdered, ShoppingCart } from "lucide-react";
import { usePathname, useRouter } from "next/navigation";
import { useCallback, useEffect, useState, type CSSProperties, type ReactNode } from "react";

import { ErrorBoundary } from "@/components/ErrorBoundary";
import { Dock } from "@/components/frame/Dock";
import { NavRail } from "@/components/frame/NavRail";
import { ResizeHandle } from "@/components/frame/ResizeHandle";
import { RightPane } from "@/components/frame/RightPane";
import { ShortcutHelp } from "@/components/frame/ShortcutHelp";
import { TopBar } from "@/components/frame/TopBar";
import { useTrading } from "@/components/frame/trading";
import { DOCK_HEIGHT, PANE_WIDTH, useWorkbench } from "@/components/frame/workbench";
import { mayLeave } from "@/components/strategy/use-workflow-document";
import { Button } from "@/components/ui";
import { useCopy } from "@/design-system/i18n";

const SCREENS = ["/", "/chart", "/strategies", "/discover", "/settings"];

/** A dialog or a field gets plain letters itself. */
const takesLetters = (target: EventTarget | null) => target instanceof HTMLElement
  && (target.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(target.tagName) || target.closest('[role="alertdialog"], dialog') !== null);

function useFrameShortcuts(openHelp: () => void) {
  const { togglePane, toggleDock, askAgent, pane, closePane, openTicket, symbol } = useWorkbench();
  const router = useRouter();
  useEffect(() => {
    function onPlainKey(event: KeyboardEvent) {
      if (event.defaultPrevented || event.isComposing || event.metaKey || event.ctrlKey || event.altKey || takesLetters(event.target)) return;
      // `code` also works while the Korean keyboard is on.
      const screen = /^Digit([1-5])$/.exec(event.code)?.[1];
      if (event.key === "?") openHelp();
      else if (event.shiftKey) return;
      else if (event.code === "KeyB" || event.code === "KeyS") openTicket({ symbol, side: event.code === "KeyB" ? "buy" : "sell" });
      else if (screen) { if (mayLeave()) router.push(SCREENS[Number(screen) - 1]!); }
      else return;
      event.preventDefault();
    }
    window.addEventListener("keydown", onPlainKey);
    return () => window.removeEventListener("keydown", onPlainKey);
  }, [openHelp, openTicket, router, symbol]);
  useEffect(() => {
    function onKey(event: KeyboardEvent) {
      if (!(event.metaKey || event.ctrlKey) || event.altKey || event.shiftKey) return;
      const key = event.key.toLowerCase();
      if (key === ".") togglePane();
      else if (key === "j") toggleDock();
      else if (key === "k") {
        if (pane.open && pane.tab === "ai") closePane();
        else askAgent({});
      } else return;
      event.preventDefault();
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [askAgent, closePane, pane, toggleDock, togglePane]);
}

/**
 * Top bar, nav, work area, right pane and bottom dock. The pane and the dock take their own grid
 * cells, so they never cover the work area. Each region has its own error boundary.
 */
export function AppFrame({ children }: { children: ReactNode }) {
  const pathname = usePathname();
  const { safety } = useTrading();
  const { pane, dock, phone, resizePane, resizeDock, showPane, showDock, openTicket, symbol } = useWorkbench();
  const t = useCopy();
  const [help, setHelp] = useState(false);
  const openHelp = useCallback(() => setHelp(true), []);
  useFrameShortcuts(openHelp);
  // A phone sheet covers the screen, so what is under it must not take focus or taps.
  const covered = phone && (pane.open || dock.open);
  const sizes: CSSProperties & Record<`--${string}`, string> = {
    "--sl-pane": `${pane.width}px`,
    "--sl-dock": `${dock.height}px`,
  };
  return (
    <div className="sl-frame" data-mode={safety.mode ?? undefined} data-pane={pane.open ? "open" : "closed"} data-dock={dock.open ? "open" : "closed"} style={sizes}>
      <a href="#work" className="sl-skip">{t("본문으로 건너뛰기", "Skip to content")}</a>
      <button type="button" className="sl-skip" onClick={() => openTicket({ symbol })}>{t("주문서로 건너뛰기", "Skip to the order ticket")}</button>
      {!phone && <button type="button" className="sl-skip" onClick={() => { showDock(); window.setTimeout(() => document.getElementById(`dock-tab-${dock.tab}`)?.focus()); }}>{t("계좌와 기록으로 건너뛰기", "Skip to account and records")}</button>}
      <TopBar onHelp={openHelp} />
      {help && <ShortcutHelp onClose={() => setHelp(false)} />}
      <div inert={covered} className="contents"><NavRail /></div>
      <main id="work" tabIndex={-1} inert={covered} className="sl-work">
        <ErrorBoundary resetKey={pathname}>{children}</ErrorBoundary>
      </main>
      {!phone && dock.open && (
        <ResizeHandle orientation="horizontal" label={t("아래 패널 높이", "Bottom panel height")} value={dock.height} {...DOCK_HEIGHT} onChange={resizeDock} />
      )}
      {(!phone || dock.open) && <ErrorBoundary><Dock /></ErrorBoundary>}
      {!phone && pane.open && (
        <ResizeHandle orientation="vertical" label={t("오른쪽 패널 너비", "Side panel width")} value={pane.width} {...PANE_WIDTH} onChange={resizePane} />
      )}
      <ErrorBoundary><RightPane /></ErrorBoundary>
      {phone && !pane.open && !dock.open && (
        <div className="sl-phone-actions">
          <Button variant="outline" onClick={() => showDock()}><ListOrdered size={16} aria-hidden />{t("계좌·주문", "Account")}</Button>
          <Button onClick={() => showPane("order")}><ShoppingCart size={16} aria-hidden />{t("주문서", "Ticket")}</Button>
          <Button variant="outline" onClick={() => showPane("ai")}>AI</Button>
        </div>
      )}
    </div>
  );
}
