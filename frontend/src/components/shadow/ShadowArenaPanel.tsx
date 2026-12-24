"use client";

import { Badge } from "@astryxdesign/core/Badge";
import { Button } from "@astryxdesign/core/Button";
import { Card } from "@astryxdesign/core/Card";
import { Heading } from "@astryxdesign/core/Heading";
import { HStack } from "@astryxdesign/core/HStack";
import { ProgressBar } from "@astryxdesign/core/ProgressBar";
import { Text } from "@astryxdesign/core/Text";
import { VStack } from "@astryxdesign/core/VStack";
import { GitFork, Play, Rocket, ShieldCheck, Trophy } from "lucide-react";
import { useCallback, useEffect, useState } from "react";

import { PromotionReviewCard } from "@/components/shadow/PromotionReviewCard";
import { ShadowEquityChart } from "@/components/shadow/ShadowEquityChart";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { decimalSign, percent } from "@/lib/format";
import { defaultShadowApi, type ShadowArenaApiClient } from "@/lib/shadow-api";
import type {
  PromoteShadowEntryRequest,
  ShadowArena,
  ShadowEntryView,
  ShadowLeaderboardResponse,
} from "@/lib/shadow-schemas";

interface ShadowArenaPanelProps {
  apiClient?: ShadowArenaApiClient;
}

function formatSignedPct(rawFraction: string): string {
  const sign = decimalSign(rawFraction);
  const formatted = percent(rawFraction);
  return sign > 0 ? `+${formatted}` : formatted;
}

function returnToneClass(rawFraction: string): string {
  const sign = decimalSign(rawFraction);
  if (sign > 0) return "text-profit";
  if (sign < 0) return "text-loss";
  return "text-muted-foreground";
}

export function ShadowArenaPanel({ apiClient = defaultShadowApi }: ShadowArenaPanelProps) {
  const [arenas, setArenas] = useState<ShadowArena[]>([]);
  const [selectedArenaId, setSelectedArenaId] = useState<string | null>(null);
  const [leaderboard, setLeaderboard] = useState<ShadowLeaderboardResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [busyAction, setBusyAction] = useState<string | null>(null);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const [noticeMessage, setNoticeMessage] = useState<string | null>(null);
  const [reviewEntry, setReviewEntry] = useState<ShadowEntryView | null>(null);
  const [promoteError, setPromoteError] = useState<string | null>(null);

  const loadArenasAndBoard = useCallback(
    async (preferredArenaId?: string | null) => {
      setLoading(true);
      setErrorMessage(null);
      try {
        const list = await apiClient.listArenas();
        setArenas(list);
        const targetId = preferredArenaId ?? selectedArenaId ?? list[0]?.arena_id ?? null;
        setSelectedArenaId(targetId);
        if (targetId) {
          const board = await apiClient.getLeaderboard(targetId);
          setLeaderboard(board);
        } else {
          setLeaderboard(null);
        }
      } catch (err) {
        setErrorMessage(
          err instanceof Error ? err.message : "Shadow Arena 정보를 불러오지 못했습니다.",
        );
      } finally {
        setLoading(false);
      }
    },
    [apiClient, selectedArenaId],
  );

  useEffect(() => {
    void loadArenasAndBoard();
  }, [loadArenasAndBoard]);

  const handleStartStarterRace = async () => {
    setBusyAction("starter");
    setErrorMessage(null);
    setNoticeMessage(null);
    try {
      const created = await apiClient.createArena({ starter_preset: "kr_samsung_race" });
      setLeaderboard(created);
      setSelectedArenaId(created.arena.arena_id);
      const list = await apiClient.listArenas();
      setArenas(list);
      setNoticeMessage("삼성전자 3파전 스타터 아레나가 생성되었습니다.");
    } catch (err) {
      setErrorMessage(err instanceof Error ? err.message : "스타터 아레나 생성에 실패했습니다.");
    } finally {
      setBusyAction(null);
    }
  };

  const handleRunTick = async () => {
    if (!leaderboard) return;
    setBusyAction("tick");
    setErrorMessage(null);
    setNoticeMessage(null);
    try {
      const res = await apiClient.tickArena(leaderboard.arena.arena_id, {
        force_market_hours: true,
      });
      const fresh = await apiClient.getLeaderboard(leaderboard.arena.arena_id);
      setLeaderboard(fresh);
      setNoticeMessage(
        res.skipped_idempotent
          ? "동일 버킷 틱이 이미 기록되어 중복 실행을 건너뛰었습니다."
          : `1틱 완료 · ${res.entries_processed}개 원장 갱신 · 가상 체결 ${res.fills_recorded}건`,
      );
    } catch (err) {
      setErrorMessage(err instanceof Error ? err.message : "아레나 틱 실행에 실패했습니다.");
    } finally {
      setBusyAction(null);
    }
  };

  const handleForkEntry = async (entryId: string) => {
    if (!leaderboard) return;
    setBusyAction(`fork-${entryId}`);
    setErrorMessage(null);
    setNoticeMessage(null);
    try {
      await apiClient.forkEntry(entryId);
      const fresh = await apiClient.getLeaderboard(leaderboard.arena.arena_id);
      setLeaderboard(fresh);
      setNoticeMessage("변경된 전략 버전으로 0일부터 새 가상 원장을 시작했습니다.");
    } catch (err) {
      setErrorMessage(err instanceof Error ? err.message : "새 버전 재참가에 실패했습니다.");
    } finally {
      setBusyAction(null);
    }
  };

  const handleConfirmPromote = async (entryId: string, req: PromoteShadowEntryRequest) => {
    if (!leaderboard) return;
    setBusyAction(`promote-${entryId}`);
    setPromoteError(null);
    try {
      const res = await apiClient.promoteEntry(entryId, req);
      const fresh = await apiClient.getLeaderboard(leaderboard.arena.arena_id);
      setLeaderboard(fresh);
      setReviewEntry(null);
      setNoticeMessage(res.message);
    } catch (err) {
      setPromoteError(err instanceof Error ? err.message : "승격 처리에 실패했습니다.");
    } finally {
      setBusyAction(null);
    }
  };

  if (loading && !leaderboard) {
    return (
      <Card>
        <div className="p-6 max-sm:p-1">
          <Text size="sm" color="secondary">
            Shadow Arena 가상 원장을 불러오는 중...
          </Text>
        </div>
      </Card>
    );
  }

  if (!leaderboard) {
    return (
      <Card>
        <VStack gap={4} className="p-6 max-sm:p-1">
          <HStack gap={2} align="center">
            <Trophy className="h-5 w-5 text-accent" />
            <Heading level={2}>
              Shadow Arena · 전략 대결장 & 실전 승격 게이트
            </Heading>
          </HStack>
          <Text size="sm" color="secondary">
            실제 계좌와 완전히 격리된 가상 원장에서 여러 전략을 동일한 시세 스냅샷으로 동시에
            겨루게 하고, 45거래일·MDD·수수료 반영 순수익·무결성 관문을 모두 통과한 전략만 실전
            승격을 검토할 수 있습니다.
          </Text>
          {errorMessage && (
            <div
              role="alert"
              className="rounded-lg border border-danger-border bg-danger-surface p-3 text-xs text-danger-text"
            >
              {errorMessage}
            </div>
          )}
          <HStack gap={2}>
            <Button
              variant="primary"
              icon={<Rocket className="h-4 w-4" />}
              label={busyAction === "starter" ? "생성 중..." : "삼성전자 3파전 스타터 아레나 시작"}
              onClick={() => {
                void handleStartStarterRace();
              }}
              isDisabled={busyAction === "starter"}
            />
          </HStack>
        </VStack>
      </Card>
    );
  }

  const { arena, entries, benchmark } = leaderboard;

  return (
    <VStack gap={4} className="sl-panel-container">
      <Card>
        <VStack gap={4} className="p-5 max-sm:p-1">
          <HStack justify="between" align="center" wrap="wrap" gap={3}>
            <VStack gap={1}>
              <HStack gap={2} align="center" wrap="wrap">
                <Trophy className="h-5 w-5 text-accent" />
                <Heading level={2}>
                  {arena.name}
                </Heading>
                <Badge variant="info" label="격리 가상 원장 · 실계좌 무영향" />
              </HStack>
              <Text type="supporting">
                {arena.description ||
                  "모든 참가 전략이 동일한 동결 시세 스냅샷으로 평가되며, 실전 주문은 절대 발생하지 않습니다."}
              </Text>
            </VStack>

            <HStack gap={2} align="center" wrap="wrap">
              {arenas.length > 1 && (
                <select
                  aria-label="아레나 선택"
                  className="rounded-md border border-border-strong bg-surface px-2.5 py-1.5 text-xs text-foreground"
                  value={arena.arena_id}
                  onChange={(e) => {
                    void loadArenasAndBoard(e.target.value);
                  }}
                >
                  {arenas.map((item) => (
                    <option key={item.arena_id} value={item.arena_id}>
                      {item.name}
                    </option>
                  ))}
                </select>
              )}
              <Button
                variant="secondary"
                size="sm"
                icon={<Play className="h-3.5 w-3.5" />}
                label={busyAction === "tick" ? "실행 중..." : "지금 시세로 1틱 실행"}
                onClick={() => {
                  void handleRunTick();
                }}
                isDisabled={busyAction === "tick"}
              />
            </HStack>
          </HStack>

          {errorMessage && (
            <div
              role="alert"
              className="rounded-lg border border-danger-border bg-danger-surface p-3 text-xs text-danger-text"
            >
              {errorMessage}
            </div>
          )}

          {noticeMessage && (
            <div
              role="status"
              className="rounded-lg border border-success-border bg-success-surface p-3 text-xs text-success-text"
            >
              {noticeMessage}
            </div>
          )}

          <ShadowEquityChart entries={entries} benchmark={benchmark} />

          <div className="overflow-x-auto">
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>순위</TableHead>
                  <TableHead>전략명</TableHead>
                  <TableHead>순수익률</TableHead>
                  <TableHead>단순보유 대비 알파</TableHead>
                  <TableHead>MDD</TableHead>
                  <TableHead>승률·거래수</TableHead>
                  <TableHead>승격 관문 진행</TableHead>
                  <TableHead>작업</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {entries.map((entry) => {
                  const isDrifted =
                    !entry.version_intact || entry.status === "invalidated_edited";
                  const canReviewPromote =
                    entry.graduation.eligible &&
                    entry.version_intact &&
                    !isDrifted &&
                    entry.status !== "promoted";

                  return (
                    <TableRow key={entry.entry_id} data-testid={`shadow-row-${entry.entry_id}`}>
                      <TableCell className="sl-tabular font-mono font-semibold">
                        #{entry.rank ?? "-"}
                      </TableCell>
                      <TableCell className="max-sm:col-span-full">
                        <VStack gap={1}>
                          <HStack gap={1.5} align="center" wrap="wrap">
                            <span className="font-medium text-foreground">
                              {entry.workflow_name}
                            </span>
                            {isDrifted && (
                              <Badge variant="warning" label="규칙 변경됨 · 승격 잠금" />
                            )}
                            {entry.status === "graduated" && !isDrifted && (
                              <Badge variant="success" label="승격 자격 달성" />
                            )}
                            {entry.status === "promoted" && (
                              <Badge variant="info" label="승격 완료" />
                            )}
                          </HStack>
                          <Text type="supporting">
                            관문 {entry.graduation.required_passed_count}/
                            {entry.graduation.required_total_count} 통과
                          </Text>
                        </VStack>
                      </TableCell>
                      <TableCell
                        className={`sl-tabular font-mono font-semibold ${returnToneClass(entry.net_return_pct)}`}
                      >
                        {formatSignedPct(entry.net_return_pct)}
                      </TableCell>
                      <TableCell
                        className={`sl-tabular font-mono ${
                          entry.benchmark_alpha_pct !== null
                            ? returnToneClass(entry.benchmark_alpha_pct)
                            : "text-muted-foreground"
                        }`}
                      >
                        {entry.benchmark_alpha_pct !== null
                          ? formatSignedPct(entry.benchmark_alpha_pct)
                          : "-"}
                      </TableCell>
                      <TableCell className="sl-tabular font-mono text-loss">
                        -{percent(entry.max_drawdown_pct)}
                      </TableCell>
                      <TableCell className="sl-tabular font-mono text-xs text-foreground">
                        {percent(entry.win_rate_pct)} · {entry.closed_trades}회
                      </TableCell>
                      <TableCell className="min-w-44">
                        <ProgressBar
                          value={Math.min(
                            entry.trading_days_observed,
                            entry.graduation.min_trading_days,
                          )}
                          max={entry.graduation.min_trading_days}
                          label={`${entry.workflow_name} 관측 거래일`}
                          isLabelHidden
                          hasValueLabel
                          formatValueLabel={(val, max) => `${val}/${max} 거래일`}
                          variant={
                            isDrifted
                              ? "warning"
                              : entry.graduation.eligible
                                ? "success"
                                : "accent"
                          }
                          isDisabled={isDrifted}
                        />
                      </TableCell>
                      <TableCell>
                        <HStack gap={1.5} wrap="wrap">
                          {isDrifted && (
                            <Button
                              variant="secondary"
                              size="sm"
                              icon={<GitFork className="h-3.5 w-3.5" />}
                              label="새 버전으로 0일부터 재참가"
                              onClick={() => {
                                void handleForkEntry(entry.entry_id);
                              }}
                              isDisabled={busyAction === `fork-${entry.entry_id}`}
                            />
                          )}
                          <Button
                            variant={canReviewPromote ? "primary" : "secondary"}
                            size="sm"
                            icon={<ShieldCheck className="h-3.5 w-3.5" />}
                            label="승격 검토"
                            isDisabled={!canReviewPromote}
                            onClick={() => {
                              setPromoteError(null);
                              setReviewEntry(entry);
                            }}
                          />
                        </HStack>
                      </TableCell>
                    </TableRow>
                  );
                })}

                {benchmark && (
                  <TableRow
                    key={benchmark.entry_id}
                    data-testid="shadow-row-benchmark"
                    className="bg-surface-elevated"
                  >
                    <TableCell className="text-xs text-muted-foreground">기준선</TableCell>
                    <TableCell className="max-sm:col-span-full">
                      <HStack gap={1.5} align="center" wrap="wrap">
                        <span className="font-medium text-foreground">
                          {benchmark.workflow_name}
                        </span>
                        <Badge variant="neutral" label="벤치마크 잠금" />
                      </HStack>
                    </TableCell>
                    <TableCell
                      className={`sl-tabular font-mono font-semibold ${returnToneClass(benchmark.net_return_pct)}`}
                    >
                      {formatSignedPct(benchmark.net_return_pct)}
                    </TableCell>
                    <TableCell className="sl-tabular font-mono text-muted-foreground">
                      0%
                    </TableCell>
                    <TableCell className="sl-tabular font-mono text-loss">
                      -{percent(benchmark.max_drawdown_pct)}
                    </TableCell>
                    <TableCell className="text-xs text-muted-foreground">보유 유지</TableCell>
                    <TableCell className="text-xs text-muted-foreground">
                      {benchmark.trading_days_observed} 거래일 관측
                    </TableCell>
                    <TableCell className="text-xs text-muted-foreground">-</TableCell>
                  </TableRow>
                )}
              </TableBody>
            </Table>
          </div>
        </VStack>
      </Card>

      <PromotionReviewCard
        entry={reviewEntry}
        isOpen={reviewEntry !== null}
        isSubmitting={
          reviewEntry !== null && busyAction === `promote-${reviewEntry.entry_id}`
        }
        errorMessage={promoteError}
        onClose={() => {
          setReviewEntry(null);
          setPromoteError(null);
        }}
        onConfirmPromote={handleConfirmPromote}
      />
    </VStack>
  );
}
