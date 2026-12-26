"use client";

import { useState, type FormEvent } from "react";

import { Panel } from "@/components/settings/Panel";
import { announceNightGuardChange } from "@/components/sleep/NightGuardPill";
import { Alert, Button, DataTable, EmptyState, Input, Label, ResourceView, Select, StateBadge, type DataColumn } from "@/components/ui";
import { useCopy, useI18n } from "@/design-system/i18n";
import { compareDecimal, decimalSign, percent } from "@/lib/format";
import { macroEventName, macroEventTitle } from "@/lib/macro-events";
import { describeFailure } from "@/lib/plain-error";
import { createMacroEvent, deleteMacroEvent, getSleepModeStatus, toggleMacroEvent, updateSleepModeConfig } from "@/lib/sleep-api";
import { MacroEventKindSchema, type MacroEvent, type MacroEventKind, type SleepModeConfig, type SleepModeConfigUpdate, type SleepModeStatusResponse } from "@/lib/sleep-schemas";
import { usePolledResource } from "@/lib/trading/resource";

function editable({ updated_at_utc: _updated, ...config }: SleepModeConfig): SleepModeConfigUpdate {
  return config;
}

/** 야간 보호. Blocks or shrinks new buys overnight and around economic releases. */
export function NightTab() {
  const t = useCopy();
  const { resource, refresh } = usePolledResource(getSleepModeStatus, 60_000);
  const changed = async () => {
    announceNightGuardChange();
    await refresh();
  };
  return (
    <ResourceView resource={resource} label={t("야간 보호", "night guard")} onRetry={() => void refresh()}>
      {(data) => (
        <div className="space-y-4">
          <GuardSettings data={data} onChanged={changed} />
          <Events data={data} onChanged={changed} />
        </div>
      )}
    </ResourceView>
  );
}

interface NightProps { data: SleepModeStatusResponse; onChanged: () => Promise<void> }

function GuardSettings({ data: { config, status }, onChanged }: NightProps) {
  const t = useCopy();
  const { locale } = useI18n();
  /** Only the touched fields, so a background refresh never wipes them. */
  const [edits, setEdits] = useState<Partial<SleepModeConfigUpdate>>({});
  const [busy, setBusy] = useState<"switch" | "save" | null>(null);
  const [message, setMessage] = useState<{ ok: boolean; text: string } | null>(null);
  const draft = { ...editable(config), ...edits };
  const dirty = Object.keys(edits).length > 0;
  const edit = (patch: Partial<SleepModeConfigUpdate>) => { setMessage(null); setEdits((current) => ({ ...current, ...patch })); };

  async function send(next: SleepModeConfigUpdate, kind: "switch" | "save") {
    if (busy) return;
    if (next.start_kst === next.end_kst) {
      setMessage({ ok: false, text: t("시작과 끝 시각이 같으면 안 됩니다.", "Start and end must differ.") });
      return;
    }
    setBusy(kind);
    setMessage(null);
    try {
      await updateSleepModeConfig(next);
      if (kind === "save") setEdits({});
      setMessage({ ok: true, text: t("서버에 저장했습니다.", "Saved on the server.") });
      await onChanged();
    } catch (error) {
      setMessage({ ok: false, text: `${t("저장하지 못했습니다", "Not saved")}: ${describeFailure(error)}` });
    } finally {
      setBusy(null);
    }
  }

  const states = { off: t("꺼짐", "Off"), armed: t("켜짐, 지금은 보호 시간이 아님", "On, outside protected hours"), active_sleep: t("켜짐, 지금 작동 중", "On and active now"), active_blackout: t("경제 발표 전후라 새 매수를 막는 중", "Blocking buys around a release") };
  const share = draft.action_policy === "block_all" || decimalSign(draft.buy_size_multiplier) === 0 ? "0" : draft.buy_size_multiplier;
  const shares = ["0", "0.25", "0.5", "0.75"];
  // A value set elsewhere stays selectable instead of being rounded to a preset.
  const options = shares.some((option) => compareDecimal(option, share) === 0) ? shares : [...shares, share];
  const selected = options.find((option) => compareDecimal(option, share) === 0) ?? share;
  const digest = `${String(draft.digest_hour_kst).padStart(2, "0")}:${String(draft.digest_minute_kst).padStart(2, "0")}`;

  return (
    <Panel title={t("야간 보호", "Night guard")} hint={t("새 매수만 막거나 줄입니다. 손절을 포함한 매도는 막지 않지만, 정규장이 아니거나 전체 정지 중이면 매도도 나가지 않습니다", "It stops or shrinks new buys only. Sells and stop-losses pass it, but not a closed market or a halt")}
      actions={<StateBadge tone={status.effective_state === "off" ? "off" : "ok"}>{states[status.effective_state]}</StateBadge>}>
      <div className="flex flex-wrap items-center gap-3 border-b border-border px-3 py-2.5 text-sm">
        <button type="button" role="switch" aria-checked={config.enabled} aria-label={t("야간 보호", "Night guard")} disabled={busy !== null}
          onClick={() => void send({ ...editable(config), enabled: !config.enabled }, "switch")}
          className="relative h-6 w-11 shrink-0 rounded-full border border-border-strong bg-surface-muted aria-checked:bg-accent disabled:opacity-50">
          <span aria-hidden className={`absolute top-0.5 size-4.5 rounded-full border border-border-strong bg-surface ${config.enabled ? "right-0.5" : "left-0.5"}`} />
        </button>
        <span>{busy === "switch" ? t("서버 확인을 기다리는 중", "Waiting for the server") : config.enabled ? t("켜져 있습니다", "It is on") : t("꺼져 있습니다", "It is off")}</span>
      </div>
      <form className="grid gap-x-6 gap-y-3 p-3 @2xl:grid-cols-2" onSubmit={(event) => { event.preventDefault(); void send({ ...draft, enabled: config.enabled }, "save"); }}>
        <div className="space-y-1">
          <Label htmlFor="night-window">{t("보호 시간", "Protected hours")}</Label>
          <Select id="night-window" value={draft.schedule_mode} onChange={({ target: { value } }) => edit({ schedule_mode: value === "custom_kst" ? "custom_kst" : "us_market_auto" })}>
            <option value="us_market_auto">{t("미국 정규장 시간 (서머타임 자동)", "US market hours (daylight time handled)")}</option>
            <option value="custom_kst">{t("직접 정하기", "Set hours")}</option>
          </Select>
          {draft.schedule_mode === "custom_kst" && (
            <span className="flex items-center gap-2 pt-1 text-sm">
              <Input type="time" required aria-label={t("시작 (서울 시각)", "Start (Seoul)")} className="w-32" value={draft.start_kst} onChange={({ target }) => edit({ start_kst: target.value })} />~
              <Input type="time" required aria-label={t("끝 (서울 시각)", "End (Seoul)")} className="w-32" value={draft.end_kst} onChange={({ target }) => edit({ end_kst: target.value })} />
              <span className="text-xs text-muted-foreground">{t("서울 시각", "Seoul time")}</span>
            </span>
          )}
        </div>
        <div className="space-y-1">
          <Label htmlFor="night-markets">{t("적용할 시장", "Markets")}</Label>
          <Select id="night-markets" value={draft.target_markets} onChange={({ target: { value } }) => edit({ target_markets: value === "all_markets" ? "all_markets" : "us_only" })}>
            <option value="us_only">{t("미국 주식만", "US only")}</option><option value="all_markets">{t("국내와 미국", "Korea and US")}</option>
          </Select>
        </div>
        <div className="space-y-1">
          <Label htmlFor="night-share">{t("보호 시간의 새 매수", "New buys in protected hours")}</Label>
          <Select id="night-share" value={selected} onChange={({ target: { value } }) => edit(value === "0" ? { action_policy: "block_all", buy_size_multiplier: "0" } : { action_policy: "cap_size", buy_size_multiplier: value })}>
            {options.map((option) => <option key={option} value={option}>{option === "0" ? t("모두 막기", "Block all") : t(`원래 수량의 ${percent(option)}만 사기`, `Buy ${percent(option)} of the size`)}</option>)}
          </Select>
          <p className="text-xs text-muted-foreground">{t("줄인 수량은 내림합니다. 한 주가 안 되면 사지 않습니다.", "Rounded down. Under one share, nothing is bought.")}</p>
        </div>
        <div className="space-y-1">
          <Label htmlFor="night-digest">{t("아침 요약 시각 (서울)", "Morning summary (Seoul)")}</Label>
          <Input id="night-digest" type="time" required className="w-32" value={digest} onChange={({ target: { value } }) => {
            const [hour, minute] = value.split(":").map(Number);
            if (hour !== undefined && minute !== undefined && !Number.isNaN(hour) && !Number.isNaN(minute)) edit({ digest_hour_kst: hour, digest_minute_kst: minute });
          }} />
        </div>
        <label className="flex items-start gap-2 text-sm @2xl:col-span-2">
          <input type="checkbox" className="mt-1" checked={draft.macro_blackout_enabled} onChange={({ target }) => edit({ macro_blackout_enabled: target.checked })} />
          <span>{t("경제 발표 전후에는 새 매수를 모두 막기", "Block all new buys around economic releases")}
            <span className="block text-xs text-muted-foreground">{t("미국 금리 결정(FOMC), 물가(CPI), 고용 발표와 아래에 직접 넣은 일정이 해당합니다. 야간 보호가 켜져 있을 때, 위에서 고른 시장에만 적용됩니다.", "US rate decisions (FOMC), prices (CPI), jobs and the events you add below. It applies while night guard is on, to the markets chosen above.")}</span></span>
        </label>
        <div className="flex flex-wrap items-center gap-2 @2xl:col-span-2">
          <Button type="submit" disabled={!dirty || busy !== null}>{busy === "save" ? t("저장 중", "Saving") : t("설정 저장", "Save")}</Button>
          {dirty && <Button type="button" variant="ghost" onClick={() => setEdits({})}>{t("입력 취소", "Discard typing")}</Button>}
          {message && <p role={message.ok ? "status" : "alert"} className={`text-xs ${message.ok ? "text-success-text" : "text-warning-text"}`}>{message.text}</p>}
        </div>
      </form>
      <p className="border-t border-border px-3 py-1.5 text-xs text-muted-foreground">{t("마지막 저장", "Last saved")} {new Date(config.updated_at_utc).toLocaleString(locale)}</p>
    </Panel>
  );
}

const zoned = (iso: string, timeZone: string, locale: string) =>
  new Date(iso).toLocaleString(locale, { timeZone, month: "numeric", day: "numeric", weekday: "short", hour: "2-digit", minute: "2-digit", hourCycle: "h23" });

function Events({ data: { config, events, status }, onChanged }: NightProps) {
  const t = useCopy();
  const { locale } = useI18n();
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const now = Date.parse(status.now_utc);
  const upcoming = events.filter(({ scheduled_at_utc, post_minutes }) => Date.parse(scheduled_at_utc) + post_minutes * 60_000 >= now)
    .sort((a, b) => Date.parse(a.scheduled_at_utc) - Date.parse(b.scheduled_at_utc));

  async function act(id: string, action: () => Promise<unknown>): Promise<boolean> {
    setBusy(id);
    setError(null);
    try {
      await action();
      await onChanged();
      return true;
    } catch (failure) {
      setError(describeFailure(failure));
      return false;
    } finally {
      setBusy(null);
    }
  }

  /** An event only blocks buys while the guard is on and covers releases. */
  const idle = !config.enabled ? t("야간 보호가 꺼져 있어 안 막음", "Night guard is off") : !config.macro_blackout_enabled ? t("발표 전후 막기를 꺼서 안 막음", "Release blocking is off") : null;
  const titleOf = (event: MacroEvent) => macroEventTitle(event, locale);
  const columns: DataColumn<MacroEvent>[] = [
    { id: "time", header: t("서울 시각", "Seoul time"), cell: ({ scheduled_at_utc }) => <time dateTime={scheduled_at_utc} title={`${t("뉴욕", "New York")} ${zoned(scheduled_at_utc, "America/New_York", locale)}`}>{zoned(scheduled_at_utc, "Asia/Seoul", locale)}</time>, compare: (a, b) => Date.parse(a.scheduled_at_utc) - Date.parse(b.scheduled_at_utc) },
    { id: "title", title: true, header: t("일정", "Event"), grow: true, cell: (event) => <span title={titleOf(event)}>{titleOf(event)}{event.source === "custom" && <span className="ml-1.5 text-xs text-muted-foreground">{t("직접 넣음", "yours")}</span>}</span> },
    { id: "window", header: t("매수를 막는 시간", "Buys blocked"), cell: ({ pre_minutes, post_minutes }) => t(`${pre_minutes}분 전부터 ${post_minutes}분 뒤까지`, `${pre_minutes} min before to ${post_minutes} after`) },
    { id: "state", header: t("상태", "State"), cell: ({ enabled }) => <StateBadge tone={enabled && !idle ? "ok" : "off"}>{!enabled ? t("안 막음", "Ignored") : idle ?? (config.target_markets === "us_only" ? t("미국 매수 막음", "Blocks US buys") : t("매수 막음", "Blocks buys"))}</StateBadge> },
    { id: "actions", header: t("동작", "Actions"), align: "end", actions: true, cell: (row) => (
      <span className="inline-flex gap-1">
        <Button size="sm" variant="outline" disabled={busy !== null} aria-label={`${titleOf(row)} ${row.enabled ? t("막지 않기", "ignore") : t("다시 막기", "block")}`} onClick={() => void act(row.event_id, () => toggleMacroEvent(row.event_id, !row.enabled))}>{row.enabled ? t("막지 않기", "Ignore") : t("다시 막기", "Block")}</Button>
        {row.source === "custom" && <Button size="sm" variant="ghost" disabled={busy !== null} aria-label={t(`${row.title} 지우기`, `Delete ${row.title}`)} onClick={() => void act(row.event_id, () => deleteMacroEvent(row.event_id))}>{t("지우기", "Delete")}</Button>}
      </span>
    ) },
  ];
  return (
    <Panel title={t("앞으로의 경제 일정", "Upcoming releases")} count={upcoming.length}>
      {status.calendar_health !== "ok" && (
        <Alert role="alert" tone="warning" className="m-2 text-xs">
          {status.calendar_health === "stale_or_empty" ? t("내장된 경제 일정이 끝났습니다. 금리, 물가, 고용 발표 때 매수가 자동으로 막히지 않습니다. 필요한 일정을 아래에 직접 넣으세요.", "The built-in calendar has run out. Buys are not blocked around FOMC, CPI or jobs releases. Add the events you need below.")
            : t("내장된 경제 일정이 30일 안에 끝납니다. 앱을 업데이트하거나 필요한 일정을 직접 넣으세요.", "The built-in calendar ends within 30 days. Update the app or add events yourself.")}
        </Alert>
      )}
      {error && <Alert role="alert" tone="warning" className="m-2 text-xs">{error}</Alert>}
      <div className="max-h-80 overflow-auto">
        <DataTable label={t("앞으로의 경제 일정", "Upcoming releases")} rows={upcoming} columns={columns} rowKey={({ event_id }) => event_id}
          empty={<EmptyState title={t("앞으로의 일정이 없습니다", "No upcoming events")} />} />
      </div>
      <AddEvent busy={busy !== null} onAdd={(payload) => act("new", () => createMacroEvent(payload))} />
    </Panel>
  );
}

/** `2026-12-31T21:30` typed as Seoul time. Seoul has no daylight time, so the offset is fixed. */
export const seoulToIso = (local: string): string => new Date(`${local}:00+09:00`).toISOString();

function AddEvent({ busy, onAdd }: { busy: boolean; onAdd: (payload: Parameters<typeof createMacroEvent>[0]) => Promise<boolean> }) {
  const t = useCopy();
  const { locale } = useI18n();
  const [title, setTitle] = useState("");
  const [at, setAt] = useState("");
  const [kind, setKind] = useState<MacroEventKind>("CUSTOM");
  const [before, setBefore] = useState("30");
  const [after, setAfter] = useState("60");
  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!title.trim() || !at) return;
    const added = await onAdd({ title: title.trim(), kind, scheduled_at_utc: seoulToIso(at), pre_minutes: Number(before), post_minutes: Number(after), enabled: true });
    if (added) {
      setTitle("");
      setAt("");
    }
  }
  return (
    <form onSubmit={(event) => void submit(event)} className="flex flex-wrap items-end gap-2 border-t border-border p-3">
      <div className="min-w-44 flex-1 space-y-1"><Label htmlFor="event-title">{t("일정 이름", "Event name")}</Label>
        <Input id="event-title" required maxLength={160} value={title} placeholder={t("예: 엔비디아 실적 발표", "e.g. NVIDIA earnings")} onChange={({ target }) => setTitle(target.value)} /></div>
      <div className="space-y-1"><Label htmlFor="event-at">{t("발표 시각 (서울)", "Time (Seoul)")}</Label>
        <Input id="event-at" type="datetime-local" required value={at} onChange={({ target }) => setAt(target.value)} /></div>
      <div className="space-y-1"><Label htmlFor="event-kind">{t("종류", "Kind")}</Label>
        <Select id="event-kind" value={kind} onChange={({ target }) => setKind(MacroEventKindSchema.catch("CUSTOM").parse(target.value))}>
          <option value="CUSTOM">{t("그 밖의 일정", "Other")}</option>{(["FOMC", "CPI", "NFP"] as const).map((id) => <option key={id} value={id}>{macroEventName(id, locale)}</option>)}
        </Select></div>
      <div className="space-y-1"><Label htmlFor="event-before">{t("몇 분 전부터", "Minutes before")}</Label>
        <Input id="event-before" type="number" required min={0} max={240} step={1} className="w-24" value={before} onChange={({ target }) => setBefore(target.value)} /></div>
      <div className="space-y-1"><Label htmlFor="event-after">{t("몇 분 뒤까지", "Minutes after")}</Label>
        <Input id="event-after" type="number" required min={0} max={240} step={1} className="w-24" value={after} onChange={({ target }) => setAfter(target.value)} /></div>
      <Button type="submit" variant="outline" disabled={busy || !title.trim() || !at}>{t("일정 추가", "Add event")}</Button>
    </form>
  );
}
