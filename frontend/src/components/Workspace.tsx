"use client";

import { AppShell } from "@astryxdesign/core/AppShell";
import { Layout } from "@astryxdesign/core/Layout";
import { SideNav, SideNavItem } from "@astryxdesign/core/SideNav";
import { TopNav } from "@astryxdesign/core/TopNav";
import { ChartNoAxesCombined, LayoutDashboard, Palette, Workflow } from "lucide-react";
import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";

import { KillSwitchControl } from "@/components/KillSwitchControl";
import { TradingModeBadge } from "@/components/TradingModeBadge";
import { ThemeControls } from "@/components/ui";
import { useI18n } from "@/design-system/i18n";
import type { SignalLoomApiClient } from "@/lib/api";
import type { SystemStatus } from "@/lib/schemas";

export function useTradingStatus(
  client: SignalLoomApiClient,
  interval = 15_000,
  refreshData?: (signal: AbortSignal) => Promise<void>,
) {
  const [status, setStatus] = useState<SystemStatus | null>(null);
  const [refreshing, setRefreshing] = useState(false);
  const [unverified, setUnverified] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const requestSeqRef = useRef(0);
  const abortRef = useRef<AbortController | null>(null);
  const mutating = useRef(false);
  const lastConfirmed = useRef<number>(0);

  const invalidate = useCallback(() => {
    requestSeqRef.current++;
    abortRef.current?.abort();
  }, []);

  const refreshAll = useCallback(async () => {
    if (mutating.current) return;
    invalidate();
    const sequence = requestSeqRef.current;
    const controller = new AbortController();
    abortRef.current = controller;
    setRefreshing(true);
    const data = refreshData?.(controller.signal);
    try {
      const next = await client.getSystemStatus(controller.signal);
      if (sequence !== requestSeqRef.current) return;
      const timestamp = Date.parse(next.kill_switch.updated_at_utc);
      if (timestamp < lastConfirmed.current) return;
      lastConfirmed.current = timestamp;
      setStatus(next);
      setUnverified(false);
      setError(null);
    } catch (failure) {
      if (sequence !== requestSeqRef.current) return;
      setStatus(null);
      setUnverified(true);
      setError(String(failure));
    } finally {
      await data;
      if (sequence === requestSeqRef.current) setRefreshing(false);
    }
  }, [client, invalidate, refreshData]);

  useEffect(() => {
    void refreshAll();
    const timer = interval > 0 ? window.setInterval(refreshAll, interval) : undefined;
    return () => {
      window.clearInterval(timer);
      invalidate();
    };
  }, [interval, invalidate, refreshAll]);

  async function toggle(active: boolean, reason: string) {
    mutating.current = true;
    invalidate();
    setRefreshing(false);
    setUnverified(true);
    try {
      const confirmed = await client.setKillSwitch(active, reason);
      lastConfirmed.current = Date.parse(confirmed.updated_at_utc);
      setStatus((previous) => previous && { ...previous, kill_switch: confirmed });
      setUnverified(false);
    } finally {
      mutating.current = false;
    }
  }

  const blocked = unverified || status?.kill_switch.active !== false;
  return { status, refreshing, refreshAll, toggle, blocked, error, unverified };
}

interface WorkspaceProps {
  page: "/" | "/studio" | "/design-system";
  safety: ReturnType<typeof useTradingStatus>;
  children: ReactNode;
}

export function Workspace({ page, safety, children }: WorkspaceProps) {
  const { messages: { header, workspace } } = useI18n();
  const links = [
    { href: "/", icon: <LayoutDashboard size={19} />, label: workspace.dashboard },
    { href: "/studio", icon: <Workflow size={19} />, label: header.studioLink },
    { href: "/design-system", icon: <Palette size={19} />, label: header.designSystemLink },
  ];

  return (
    <AppShell
      variant="surface"
      topNav={
        <TopNav
          label={workspace.nav}
          heading={
            <div className="flex items-center gap-2 text-lg font-bold tracking-tight">
              <ChartNoAxesCombined size={25} className="text-accent" />
              <span className="hidden md:inline">SignalLoom</span>
            </div>
          }
          endContent={<ThemeControls />}
        />
      }
      sideNav={
        <SideNav collapsible={{ defaultIsCollapsed: page === "/studio", buttonLabel: workspace.navToggle }}>
          {links.map(({ href, label, icon }) => (
            <SideNavItem key={href} href={href} label={label} icon={icon} isSelected={page === href} />
          ))}
        </SideNav>
      }
    >
      <Layout
        height="auto"
        content={
          <div className="sl-workspace">
            <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-border bg-surface px-3 py-2">
              <TradingModeBadge mode={safety.status?.trading_mode ?? null} />
              <KillSwitchControl
                state={safety.status?.kill_switch ?? null}
                unverified={safety.unverified}
                onToggle={safety.toggle}
              />
            </div>
            {children}
          </div>
        }
      />
    </AppShell>
  );
}
