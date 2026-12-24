"use client";

import { Button } from "@astryxdesign/core/Button";
import { Card } from "@astryxdesign/core/Card";
import { Heading } from "@astryxdesign/core/Heading";
import { HStack } from "@astryxdesign/core/HStack";
import { SegmentedControl, SegmentedControlItem } from "@astryxdesign/core/SegmentedControl";
import { Text } from "@astryxdesign/core/Text";
import { TextInput } from "@astryxdesign/core/TextInput";
import { VStack } from "@astryxdesign/core/VStack";
import {
  Clock,
  ExternalLink,
  Flame,
  Info,
  Loader2,
  RefreshCw,
  ShoppingCart,
  X,
} from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import {
  CopyBuyDrawer,
  type CopyBuyTarget,
} from "@/components/gurus/CopyBuyDrawer";
import { DisclosureTimeMachinePanel } from "@/components/gurus/DisclosureTimeMachinePanel";
import { isSampleEvent, SampleOrderNotice } from "@/components/gurus/SampleOrderNotice";
import {
  Alert,
  Badge,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui";
import { useI18n } from "@/design-system/i18n";
import type { FetchLike, SignalLoomApiClient } from "@/lib/api";
import { compactDecimal, formatMoney, parseScaled } from "@/lib/format";
import { listForm4Buys, listOpenDartFilings } from "@/lib/smart-money-api";
import type {
  SmartMoneyDataOrigin,
  SmartMoneyEvent,
  SmartMoneyFeedResponse,
} from "@/lib/smart-money-schemas";

export type InsiderFeedMode = "sec_form4" | "opendart";
type Form4MinFilter = "0" | "100000" | "500000";
type OpenDartKindFilter = "all" | "major" | "insider";

export interface InsiderFeedTabProps {
  mode: InsiderFeedMode;
  safetyBlocked?: boolean;
  safetyReason?: string;
  apiClient?: SignalLoomApiClient;
  baseUrl?: string;
  fetchImpl?: FetchLike;
  includeSamples?: boolean;
  onSelectTimeMachine?: (event: SmartMoneyEvent) => void;
  onSelectCopyBuy?: (event: SmartMoneyEvent) => void;
}

function originBadge(
  origin: SmartMoneyDataOrigin,
  ko: boolean,
): { tone: "success" | "backtest" | "neutral" | "paper"; label: string } {
  if (origin === "live_api") {
    return { tone: "success", label: ko ? "공식 API 실시간" : "Official Live API" };
  }
  if (origin === "sqlite_cache") {
    return { tone: "backtest", label: ko ? "6시간 캐시" : "6h Cache" };
  }
  if (origin === "unconfigured") {
    return { tone: "paper", label: ko ? "API 키 미설정" : "API Key Missing" };
  }
  return { tone: "neutral", label: ko ? "스냅샷 예시" : "Curated Snapshot" };
}

function formatShares(raw: string, ko: boolean): string {
  const { value, scale } = parseScaled(raw);
  const whole = value / 10n ** BigInt(scale);
  const grouped = whole.toString().replace(/\B(?=(\d{3})+(?!\d))/g, ",");
  return ko ? `${grouped}주` : `${grouped} sh`;
}

function toCopyBuyTarget(event: SmartMoneyEvent, ko: boolean): CopyBuyTarget {
  const strategyId =
    event.source === "sec_form4"
      ? "smart-money-form4"
      : event.source === "opendart_major"
        ? "smart-money-dart-major"
        : "smart-money-dart-insider";
  return {
    symbol: event.symbol,
    nameKo: event.name_ko,
    nameEn: event.name_en,
    currency: event.currency,
    strategyId,
    subtitle: ko
      ? `${event.actor_name}${event.actor_role ? ` (${event.actor_role})` : ""} · 공시일 ${event.filed_at_utc.slice(0, 10)}`
      : `${event.actor_name}${event.actor_role ? ` (${event.actor_role})` : ""} · Filed ${event.filed_at_utc.slice(0, 10)}`,
    defaultRationale: ko
      ? `스마트 머니 따라 사기: ${event.actor_name} (${event.source}) ${event.symbol.exchange}:${event.symbol.ticker}`
      : `Smart money copy buy: ${event.actor_name} (${event.source}) ${event.symbol.exchange}:${event.symbol.ticker}`,
  };
}

export function InsiderFeedTab({
  mode,
  safetyBlocked = false,
  safetyReason,
  apiClient,
  baseUrl,
  fetchImpl,
  includeSamples = true,
  onSelectTimeMachine,
  onSelectCopyBuy,
}: InsiderFeedTabProps) {
  const { locale } = useI18n();
  const ko = locale === "ko";

  const [minAmount, setMinAmount] = useState<Form4MinFilter>("0");
  const [dartKind, setDartKind] = useState<OpenDartKindFilter>("all");
  const [tickerQuery, setTickerQuery] = useState("");
  const [feed, setFeed] = useState<SmartMoneyFeedResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  // Built-in standalone drawers/panels when parent callbacks are not provided
  const [activeTimeMachineEvent, setActiveTimeMachineEvent] =
    useState<SmartMoneyEvent | null>(null);
  const [activeCopyTarget, setActiveCopyTarget] = useState<CopyBuyTarget | null>(null);

  const abortRef = useRef<AbortController | null>(null);

  const loadFeed = useCallback(
    async (refresh = false) => {
      abortRef.current?.abort();
      const controller = new AbortController();
      abortRef.current = controller;
      setLoading(true);
      setError(null);
      try {
        const res =
          mode === "sec_form4"
            ? await listForm4Buys({
                ticker: tickerQuery.trim() || undefined,
                minAmountUsd: minAmount,
                refresh,
                limit: 40,
                baseUrl,
                fetchImpl,
                signal: controller.signal,
              })
            : await listOpenDartFilings({
                ticker: tickerQuery.trim() || undefined,
                kind: dartKind,
                refresh,
                includeSamples,
                limit: 40,
                baseUrl,
                fetchImpl,
                signal: controller.signal,
              });
        if (!controller.signal.aborted) {
          setFeed(res);
        }
      } catch (err) {
        if (!controller.signal.aborted) {
          setError(err instanceof Error ? err.message : String(err));
        }
      } finally {
        if (!controller.signal.aborted) {
          setLoading(false);
        }
      }
    },
    [mode, minAmount, dartKind, tickerQuery, includeSamples, baseUrl, fetchImpl],
  );

  useEffect(() => {
    void loadFeed(false);
    return () => {
      abortRef.current?.abort();
    };
  }, [loadFeed]);

  const handleTimeMachine = useCallback(
    (event: SmartMoneyEvent) => {
      if (onSelectTimeMachine) {
        onSelectTimeMachine(event);
      } else {
        setActiveTimeMachineEvent(event);
      }
    },
    [onSelectTimeMachine],
  );

  const handleCopyBuy = useCallback(
    (event: SmartMoneyEvent) => {
      if (onSelectCopyBuy) {
        onSelectCopyBuy(event);
      } else {
        setActiveCopyTarget(toCopyBuyTarget(event, ko));
      }
    },
    [onSelectCopyBuy, ko],
  );

  const items = useMemo(() => feed?.items ?? [], [feed]);
  const originMeta = feed ? originBadge(feed.data_origin, ko) : null;

  return (
    <VStack gap={4} data-testid={`insider-feed-tab-${mode}`}>
      <Card padding={5}>
        <VStack gap={4}>
          <HStack wrap="wrap" justify="between" align="center" gap={3}>
            <VStack gap={1}>
              <HStack wrap="wrap" align="center" gap={2}>
                <Heading level={2}>
                  {mode === "sec_form4"
                    ? ko
                      ? "미국 내부자 장내 매수 (SEC Form 4)"
                      : "US Insider Open-Market Buys (SEC Form 4)"
                    : ko
                      ? "한국 공시 추적 (OpenDART 5% · 임원 매수)"
                      : "Korea Disclosures (OpenDART 5% & Insiders)"}
                </Heading>
                {mode === "sec_form4" ? (
                  <Badge tone="backtest" data-testid="form4-lag-badge">
                    {ko ? "2일 시차" : "2-Day Filing Lag"}
                  </Badge>
                ) : (
                  <Badge tone="backtest">
                    {ko ? "보수적 18:00 KST 기준" : "18:00 KST Cut-off"}
                  </Badge>
                )}
                {originMeta && (
                  <Badge tone={originMeta.tone} data-testid="feed-origin-badge">
                    {originMeta.label}
                  </Badge>
                )}
              </HStack>
              <Text size="sm" color="secondary">
                {mode === "sec_form4"
                  ? ko
                    ? "옵션 행사(M)·무상 부여(A)·증여(G)를 제외하고 임원·이사가 자기 현금으로 장내 매수(Code P)한 공시만 추렸습니다."
                    : "Strictly filtered to open-market cash purchases (Code P), excluding grants, gifts, option exercises, and derivatives."
                  : ko
                    ? "무상증자·액면분할·합병·상속·증여·전환사채를 제외하고 5% 대량보유 지분 확대 및 임원 장내 매수 공시만 선별합니다."
                    : "Filters Korean 5% major shareholder increases and executive purchases while excluding bonus issues, splits, gifts, and CBs."}
              </Text>
            </VStack>

            <Button
              size="sm"
              variant="secondary"
              icon={<RefreshCw size={14} className={loading ? "animate-spin" : ""} />}
              isDisabled={loading}
              label={ko ? "공시 새로고침" : "Refresh"}
              onClick={() => void loadFeed(true)}
            />
          </HStack>

          {/* OpenDART unconfigured notice banner */}
          {mode === "opendart" && feed && !feed.configured && (
            <Alert
              role="status"
              tone="warning"
              data-testid="opendart-unconfigured-notice"
            >
              <div className="flex items-start gap-2">
                <Info size={16} className="mt-0.5 shrink-0" />
                <span>
                  {feed.notice ||
                    (ko
                      ? "OPENDART_API_KEY가 미설정 상태입니다. 환경변수를 설정하면 실시간 한국 공시를 조회할 수 있습니다."
                      : "OPENDART_API_KEY is not configured. Set it on the backend to load live Korean OpenDART filings.")}
                </span>
              </div>
            </Alert>
          )}

          {feed && feed.configured && feed.notice && (
            <Alert tone="info">{feed.notice}</Alert>
          )}

          {error && (
            <Alert role="alert" tone="error" data-testid="insider-feed-error">
              {error}
            </Alert>
          )}

          {/* Filter controls */}
          <HStack wrap="wrap" justify="between" align="end" gap={3}>
            {mode === "sec_form4" ? (
              <SegmentedControl
                size="sm"
                label={ko ? "매수 규모 필터" : "Minimum purchase amount"}
                value={minAmount}
                onChange={(val) => setMinAmount(val as Form4MinFilter)}
              >
                <SegmentedControlItem value="0" label={ko ? "전체" : "All"} />
                <SegmentedControlItem value="100000" label="$100K+" />
                <SegmentedControlItem value="500000" label="$500K+" />
              </SegmentedControl>
            ) : (
              <SegmentedControl
                size="sm"
                label={ko ? "공시 유형 필터" : "Disclosure kind"}
                value={dartKind}
                onChange={(val) => setDartKind(val as OpenDartKindFilter)}
              >
                <SegmentedControlItem value="all" label={ko ? "전체" : "All"} />
                <SegmentedControlItem value="major" label={ko ? "5% 대량보유" : "5% Major"} />
                <SegmentedControlItem value="insider" label={ko ? "임원 매수" : "Insider Buy"} />
              </SegmentedControl>
            )}

            <div className="w-48">
              <TextInput
                id={`insider-ticker-filter-${mode}`}
                label={ko ? "티커 필터" : "Ticker filter"}
                placeholder={mode === "sec_form4" ? "예: NVDA, UNH" : "예: 005930, 012450"}
                value={tickerQuery}
                onChange={setTickerQuery}
              />
            </div>
          </HStack>

          {loading && items.length === 0 ? (
            <div className="flex items-center gap-2 py-6 text-sm text-muted-foreground">
              <Loader2 size={16} className="animate-spin" />
              <span>{ko ? "공시 데이터를 불러오는 중…" : "Loading disclosures…"}</span>
            </div>
          ) : items.length > 0 ? (
            <Table className="text-xs sm:text-sm" data-testid={`insider-table-${mode}`}>
              <TableHeader>
                <TableRow>
                  <TableHead>{ko ? "종목" : "Stock"}</TableHead>
                  <TableHead>
                    {mode === "sec_form4"
                      ? ko
                        ? "내부자 · 직책"
                        : "Insider · Role"
                      : ko
                        ? "보고자 · 구분"
                        : "Reporter · Type"}
                  </TableHead>
                  <TableHead className="text-right">
                    {mode === "sec_form4"
                      ? ko
                        ? "매수 금액 · 수량"
                        : "Amount · Shares"
                      : ko
                        ? "변동 주식 · 지분율"
                        : "Shares · Stake Delta"}
                  </TableHead>
                  <TableHead>{ko ? "거래일 → 공시일" : "Trade → Filed"}</TableHead>
                  <TableHead className="pr-0 text-right">{ko ? "검증 · 주문" : "Actions"}</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {items.map((event) => {
                  const isCluster = event.cluster_count >= 2;
                  const isMajor = event.source === "opendart_major";
                  return (
                    <TableRow key={event.event_id} data-testid={`insider-row-${event.symbol.ticker}`}>
                      <TableCell>
                        <div className="flex flex-wrap items-center gap-1.5">
                          <span className="font-semibold text-foreground">
                            {ko ? event.name_ko : event.name_en}
                          </span>
                          {isCluster && (
                            <Badge
                              tone="profit"
                              data-testid={`cluster-badge-${event.symbol.ticker}`}
                            >
                              <Flame size={11} />
                              {ko
                                ? `내부자 ${event.cluster_count}명 동시 매수`
                                : `${event.cluster_count} Insiders Cluster`}
                            </Badge>
                          )}
                        </div>
                        <div className="font-mono text-[11px] text-muted-foreground">
                          {event.symbol.exchange}:{event.symbol.ticker}
                        </div>
                      </TableCell>

                      <TableCell>
                        <div className="font-medium text-foreground">{event.actor_name}</div>
                        <div className="flex flex-wrap items-center gap-1.5 pt-0.5">
                          {mode === "opendart" && (
                            <Badge tone={isMajor ? "backtest" : "profit"}>
                              {isMajor
                                ? ko
                                  ? "5% 대량보유"
                                  : "5% Major"
                                : ko
                                  ? "임원 매수"
                                  : "Insider Buy"}
                            </Badge>
                          )}
                          {event.actor_role && (
                            <span className="text-[11px] text-muted-foreground">
                              {event.actor_role}
                            </span>
                          )}
                        </div>
                      </TableCell>

                      <TableCell className="sl-tabular text-right font-mono">
                        {event.amount ? (
                          <div className="font-semibold text-foreground">
                            {formatMoney(event.amount, event.currency)}
                          </div>
                        ) : (
                          <div className="font-semibold text-foreground">
                            +{formatShares(event.shares, ko)}
                          </div>
                        )}
                        <div className="text-[11px] text-muted-foreground">
                          {event.amount ? formatShares(event.shares, ko) : ""}
                          {event.price
                            ? ` × ${formatMoney(event.price, event.currency)}`
                            : ""}
                          {event.ownership_delta_pct
                            ? ` (지분 +${compactDecimal(event.ownership_delta_pct)}%)`
                            : ""}
                        </div>
                      </TableCell>

                      <TableCell className="sl-tabular font-mono">
                        <div className="flex flex-wrap items-center gap-1.5">
                          <span>
                            {event.trade_date} → {event.filed_at_utc.slice(0, 10)}
                          </span>
                          <Badge tone="neutral">
                            {ko
                              ? `${event.disclosure_lag_days}일 시차`
                              : `${event.disclosure_lag_days}d lag`}
                          </Badge>
                        </div>
                        <a
                          href={event.filing_url}
                          target="_blank"
                          rel="noreferrer"
                          className="mt-0.5 inline-flex items-center gap-1 text-[11px] text-accent hover:underline max-sm:min-h-10"
                        >
                          <ExternalLink size={11} />
                          {ko ? "원문 공시" : "Filing"}
                        </a>
                      </TableCell>

                      <TableCell className="pr-0 text-right">
                        <HStack justify="end" gap={1.5} wrap="wrap">
                          <Button
                            size="sm"
                            variant="secondary"
                            data-testid={`time-machine-btn-${event.symbol.ticker}`}
                            icon={<Clock size={13} />}
                            label={ko ? "타임머신 검증" : "Time Machine"}
                            onClick={() => handleTimeMachine(event)}
                          />
                          <Button
                            size="sm"
                            variant="primary"
                            data-testid={`copy-buy-btn-${event.symbol.ticker}`}
                            isDisabled={safetyBlocked || isSampleEvent(event)}
                            icon={<ShoppingCart size={13} />}
                            label={ko ? "따라 사기" : "Copy buy"}
                            onClick={() => handleCopyBuy(event)}
                          />
                        </HStack>
                        {isSampleEvent(event) && <SampleOrderNotice ko={ko} />}
                      </TableCell>
                    </TableRow>
                  );
                })}
              </TableBody>
            </Table>
          ) : (
            <div
              data-testid={`insider-empty-${mode}`}
              className="rounded-lg border border-dashed border-border-strong bg-canvas/50 p-6 text-center text-sm text-muted-foreground"
            >
              {ko
                ? "선택한 조건에 해당하는 매수 공시가 없습니다."
                : "No buy disclosures match the selected filters."}
            </div>
          )}
        </VStack>
      </Card>

      {/* Standalone inline Time Machine panel when parent did not supply onSelectTimeMachine */}
      {!onSelectTimeMachine && activeTimeMachineEvent && (
        <div className="space-y-2">
          <HStack justify="end">
            <Button
              size="sm"
              variant="ghost"
              icon={<X size={14} />}
              label={ko ? "타임머신 닫기" : "Close Time Machine"}
              onClick={() => setActiveTimeMachineEvent(null)}
            />
          </HStack>
          <DisclosureTimeMachinePanel
            events={[activeTimeMachineEvent]}
            safetyBlocked={safetyBlocked}
            onCopyBuy={handleCopyBuy}
            baseUrl={baseUrl}
            fetchImpl={fetchImpl}
          />
        </div>
      )}

      {/* Standalone unified Copy-Buy Drawer when parent did not supply onSelectCopyBuy */}
      {!onSelectCopyBuy && (
        <CopyBuyDrawer
          target={activeCopyTarget}
          onClose={() => setActiveCopyTarget(null)}
          safetyBlocked={safetyBlocked}
          safetyReason={safetyReason}
          apiClient={apiClient}
        />
      )}
    </VStack>
  );
}
