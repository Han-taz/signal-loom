"use client";

import { usePathname, useRouter } from "next/navigation";
import {
  createContext, useCallback, useContext, useEffect, useLayoutEffect, useMemo, useState, useSyncExternalStore,
  type ReactNode,
} from "react";
import { z } from "zod";

import { mayLeave } from "@/components/strategy/use-workflow-document";
import type { AgentSelection } from "@/lib/agent-schemas";
import { SymbolSchema, type OrderSide, type SymbolId } from "@/lib/schemas";
import { symbolKey } from "@/lib/symbols";
import { readPref, writePref } from "@/lib/viewer-prefs";

export const PANE_TABS = ["order", "watch", "ai"] as const;
export type PaneTab = (typeof PANE_TABS)[number];
export const DOCK_TABS = ["positions", "orders", "fills", "decisions"] as const;
export type DockTab = (typeof DOCK_TABS)[number];

export const PANE_WIDTH = { min: 320, max: 520, initial: 340 } as const;
export const DOCK_HEIGHT = { min: 160, max: 560, initial: 260 } as const;

const PANE_DEFAULT_OPEN = "(min-width: 1280px)";
/** On a lower window an open dock pushes the first numbers of a screen below the fold. */
const DOCK_DEFAULT_OPEN = "(min-height: 860px)";
export const PHONE = "(max-width: 759px)";

/** What another part of the app asks the ticket to show. The user still presses the button. */
export interface TicketRequest {
  symbol: SymbolId;
  name?: string;
  side?: OrderSide;
  quantity?: string;
  orderKind?: "limit" | "market";
  limitPrice?: string;
  priceAsOf?: string | null;
  /** Written to the order record. Defaults to the manual desk. */
  strategyId?: string;
  rationale?: string;
}

/** What another part of the app wants to ask about. */
export interface AgentRequest {
  prompt?: string;
  selection?: AgentSelection;
}

const FrameSizesSchema = z.object({
  /** null follows the window width until the viewer chooses. */
  paneOpen: z.boolean().nullable(),
  paneTab: z.enum(PANE_TABS),
  paneWidth: z.number().min(PANE_WIDTH.min).max(PANE_WIDTH.max),
  /** null follows the window height until the viewer chooses. */
  dockOpen: z.boolean().nullable(),
  dockTab: z.enum(DOCK_TABS),
  dockHeight: z.number().min(DOCK_HEIGHT.min).max(DOCK_HEIGHT.max),
});
type FrameSizes = z.infer<typeof FrameSizesSchema>;

const INITIAL: FrameSizes = {
  paneOpen: null, paneTab: "order", paneWidth: PANE_WIDTH.initial,
  dockOpen: null, dockTab: "positions", dockHeight: DOCK_HEIGHT.initial,
};

export interface Workbench {
  phone: boolean;
  pane: { open: boolean; tab: PaneTab; width: number };
  dock: { open: boolean; tab: DockTab; height: number };
  showPane: (tab?: PaneTab) => void;
  togglePane: () => void;
  closePane: () => void;
  resizePane: (width: number) => void;
  showDock: (tab?: DockTab) => void;
  toggleDock: () => void;
  closeDock: () => void;
  resizeDock: (height: number) => void;
  /** Holds the dock at its 32 px bar while a screen is mounted, without changing the preference. */
  setDockHeld: (held: boolean) => void;
  /** The symbol the ticket, the chart and the watch detail follow. */
  symbol: SymbolId;
  setSymbol: (symbol: SymbolId) => void;
  /** Goes to the chart screen for a symbol. */
  openChart: (symbol: SymbolId) => void;
  ticket: { revision: number; request: TicketRequest };
  openTicket: (request: TicketRequest) => void;
  /** Order row to highlight, set by a chart marker. */
  focusedOrder: string | null;
  focusOrder: (key: string | null) => void;
  /** Opens the AI pane on an object. The question waits in the input until the user sends it. */
  askAgent: (request: AgentRequest) => void;
  agentRequest: { revision: number; request: AgentRequest };
}

const WorkbenchContext = createContext<Workbench | null>(null);

export function useWorkbench(): Workbench {
  const value = useContext(WorkbenchContext);
  if (!value) throw new Error("useWorkbench must be used inside WorkbenchProvider");
  return value;
}

export function useMediaQuery(query: string, serverValue: boolean): boolean {
  const subscribe = useCallback((notify: () => void) => {
    const media = window.matchMedia?.(query);
    media?.addEventListener("change", notify);
    return () => media?.removeEventListener("change", notify);
  }, [query]);
  return useSyncExternalStore(subscribe, () => window.matchMedia?.(query).matches ?? serverValue, () => serverValue);
}

const DEFAULT_SYMBOL: SymbolId = { exchange: "KRX", ticker: "005930" };

export function WorkbenchProvider({ children }: { children: ReactNode }) {
  const router = useRouter();
  const pathname = usePathname();
  const phone = useMediaQuery(PHONE, false);
  const tall = useMediaQuery(DOCK_DEFAULT_OPEN, true);
  const wide = useMediaQuery(PANE_DEFAULT_OPEN, true);
  const [sizes, setSizes] = useState<FrameSizes>(INITIAL);
  // Phone sheets cover the screen, so they always start closed and are never remembered.
  const [sheet, setSheet] = useState<"pane" | "dock" | null>(null);
  const [dockHeld, setDockHeld] = useState(false);
  const [dockForced, setDockForced] = useState(false);
  const [symbol, setSymbolState] = useState<SymbolId>(DEFAULT_SYMBOL);
  const [ticket, setTicket] = useState<Workbench["ticket"]>({ revision: 0, request: { symbol: DEFAULT_SYMBOL } });
  const [focusedOrder, focusOrder] = useState<string | null>(null);
  const [agentRequest, setAgentRequest] = useState<Workbench["agentRequest"]>({ revision: 0, request: {} });

  useLayoutEffect(() => {
    const saved = readPref("frame", FrameSizesSchema);
    if (saved) setSizes(saved);
    const lastSymbol = readPref("symbol", SymbolSchema);
    if (lastSymbol) {
      setSymbolState(lastSymbol);
      setTicket((current) => current.revision === 0 ? { revision: 0, request: { symbol: lastSymbol } } : current);
    }
  }, []);

  useEffect(() => {
    setSheet(null);
    setDockForced(false);
  }, [pathname]);

  const change = useCallback((patch: Partial<FrameSizes>) => {
    setSizes((current) => {
      const next = { ...current, ...patch };
      writePref("frame", next);
      return next;
    });
  }, []);

  const paneOpen = phone ? sheet === "pane" : (sizes.paneOpen ?? wide);
  const dockOpen = phone ? sheet === "dock" : dockHeld ? dockForced : (sizes.dockOpen ?? tall);

  const showPane = useCallback((tab?: PaneTab) => {
    if (phone) setSheet("pane");
    change({ ...(tab ? { paneTab: tab } : {}), ...(phone ? {} : { paneOpen: true }) });
  }, [change, phone]);
  const closePane = useCallback(() => {
    if (phone) setSheet(null);
    else change({ paneOpen: false });
  }, [change, phone]);
  const showDock = useCallback((tab?: DockTab) => {
    if (tab) change({ dockTab: tab });
    if (phone) setSheet("dock");
    else if (dockHeld) setDockForced(true);
    else change({ dockOpen: true });
  }, [change, dockHeld, phone]);
  const closeDock = useCallback(() => {
    if (phone) setSheet(null);
    else if (dockHeld) setDockForced(false);
    else change({ dockOpen: false });
  }, [change, dockHeld, phone]);

  const setSymbol = useCallback((next: SymbolId) => {
    setSymbolState((current) => symbolKey(current) === symbolKey(next) ? current : next);
    writePref("symbol", next);
  }, []);
  const openTicket = useCallback((request: TicketRequest) => {
    setSymbol(request.symbol);
    setTicket((current) => ({ revision: current.revision + 1, request }));
    showPane("order");
  }, [setSymbol, showPane]);
  const openChart = useCallback((next: SymbolId) => {
    if (!window.location.pathname.startsWith("/chart") && !mayLeave()) return;
    setSymbol(next);
    router.push(`/chart?symbol=${encodeURIComponent(symbolKey(next))}`);
  }, [router, setSymbol]);

  const askAgent = useCallback((request: AgentRequest) => {
    setAgentRequest((current) => ({ revision: current.revision + 1, request }));
    showPane("ai");
  }, [showPane]);

  const value = useMemo<Workbench>(() => ({
    phone,
    pane: { open: paneOpen, tab: sizes.paneTab, width: sizes.paneWidth },
    dock: { open: dockOpen, tab: sizes.dockTab, height: sizes.dockHeight },
    showPane,
    togglePane: () => (paneOpen ? closePane() : showPane()),
    closePane,
    resizePane: (width) => change({ paneWidth: Math.min(PANE_WIDTH.max, Math.max(PANE_WIDTH.min, width)) }),
    showDock,
    toggleDock: () => (dockOpen ? closeDock() : showDock()),
    closeDock,
    resizeDock: (height) => change({ dockHeight: Math.min(DOCK_HEIGHT.max, Math.max(DOCK_HEIGHT.min, height)) }),
    setDockHeld,
    symbol,
    setSymbol,
    openChart,
    ticket,
    openTicket,
    focusedOrder,
    focusOrder,
    askAgent,
    agentRequest,
  }), [
    agentRequest, askAgent, change, closeDock, closePane, dockOpen, focusedOrder, openChart, openTicket, paneOpen, phone,
    setSymbol, showDock, showPane, sizes, symbol, ticket,
  ]);
  return <WorkbenchContext.Provider value={value}>{children}</WorkbenchContext.Provider>;
}
