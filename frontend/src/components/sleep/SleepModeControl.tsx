"use client";

import { Badge } from "@astryxdesign/core/Badge";
import { Button } from "@astryxdesign/core/Button";
import { Card } from "@astryxdesign/core/Card";
import { Drawer, DrawerHeader } from "@astryxdesign/core/Drawer";
import { Heading } from "@astryxdesign/core/Heading";
import { HStack } from "@astryxdesign/core/HStack";
import { SegmentedControl, SegmentedControlItem } from "@astryxdesign/core/SegmentedControl";
import { Switch } from "@astryxdesign/core/Switch";
import { Text } from "@astryxdesign/core/Text";
import { TextInput } from "@astryxdesign/core/TextInput";
import { VStack } from "@astryxdesign/core/VStack";
import {
  AlertTriangle,
  CalendarClock,
  Moon,
  Plus,
  ShieldAlert,
  ShieldCheck,
  Trash2,
} from "lucide-react";
import { useCallback, useEffect, useState } from "react";

import {
  createMacroEvent,
  deleteMacroEvent,
  getSleepModeStatus,
  toggleMacroEvent,
  updateSleepModeConfig,
} from "@/lib/sleep-api";
import type {
  MacroEvent,
  MacroEventCreateRequest,
  MacroEventKind,
  SleepActionPolicy,
  SleepModeConfig,
  SleepModeConfigUpdate,
  SleepModeStatusResponse,
  SleepScheduleMode,
  SleepTargetMarkets,
} from "@/lib/sleep-schemas";

const BUY_SIZE_PRESETS: ReadonlyArray<{
  key: string;
  label: string;
  policy: SleepActionPolicy;
  multiplier: string;
}> = [
  { key: "block_all", label: "0% (매수 차단)", policy: "block_all", multiplier: "0" },
  { key: "cap_25", label: "25% 축소", policy: "cap_size", multiplier: "0.25" },
  { key: "cap_50", label: "50% 축소 (권장)", policy: "cap_size", multiplier: "0.50" },
  { key: "cap_75", label: "75% 축소", policy: "cap_size", multiplier: "0.75" },
];

function presetKeyFor(policy: SleepActionPolicy, multiplier: string): string {
  if (policy === "block_all" || Number(multiplier) === 0) {
    return "block_all";
  }
  const normalized = Number(multiplier);
  if (normalized <= 0.25) return "cap_25";
  if (normalized <= 0.5) return "cap_50";
  return "cap_75";
}

function formatDualZoneTime(isoUtc: string): { kst: string; ny: string } {
  const date = new Date(isoUtc);
  if (Number.isNaN(date.getTime())) {
    return { kst: isoUtc, ny: isoUtc };
  }
  const kst = new Intl.DateTimeFormat("ko-KR", {
    timeZone: "Asia/Seoul",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  }).format(date);
  const ny = new Intl.DateTimeFormat("en-US", {
    timeZone: "America/New_York",
    month: "short",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  }).format(date);
  return { kst: `${kst} KST`, ny: `${ny} ET` };
}

function configToUpdate(config: SleepModeConfig): SleepModeConfigUpdate {
  return {
    enabled: config.enabled,
    schedule_mode: config.schedule_mode,
    start_kst: config.start_kst,
    end_kst: config.end_kst,
    target_markets: config.target_markets,
    action_policy: config.action_policy,
    buy_size_multiplier: config.buy_size_multiplier,
    macro_blackout_enabled: config.macro_blackout_enabled,
    digest_hour_kst: config.digest_hour_kst,
    digest_minute_kst: config.digest_minute_kst,
  };
}

export interface SleepModePillProps {
  data: SleepModeStatusResponse | null;
  onClick: () => void;
}

export function SleepModePill({ data, onClick }: SleepModePillProps) {
  const effectiveState = data?.status.effective_state ?? "off";
  const calendarHealth = data?.status.calendar_health ?? "ok";
  const isStale = calendarHealth === "stale_or_empty";

  let toneClass = "bg-surface-elevated text-muted-foreground border-border";
  let label = "수면 방패 OFF";
  let showLiveDot = false;

  if (effectiveState === "active_blackout") {
    toneClass = "bg-danger-surface text-danger-text border-danger-border";
    label = `매크로 블랙아웃 (${data?.status.active_blackout_event?.kind ?? "MACRO"})`;
    showLiveDot = true;
  } else if (effectiveState === "active_sleep") {
    toneClass = "bg-backtest-surface text-backtest border-backtest-border";
    label = "수면 방패 작동중";
    showLiveDot = true;
  } else if (effectiveState === "armed") {
    toneClass = "bg-backtest-surface text-backtest border-backtest-border";
    label = "수면 방패 대기";
  }

  return (
    <button
      type="button"
      data-testid="sleep-mode-pill"
      onClick={onClick}
      className={`inline-flex items-center gap-2 rounded-full border px-3 py-1.5 text-xs font-semibold transition-opacity hover:opacity-90 ${toneClass}`}
    >
      {effectiveState === "active_blackout" ? (
        <ShieldAlert size={14} aria-hidden="true" />
      ) : (
        <Moon size={14} aria-hidden="true" />
      )}
      {showLiveDot ? (
        <span
          className="sl-live-dot inline-block h-1.5 w-1.5 rounded-full bg-current"
          aria-hidden="true"
        />
      ) : null}
      <span>{label}</span>
      {isStale ? (
        <span
          data-testid="sleep-pill-calendar-stale"
          className="inline-flex items-center gap-1 rounded-full border border-warning-border bg-warning-surface px-1.5 py-0.5 text-[11px] text-warning-text"
        >
          <AlertTriangle size={11} aria-hidden="true" />
          <span>캘린더 만료</span>
        </span>
      ) : null}
    </button>
  );
}

export interface SleepModeDrawerProps {
  isOpen: boolean;
  onOpenChange: (isOpen: boolean) => void;
  data: SleepModeStatusResponse;
  onSaveConfig: (nextConfig: SleepModeConfigUpdate) => Promise<SleepModeStatusResponse>;
  onCreateEvent: (payload: MacroEventCreateRequest) => Promise<MacroEvent>;
  onToggleEvent: (eventId: string, enabled: boolean) => Promise<MacroEvent>;
  onDeleteEvent: (eventId: string) => Promise<void>;
}

export function SleepModeDrawer({
  isOpen,
  onOpenChange,
  data,
  onSaveConfig,
  onCreateEvent,
  onToggleEvent,
  onDeleteEvent,
}: SleepModeDrawerProps) {
  const { config, status, events } = data;

  const [draft, setDraft] = useState<SleepModeConfigUpdate>(() => configToUpdate(config));
  const [togglePending, setTogglePending] = useState(false);
  const [savePending, setSavePending] = useState(false);
  const [eventPendingId, setEventPendingId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  // Custom macro event form state
  const [customTitle, setCustomTitle] = useState("");
  const [customDateTimeUtc, setCustomDateTimeUtc] = useState("");
  const [customKind, setCustomKind] = useState<MacroEventKind>("CUSTOM");
  const [customPreMinutes, setCustomPreMinutes] = useState("30");
  const [customPostMinutes, setCustomPostMinutes] = useState("60");
  const [creatingEvent, setCreatingEvent] = useState(false);

  useEffect(() => {
    setDraft(configToUpdate(config));
  }, [config]);

  const upcomingEvents = status.next_macro_events.slice(0, 3);
  const customEvents = events.filter((ev) => ev.source === "custom");

  // F.2: Non-optimistic master toggle — waits for backend confirmation before displayed Switch flips
  async function handleMasterToggle(nextEnabled: boolean) {
    setTogglePending(true);
    setError(null);
    try {
      await onSaveConfig({
        ...configToUpdate(config),
        enabled: nextEnabled,
      });
    } catch (err) {
      setError(
        err instanceof Error
          ? err.message
          : "수면 모드 상태 변경에 실패했습니다. 서버 응답을 확인해 주세요.",
      );
    } finally {
      setTogglePending(false);
    }
  }

  async function handleSaveSettings() {
    if (draft.start_kst === draft.end_kst) {
      setError("시작 시각과 종료 시각은 서로 달라야 합니다.");
      return;
    }
    setSavePending(true);
    setError(null);
    try {
      await onSaveConfig({
        ...draft,
        enabled: config.enabled,
      });
    } catch (err) {
      setError(err instanceof Error ? err.message : "수면 모드 설정 저장에 실패했습니다.");
    } finally {
      setSavePending(false);
    }
  }

  async function handleToggleEvent(event: MacroEvent) {
    setEventPendingId(event.event_id);
    setError(null);
    try {
      await onToggleEvent(event.event_id, !event.enabled);
    } catch (err) {
      setError(err instanceof Error ? err.message : "매크로 이벤트 상태 변경에 실패했습니다.");
    } finally {
      setEventPendingId(null);
    }
  }

  async function handleDeleteCustomEvent(eventId: string) {
    setEventPendingId(eventId);
    setError(null);
    try {
      await onDeleteEvent(eventId);
    } catch (err) {
      setError(err instanceof Error ? err.message : "사용자 이벤트 삭제에 실패했습니다.");
    } finally {
      setEventPendingId(null);
    }
  }

  async function handleCreateCustomEvent() {
    const trimmedTitle = customTitle.trim();
    const trimmedDate = customDateTimeUtc.trim();
    if (!trimmedTitle || !trimmedDate) {
      setError("이벤트 이름과 UTC 시각(ISO-8601)을 모두 입력해 주세요.");
      return;
    }
    const parsedDate = new Date(trimmedDate);
    if (Number.isNaN(parsedDate.getTime())) {
      setError("올바른 날짜/시각 형식을 입력해 주세요 (예: 2026-12-20T21:00:00Z).");
      return;
    }

    const pre = Math.max(0, Math.min(240, Number.parseInt(customPreMinutes, 10) || 30));
    const post = Math.max(0, Math.min(240, Number.parseInt(customPostMinutes, 10) || 60));

    setCreatingEvent(true);
    setError(null);
    try {
      await onCreateEvent({
        kind: customKind,
        title: trimmedTitle,
        scheduled_at_utc: parsedDate.toISOString(),
        pre_minutes: pre,
        post_minutes: post,
        enabled: true,
      });
      setCustomTitle("");
      setCustomDateTimeUtc("");
    } catch (err) {
      setError(err instanceof Error ? err.message : "사용자 이벤트 추가에 실패했습니다.");
    } finally {
      setCreatingEvent(false);
    }
  }

  return (
    <Drawer
      isOpen={isOpen}
      onOpenChange={onOpenChange}
      label="수면 모드 야간 방패 설정"
      width={460}
      side="end"
    >
      <DrawerHeader
        title="수면 모드 · 야간 방패"
        subtitle="한국 투자자 전용 미장 야간 보호 및 매크로 블랙아웃"
        onOpenChange={onOpenChange}
      />

      <VStack gap={4} className="py-4">
        {/* Master non-optimistic Switch (F.2) */}
        <Card padding={4}>
          <HStack justify="between" align="center" gap={3}>
            <VStack gap={1}>
              <Text weight="semibold">수면 방패 마스터 스위치</Text>
              <Text type="supporting">
                서버 확인 후에만 상태가 전환돼요 (낙관적 UI 미사용)
              </Text>
            </VStack>
            <Switch
              label="수면 모드 활성화"
              isLabelHidden
              value={config.enabled}
              isLoading={togglePending}
              isDisabled={togglePending}
              onChange={(checked) => void handleMasterToggle(checked)}
            />
          </HStack>
        </Card>

        {/* Unbreakable Rule 0 Reassurance Banner — intentionally fixed & non-toggleable */}
        <div
          data-testid="protective-sell-banner"
          className="flex items-start gap-2.5 rounded-lg border border-success-border bg-success-surface p-3 text-success-text"
        >
          <ShieldCheck size={18} className="mt-0.5 shrink-0" aria-hidden="true" />
          <VStack gap={1}>
            <Text weight="semibold">손절·익절 매도 주문은 항상 허용돼요</Text>
            <Text type="supporting">
              수면 방패나 FOMC/CPI/NFP 블랙아웃이 켜져 있어도 보유 종목을 지키는 매도(SELL) 주문은
              절대 차단되거나 축소되지 않아요.
            </Text>
          </VStack>
        </div>

        {/* Stale / Expiring Macro Calendar Alert */}
        {status.calendar_health !== "ok" ? (
          <div
            role="alert"
            data-testid="macro-calendar-stale-alert"
            className="flex items-start gap-2.5 rounded-lg border border-warning-border bg-warning-surface p-3 text-warning-text"
          >
            <AlertTriangle size={18} className="mt-0.5 shrink-0" aria-hidden="true" />
            <VStack gap={1}>
              <Text weight="semibold">
                {status.calendar_health === "stale_or_empty"
                  ? "내장 매크로 캘린더가 만료되었거나 비어 있어요"
                  : "내장 매크로 캘린더 만료가 30일 이내로 임박했어요"}
              </Text>
              <Text type="supporting">
                야간 시간 방패와 손절·익절 매도 보호는 정상 작동해요. 자동 FOMC/CPI/NFP 블랙아웃을
                유지하려면 아래에서 사용자 이벤트를 추가하거나 캘린더 버전을 업데이트해 주세요 (현재:{" "}
                {status.calendar_version}).
              </Text>
            </VStack>
          </div>
        ) : null}

        {error ? (
          <div
            role="alert"
            data-testid="sleep-mode-error"
            className="rounded-lg border border-danger-border bg-danger-surface p-3 text-sm text-danger-text"
          >
            {error}
          </div>
        ) : null}

        {/* Schedule Mode */}
        <Card padding={4}>
          <VStack gap={3}>
            <Heading level={3}>야간 보호 시간대</Heading>
            <SegmentedControl
              label="수면 모드 스케줄 방식"
              layout="fill"
              value={draft.schedule_mode}
              onChange={(val) =>
                setDraft((prev) => ({
                  ...prev,
                  schedule_mode: val as SleepScheduleMode,
                }))
              }
            >
              <SegmentedControlItem
                value="us_market_auto"
                label="미국 정규장 자동 연동 (추천)"
              />
              <SegmentedControlItem value="custom_kst" label="직접 시간 지정 (KST)" />
            </SegmentedControl>

            {draft.schedule_mode === "us_market_auto" ? (
              <Text type="supporting" className="sl-tabular">
                서머타임(EDT) 22:30–05:00 KST, 표준시(EST) 23:30–06:00 KST 및 토요일 새벽(미국
                금요일장)까지 자동 추적해요.
              </Text>
            ) : (
              <HStack gap={3}>
                <TextInput
                  label="시작 (KST)"
                  value={draft.start_kst}
                  placeholder="23:00"
                  onChange={(value) => setDraft((prev) => ({ ...prev, start_kst: value }))}
                />
                <TextInput
                  label="종료 (KST)"
                  value={draft.end_kst}
                  placeholder="06:30"
                  onChange={(value) => setDraft((prev) => ({ ...prev, end_kst: value }))}
                />
              </HStack>
            )}

            <VStack gap={2}>
              <Text weight="semibold">적용 시장</Text>
              <SegmentedControl
                label="적용 시장 선택"
                layout="fill"
                value={draft.target_markets}
                onChange={(val) =>
                  setDraft((prev) => ({
                    ...prev,
                    target_markets: val as SleepTargetMarkets,
                  }))
                }
              >
                <SegmentedControlItem value="us_only" label="미국장만 (추천)" />
                <SegmentedControlItem value="all_markets" label="한국 + 미국 전체" />
              </SegmentedControl>
            </VStack>
          </VStack>
        </Card>

        {/* Buy Size Multiplier Presets */}
        <Card padding={4}>
          <VStack gap={3}>
            <Heading level={3}>야간 신규 매수 한도</Heading>
            <Text type="supporting">
              소수점 주수는 내림(floor) 처리되며 1주 미만으로 줄어들면 안전하게 매수를 차단해요.
            </Text>
            <SegmentedControl
              label="야간 매수 배수 프리셋"
              layout="fill"
              value={presetKeyFor(draft.action_policy, draft.buy_size_multiplier)}
              onChange={(selectedKey) => {
                const match = BUY_SIZE_PRESETS.find((p) => p.key === selectedKey);
                if (!match) return;
                setDraft((prev) => ({
                  ...prev,
                  action_policy: match.policy,
                  buy_size_multiplier: match.multiplier,
                }));
              }}
            >
              {BUY_SIZE_PRESETS.map((preset) => (
                <SegmentedControlItem
                  key={preset.key}
                  value={preset.key}
                  label={preset.label}
                />
              ))}
            </SegmentedControl>
          </VStack>
        </Card>

        {/* Macro Blackout Calendar */}
        <Card padding={4}>
          <VStack gap={3}>
            <HStack justify="between" align="center">
              <HStack gap={2} align="center">
                <CalendarClock size={16} aria-hidden="true" />
                <Heading level={3}>FOMC · CPI · NFP 블랙아웃</Heading>
              </HStack>
              <Switch
                label="매크로 블랙아웃 활성화"
                isLabelHidden
                value={draft.macro_blackout_enabled}
                onChange={(checked) =>
                  setDraft((prev) => ({ ...prev, macro_blackout_enabled: checked }))
                }
              />
            </HStack>

            <Text type="supporting">
              발표 전후 블랙아웃 구간에서는 수량 축소 대신 신규 매수를 전면 차단해요.
            </Text>

            <VStack gap={2}>
              <Text weight="semibold">다가오는 주요 일정 (최대 3건)</Text>
              {upcomingEvents.length === 0 ? (
                <Text type="supporting">예정된 매크로 일정이 없습니다.</Text>
              ) : (
                upcomingEvents.map((ev) => {
                  const formatted = formatDualZoneTime(ev.scheduled_at_utc);
                  return (
                    <div
                      key={ev.event_id}
                      className="flex items-center justify-between gap-2 rounded-md border border-border bg-surface-elevated p-2.5"
                    >
                      <VStack gap={1}>
                        <HStack gap={2} align="center">
                          <Badge
                            variant={ev.kind === "FOMC" ? "error" : "warning"}
                            label={ev.kind}
                          />
                          <Text weight="semibold">{ev.title}</Text>
                        </HStack>
                        <Text type="supporting" className="sl-tabular">
                          {formatted.kst} · {formatted.ny} (-{ev.pre_minutes}m / +{ev.post_minutes}
                          m)
                        </Text>
                      </VStack>
                      <HStack gap={1} align="center">
                        <Switch
                          label={`${ev.title} 활성화`}
                          isLabelHidden
                          value={ev.enabled}
                          isDisabled={eventPendingId === ev.event_id}
                          onChange={() => void handleToggleEvent(ev)}
                        />
                        {ev.source === "custom" ? (
                          <Button
                            size="sm"
                            variant="ghost"
                            label="이벤트 삭제"
                            isIconOnly
                            icon={<Trash2 size={14} />}
                            isDisabled={eventPendingId === ev.event_id}
                            onClick={() => void handleDeleteCustomEvent(ev.event_id)}
                          />
                        ) : null}
                      </HStack>
                    </div>
                  );
                })
              )}
            </VStack>

            {customEvents.length > 0 ? (
              <VStack gap={1}>
                <Text type="supporting">
                  등록된 사용자 지정 이벤트: {customEvents.length}건
                </Text>
              </VStack>
            ) : null}

            {/* Custom Event Form */}
            <VStack gap={2} className="border-t border-border pt-3">
              <Text weight="semibold">사용자 블랙아웃 일정 추가</Text>
              <TextInput
                label="이벤트 제목"
                placeholder="예: NVDA 실적 발표"
                value={customTitle}
                onChange={setCustomTitle}
              />
              <TextInput
                label="발표 시각 (UTC ISO-8601)"
                placeholder="2026-12-20T21:00:00Z"
                value={customDateTimeUtc}
                onChange={setCustomDateTimeUtc}
              />
              <SegmentedControl
                label="이벤트 유형"
                layout="fill"
                size="sm"
                value={customKind}
                onChange={(v) => setCustomKind(v as MacroEventKind)}
              >
                <SegmentedControlItem value="CUSTOM" label="CUSTOM" />
                <SegmentedControlItem value="FOMC" label="FOMC" />
                <SegmentedControlItem value="CPI" label="CPI" />
                <SegmentedControlItem value="NFP" label="NFP" />
              </SegmentedControl>
              <HStack gap={2}>
                <TextInput
                  label="사전 차단 (분)"
                  value={customPreMinutes}
                  onChange={setCustomPreMinutes}
                />
                <TextInput
                  label="사후 차단 (분)"
                  value={customPostMinutes}
                  onChange={setCustomPostMinutes}
                />
              </HStack>
              <Button
                variant="secondary"
                size="sm"
                label="일정 추가"
                icon={<Plus size={14} />}
                isLoading={creatingEvent}
                isDisabled={creatingEvent}
                onClick={() => void handleCreateCustomEvent()}
              />
            </VStack>
          </VStack>
        </Card>

        <HStack justify="end" gap={2}>
          <Button
            variant="secondary"
            label="닫기"
            onClick={() => onOpenChange(false)}
          />
          <Button
            variant="primary"
            label="설정 저장"
            isLoading={savePending}
            isDisabled={savePending}
            onClick={() => void handleSaveSettings()}
          />
        </HStack>
      </VStack>
    </Drawer>
  );
}

export interface SleepModeControlProps {
  /** Optional externally-managed Sleep Mode status response (for host dashboards). */
  status?: SleepModeStatusResponse | null;
  /** Optional custom save handler (defaults to calling /api/v1/risk/sleep-mode). */
  onSaveConfig?: (next: SleepModeConfigUpdate) => Promise<SleepModeStatusResponse>;
  /** Optional custom event creation handler. */
  onCreateEvent?: (payload: MacroEventCreateRequest) => Promise<MacroEvent>;
  /** Optional custom event toggle handler. */
  onToggleEvent?: (eventId: string, enabled: boolean) => Promise<MacroEvent>;
  /** Optional custom event delete handler. */
  onDeleteEvent?: (eventId: string) => Promise<void>;
  /** Optional initial drawer state (useful for testing or deep links). */
  defaultOpen?: boolean;
}

/**
 * Combined Sleep Mode header pill + configuration drawer.
 * Enforces F.2 (non-optimistic server-confirmed toggle) and F.3 (Astryx + semantic tokens).
 */
export function SleepModeControl({
  status: controlledStatus,
  onSaveConfig: externalSaveConfig,
  onCreateEvent: externalCreateEvent,
  onToggleEvent: externalToggleEvent,
  onDeleteEvent: externalDeleteEvent,
  defaultOpen = false,
}: SleepModeControlProps) {
  const [isOpen, setIsOpen] = useState(defaultOpen);
  const [internalStatus, setInternalStatus] = useState<SleepModeStatusResponse | null>(
    controlledStatus ?? null,
  );

  const isControlled = controlledStatus !== undefined;
  const activeStatus = isControlled ? controlledStatus : internalStatus;

  const refresh = useCallback(async () => {
    if (isControlled) return;
    try {
      const fresh = await getSleepModeStatus();
      setInternalStatus(fresh);
    } catch {
      // Fail quietly on initial background poll; pill displays safe OFF state.
    }
  }, [isControlled]);

  useEffect(() => {
    if (!isControlled) {
      void refresh();
    }
  }, [isControlled, refresh]);

  const handleSaveConfig = async (
    next: SleepModeConfigUpdate,
  ): Promise<SleepModeStatusResponse> => {
    const updated = externalSaveConfig
      ? await externalSaveConfig(next)
      : await updateSleepModeConfig(next);
    if (!isControlled) {
      setInternalStatus(updated);
    }
    return updated;
  };

  const handleCreateEvent = async (payload: MacroEventCreateRequest): Promise<MacroEvent> => {
    const created = externalCreateEvent
      ? await externalCreateEvent(payload)
      : await createMacroEvent(payload);
    await refresh();
    return created;
  };

  const handleToggleEvent = async (eventId: string, enabled: boolean): Promise<MacroEvent> => {
    const updated = externalToggleEvent
      ? await externalToggleEvent(eventId, enabled)
      : await toggleMacroEvent({ event_id: eventId, enabled });
    await refresh();
    return updated;
  };

  const handleDeleteEvent = async (eventId: string): Promise<void> => {
    if (externalDeleteEvent) {
      await externalDeleteEvent(eventId);
    } else {
      await deleteMacroEvent(eventId);
    }
    await refresh();
  };

  return (
    <>
      <SleepModePill data={activeStatus} onClick={() => setIsOpen(true)} />
      {activeStatus ? (
        <SleepModeDrawer
          isOpen={isOpen}
          onOpenChange={setIsOpen}
          data={activeStatus}
          onSaveConfig={handleSaveConfig}
          onCreateEvent={handleCreateEvent}
          onToggleEvent={handleToggleEvent}
          onDeleteEvent={handleDeleteEvent}
        />
      ) : null}
    </>
  );
}
