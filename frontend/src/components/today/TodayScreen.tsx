"use client";

import { RefreshCw } from "lucide-react";
import { useCallback, useEffect, useMemo, useState } from "react";

import { useTrading } from "@/components/frame/trading";
import { AccountSummary } from "@/components/today/AccountSummary";
import { buildAttention } from "@/components/today/attention";
import { AttentionList } from "@/components/today/AttentionList";
import { NightDigestLine, RadarLine } from "@/components/today/BriefLines";
import { RunningStrategies } from "@/components/today/RunningStrategies";
import { joinDecisions, type Decision } from "@/components/today/strategy-rows";
import { TodayDecisions } from "@/components/today/TodayDecisions";
import { Button } from "@/components/ui";
import { useCopy, useI18n } from "@/design-system/i18n";
import { getExpectedRanges } from "@/lib/expected-range";
import { getMarketCalendar } from "@/lib/market-calendar";
import { getOwnerNotices } from "@/lib/ownership";
import { getRadarBriefing } from "@/lib/radar-api";
import { listReceipts } from "@/lib/receipt-api";
import { RiskApiClient } from "@/lib/risk-api";
import { getLatestSleepDigest } from "@/lib/sleep-api";
import { resourceData, usePolledResource, type Resource } from "@/lib/trading/resource";
import { listWatches } from "@/lib/watches";

const POLL_MS = 30_000;
const SLOW_POLL_MS = 120_000;

const loadDecisions = (signal: AbortSignal) => listReceipts({ limit: 200, signal });

/** Filled in by the browser: the page is built once, and the server may be in another timezone. */
function TodayDate({ locale }: { locale: string }) {
  const [now, setNow] = useState<Date | null>(null);
  useEffect(() => {
    setNow(new Date());
    const timer = window.setInterval(() => setNow(new Date()), 60_000);
    return () => window.clearInterval(timer);
  }, []);
  return now?.toLocaleDateString(locale, { month: "long", day: "numeric", weekday: "short" }) ?? null;
}

/** 오늘. What needs action, how the account and strategies are doing, and why nothing was bought. */
export function TodayScreen() {
  const { client, safety, account, orders, approvals, attempts, schedules, refreshBook, refreshing } = useTrading();
  const { locale } = useI18n();
  const t = useCopy();
  const risk = useMemo(() => new RiskApiClient(), []);
  const loadLimits = useCallback((signal: AbortSignal) => risk.getRiskLimits(signal), [risk]);
  const loadWorkflows = useCallback((signal: AbortSignal) => client.listWorkflows(signal), [client]);

  const workflows = usePolledResource(loadWorkflows, SLOW_POLL_MS);
  const decisions = usePolledResource(loadDecisions, POLL_MS);
  const limits = usePolledResource(loadLimits, SLOW_POLL_MS);
  const watches = usePolledResource(listWatches, POLL_MS);
  const loadNotices = useCallback((signal: AbortSignal) => getOwnerNotices(client, signal), [client]);
  const notices = usePolledResource(loadNotices, POLL_MS);
  const calendar = usePolledResource(getMarketCalendar, SLOW_POLL_MS);
  const digest = usePolledResource(getLatestSleepDigest, SLOW_POLL_MS);
  const radar = usePolledResource(getRadarBriefing, SLOW_POLL_MS);

  const scheduled = resourceData(schedules)?.map(({ workflow_id }) => workflow_id).join("\n") ?? "";
  const loadExpected = useCallback((signal: AbortSignal) => getExpectedRanges(scheduled ? [...new Set(scheduled.split("\n"))] : [], signal), [scheduled]);
  const expected = usePolledResource(loadExpected, 600_000);
  const orderRows = resourceData(orders);
  const joined = useMemo((): Resource<Decision[]> => {
    const { resource } = decisions;
    return resource.kind === "ready" || resource.kind === "stale" ? { ...resource, data: joinDecisions(resource.data, orderRows) } : resource;
  }, [decisions, orderRows]);

  const attention = useMemo(() => buildAttention({
    halt: safety.halt, approvals, orders, attempts, account,
    schedules, limits: limits.resource, watches: watches.resource, notices: notices.resource,
  }), [account, approvals, attempts, limits.resource, notices.resource, orders, safety.halt, schedules, watches.resource]);

  const refreshStrategies = async () => {
    await Promise.all([decisions.refresh(), refreshBook()]);
  };
  const refreshAll = async () => {
    await Promise.all([safety.refresh(), refreshStrategies(), workflows.refresh(), limits.refresh(), watches.refresh(), notices.refresh(), calendar.refresh(), digest.refresh(), radar.refresh()]);
  };

  return (
    <div className="sl-screen">
      <div className="flex items-center justify-between gap-3">
        <h1 className="text-lg font-semibold">{t("오늘", "Today")}{" "}
          <span className="text-sm font-normal text-muted-foreground"><TodayDate locale={locale} /></span>
        </h1>
        <Button size="sm" variant="outline" disabled={refreshing} data-testid="refresh-now" onClick={() => void refreshAll()}>
          <RefreshCw size={13} aria-hidden className={refreshing ? "animate-spin" : ""} />{t("새로고침", "Refresh")}
        </Button>
      </div>
      <AttentionList attention={attention} schedules={resourceData(schedules) ?? []} onRetry={refreshAll} />
      <AccountSummary drawdownCap={resourceData(limits.resource)?.active.max_drawdown_pct ?? null} />
      <RunningStrategies schedules={schedules} workflows={resourceData(workflows.resource)} decisions={joined} expected={expected.resource}
        calendar={calendar.resource} onChanged={refreshStrategies} />
      <TodayDecisions decisions={joined} orders={orderRows} schedules={resourceData(schedules) ?? []} onRetry={decisions.refresh} />
      <section aria-label={t("간밤과 시장", "Overnight and market")} className="divide-y divide-border rounded-lg border border-border bg-surface">
        <NightDigestLine digest={digest.resource} />
        <RadarLine briefing={radar.resource} />
      </section>
    </div>
  );
}
