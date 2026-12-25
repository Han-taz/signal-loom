"use client";

import { AppShell } from "@astryxdesign/core/AppShell";
import { Layout } from "@astryxdesign/core/Layout";
import { SideNav, SideNavItem } from "@astryxdesign/core/SideNav";
import { TopNav } from "@astryxdesign/core/TopNav";
import { ChartNoAxesCombined, LayoutDashboard, Users, Workflow } from "lucide-react";
import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";

import { CopilotDrawerButton } from "@/components/copilot/CopilotDrawerButton";
import { ErrorBoundary } from "@/components/ErrorBoundary";
import { KillSwitchControl } from "@/components/KillSwitchControl";
import { RiskShieldPill } from "@/components/risk/RiskShieldPill";
import { AIProvidersButton } from "@/components/settings/AIProvidersModal";
import { SleepModeControl } from "@/components/sleep/SleepModeControl";
import { TradingModeBadge } from "@/components/TradingModeBadge";
import { ThemeControls } from "@/components/ui";
import { useI18n } from "@/design-system/i18n";
import type { SignalLoomApiClient } from "@/lib/api";
import type { SystemStatus } from "@/lib/schemas";

const STATUS_TTL_MS = 45_000;
const KILL_SWITCH_TIMEOUT_MS = 8_000;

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
  const lastVerifiedMonoRef = useRef<number>(0);

  const invalidate = useCallback(() => {
    requestSeqRef.current++;
    abortRef.current?.abort();
  }, []);

  const poll = useCallback(async (includeData: boolean) => {
    if (mutating.current) return null;
    invalidate();
    const sequence = requestSeqRef.current;
    const controller = new AbortController();
    abortRef.current = controller;
    setRefreshing(true);
    const data = includeData ? refreshData?.(controller.signal) : undefined;
    try {
      const next = await client.getSystemStatus(controller.signal);
      if (sequence !== requestSeqRef.current) return null;
      const timestamp = Date.parse(next.kill_switch.updated_at_utc);
      if (timestamp < lastConfirmed.current) {
        setUnverified(true);
        return null;
      }
      lastConfirmed.current = timestamp;
      lastVerifiedMonoRef.current = Date.now();
      setStatus(next);
      setUnverified(false);
      setError(null);
      return next;
    } catch (failure) {
      if (sequence !== requestSeqRef.current) return null;
      setStatus(null);
      setUnverified(true);
      setError(String(failure));
      return null;
    } finally {
      await data;
      if (sequence === requestSeqRef.current) setRefreshing(false);
    }
  }, [client, invalidate, refreshData]);

  const refreshAll = useCallback(async () => { await poll(true); }, [poll]);

  useEffect(() => {
    let active = true;
    let nextTimer: number | undefined;
    // Sequential polling: schedule next poll only after current finishes so slow responses are not abort-looped (P0-13)
    async function runLoop() {
      await refreshAll();
      if (!active || interval <= 0) return;
      nextTimer = window.setTimeout(() => {
        void runLoop();
      }, interval);
    }
    void runLoop();

    // TTL expiry watchdog: automatically revert to unverified if no fresh status arrived within TTL (P0-13)
    const ttlMs = interval > 0 ? Math.max(STATUS_TTL_MS, interval * 3) : 0;
    const ttlWatchdog =
      ttlMs > 0
        ? window.setInterval(() => {
            if (lastVerifiedMonoRef.current > 0 && Date.now() - lastVerifiedMonoRef.current > ttlMs) {
              setUnverified(true);
            }
          }, Math.min(5_000, Math.max(1_000, Math.floor(ttlMs / 3))))
        : undefined;

    return () => {
      active = false;
      if (nextTimer !== undefined) window.clearTimeout(nextTimer);
      if (ttlWatchdog !== undefined) window.clearInterval(ttlWatchdog);
      invalidate();
    };
  }, [interval, invalidate, refreshAll]);

  async function toggle(active: boolean, reason: string) {
    // Disarming (resuming trading) requires verified status first (P1-18)
    if (!active && unverified) {
      throw new Error("상태 확인이 만료되어 긴급 정지를 해제할 수 없습니다. 새로고침 후 다시 시도하세요.");
    }
    mutating.current = true;
    invalidate();
    setRefreshing(false);
    setUnverified(true);
    const controller = new AbortController();
    const timeoutId = window.setTimeout(() => controller.abort(), KILL_SWITCH_TIMEOUT_MS);
    try {
      const confirmed = await client.setKillSwitch(active, reason, controller.signal);
      lastConfirmed.current = Date.parse(confirmed.updated_at_utc);
      lastVerifiedMonoRef.current = Date.now();
      setStatus((previous) => previous && { ...previous, kill_switch: confirmed });
      setUnverified(false);
    } finally {
      window.clearTimeout(timeoutId);
      mutating.current = false;
    }
    // A halt sent while the status was unreadable has no status to update, so read it now.
    if (!status) void poll(false);
  }

  const blocked = unverified || status?.kill_switch.active !== false;
  const paperReady = !blocked && status?.trading_mode === "paper";
  async function verifyPaper() {
    if (!paperReady || mutating.current) return false;
    const fresh = await poll(false);
    return fresh?.trading_mode === "paper" && !fresh.kill_switch.active && !mutating.current;
  }
  return { status, refreshing, refreshAll, toggle, blocked, error, unverified, paperReady, verifyPaper };
}

interface WorkspaceProps {
  page: "/" | "/studio" | "/gurus" | "/settings" | "/design-system";
  safety: ReturnType<typeof useTradingStatus>;
  children: ReactNode;
}

export function Workspace({ page, safety, children }: WorkspaceProps) {
  const { locale, messages: { header, workspace } } = useI18n();
  const links = [
    { href: "/", icon: <LayoutDashboard size={19} />, label: workspace.dashboard },
    { href: "/studio", icon: <Workflow size={19} />, label: header.studioLink },
    { href: "/gurus", icon: <Users size={19} />, label: locale === "ko" ? "유명인 추적" : "Guru tracker" },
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
          endContent={
            <div className="flex items-center gap-2">
              <div className="sl-header-labeled-actions flex items-center gap-2">
                <CopilotDrawerButton page={page} />
                <AIProvidersButton />
              </div>
              <ThemeControls />
            </div>
          }
        />
      }
      sideNav={
        <SideNav
          id="signalloom-side-nav"
          collapsible={{ defaultIsCollapsed: page === "/studio", buttonLabel: workspace.navToggle }}
        >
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
            <div className="sl-safety-bar flex flex-wrap items-center justify-between gap-2 rounded-lg border border-border bg-surface px-3 py-2">
              <div className="flex flex-wrap items-center gap-2">
                <TradingModeBadge mode={safety.status?.trading_mode ?? null} />
                <SleepModeControl />
                <RiskShieldPill locale={locale} />
              </div>
              <KillSwitchControl
                state={safety.status?.kill_switch ?? null}
                unverified={safety.unverified}
                onToggle={safety.toggle}
              />
            </div>
            <ErrorBoundary
              resetKey={page}
              title={
                locale === "ko"
                  ? "화면 일부를 표시하는 중 오류가 발생했습니다"
                  : "Something went wrong while rendering this view"
              }
              description={
                locale === "ko"
                  ? "상단 킬 스위치와 안전 제어는 계속 정상 동작합니다. 아래 버튼으로 이 영역만 다시 시도해 주세요."
                  : "Emergency Kill Switch controls above remain active. Click Retry to recover this panel."
              }
              retryLabel={locale === "ko" ? "다시 시도" : "Retry"}
            >
              {children}
            </ErrorBoundary>
          </div>
        }
      />
    </AppShell>
  );
}
