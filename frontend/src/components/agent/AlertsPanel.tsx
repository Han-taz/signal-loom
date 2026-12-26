"use client";

import { Plus } from "lucide-react";
import { useState, type FormEvent, type KeyboardEvent } from "react";

import type { Alerts } from "@/components/agent/use-alerts";
import { SymbolSearch } from "@/components/frame/SymbolSearch";
import { SymbolLabel } from "@/components/frame/symbol-name";
import { useTrading } from "@/components/frame/trading";
import { useWorkbench } from "@/components/frame/workbench";
import { Button, ConfirmDialog, EmptyState, Input, Label, ResourceView, Select, StateBadge } from "@/components/ui";
import { useCopy, useI18n } from "@/design-system/i18n";
import { createWatch, deleteWatch, updateWatch } from "@/lib/agent-api";
import type { Watch, WatchCondition, WatchRequest } from "@/lib/agent-schemas";
import { decimalSign, formatAmount } from "@/lib/format";
import { orderCurrency } from "@/lib/risk-reason";
import { DecimalStringSchema, type SymbolId } from "@/lib/schemas";
import { describeFailure } from "@/lib/plain-error";

/** Watches: tell me when a price is reached or a time comes. They never order. */
export function AlertsPanel({ alerts }: { alerts: Alerts }) {
  const { client } = useTrading();
  const t = useCopy();
  const { resource, refresh } = alerts;
  /** `new`, or the watch being edited. */
  const [editing, setEditing] = useState<"new" | Watch | null>(null);
  const [deleting, setDeleting] = useState<Watch | null>(null);

  async function save(request: WatchRequest) {
    if (editing === "new") await createWatch(client, request);
    else if (editing) await updateWatch(client, editing.watch_id, request);
    setEditing(null);
    await refresh();
  }

  return (
    <div className="min-h-0 flex-1 overflow-y-auto" data-testid="alerts-panel">
      <ResourceView resource={resource} label={t("감시", "alerts")} onRetry={() => void refresh()}>
        {({ watches, active_count, active_limit }) => (
          <>
            <div className="flex items-center gap-2 px-3 py-2">
              <p className="mr-auto text-xs text-muted-foreground">{t(`켜진 감시 ${active_count} / ${active_limit}`, `${active_count} of ${active_limit} on`)}</p>
              {editing !== "new" && (
                <Button size="sm" variant="outline" disabled={active_count >= active_limit} title={active_count >= active_limit ? t("자리가 없습니다. 하나를 지우세요.", "The list is full. Delete one first.") : undefined}
                  onClick={() => setEditing("new")}><Plus size={13} aria-hidden />{t("새 감시", "New alert")}</Button>
              )}
            </div>
            {editing === "new" && <AlertForm key="new" watch={null} onSave={save} onCancel={() => setEditing(null)} />}
            {watches.length === 0 && editing === null ? (
              <EmptyState title={t("감시가 없습니다", "No alerts")} detail={t("가격이 정한 값에 닿거나 정한 시각이 되면 알려줍니다. 주문은 하지 않습니다.", "Tells you when a price is reached or a time comes. It never orders.")} />
            ) : (
              <ul className="divide-y divide-border border-t border-border">
                {watches.map((watch) => editing !== null && editing !== "new" && editing.watch_id === watch.watch_id
                  ? <li key={watch.watch_id}><AlertForm watch={watch} onSave={save} onCancel={() => setEditing(null)} /></li>
                  : <AlertRow key={watch.watch_id} watch={watch} onEdit={() => setEditing(watch)} onDelete={() => setDeleting(watch)} />)}
              </ul>
            )}
          </>
        )}
      </ResourceView>
      <ConfirmDialog open={deleting !== null} onOpenChange={(open) => { if (!open) setDeleting(null); }} title={t("이 감시를 지울까요?", "Delete this alert?")}
        description={deleting && <Condition condition={deleting.condition} />} confirmLabel={t("지우기", "Delete")}
        onConfirm={async () => {
          if (deleting) await deleteWatch(client, deleting.watch_id);
          await refresh();
        }} />
    </div>
  );
}

function Condition({ condition }: { condition: WatchCondition }) {
  const { locale } = useI18n();
  const t = useCopy();
  if (condition.kind === "price") {
    const price = formatAmount(condition.price, orderCurrency(condition.symbol), locale);
    return <span className="inline-flex flex-wrap items-baseline gap-x-1.5"><SymbolLabel symbol={condition.symbol} /><span className="sl-tabular">{condition.operator === "gte" ? t(`${price} 이상`, `at or above ${price}`) : t(`${price} 이하`, `at or below ${price}`)}</span></span>;
  }
  const zone = condition.timezone === "Asia/Seoul" ? t("서울", "Seoul") : t("뉴욕", "New York");
  return <span className="sl-tabular">{condition.repeat === "daily" ? t(`매일 ${zone} ${condition.at}`, `Daily at ${condition.at} ${zone}`) : t(`${zone} ${condition.at}에 한 번`, `Once at ${condition.at} ${zone}`)}</span>;
}

function AlertRow({ watch, onEdit, onDelete }: { watch: Watch; onEdit: () => void; onDelete: () => void }) {
  const { openChart } = useWorkbench();
  const { locale } = useI18n();
  const t = useCopy();
  const when = (iso: string) => new Date(iso).toLocaleString(locale, { month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", hourCycle: "h23" });
  const { condition, status } = watch;
  const fired = watch.last_triggered_at_utc;
  const firedText = fired && (watch.last_price && condition.kind === "price"
    ? t(`${when(fired)}에 ${formatAmount(watch.last_price, orderCurrency(condition.symbol), locale)}`, `${formatAmount(watch.last_price, orderCurrency(condition.symbol), locale)} at ${when(fired)}`)
    : t(`${when(fired)}에 울림`, `Fired at ${when(fired)}`));
  const notice = watch.notice === "no_channel" ? t("알림 채널이 없어 여기에만 표시합니다.", "No notification channel, so it shows only here.")
    : watch.notice === "handed_over" ? t("알림을 보냈습니다. 도착은 확인할 수 없습니다.", "Notification sent. Delivery cannot be confirmed.")
      : watch.notice === "pending" ? t("알림을 보내는 중입니다.", "Sending the notification.") : null;
  return (
    <li className="space-y-1 px-3 py-2 text-xs" data-testid={`alert-${watch.watch_id}`}>
      <div className="flex items-start justify-between gap-2">
        <span className="min-w-0 text-[13px] font-medium"><Condition condition={condition} /></span>
        {status === "active" ? <StateBadge tone={watch.last_error ? "problem" : "running"}>{watch.last_error ? t("확인 실패", "Check failed") : t("감시 중", "On")}</StateBadge>
          : status === "triggered" ? <StateBadge tone="ok">{t("울림", "Fired")}</StateBadge> : <StateBadge tone="off">{t("기간 끝남", "Expired")}</StateBadge>}
      </div>
      {watch.note && <p className="break-words">{watch.note}</p>}
      <p className="sl-tabular text-muted-foreground">
        {firedText}{firedText && status === "active" && " · "}
        {status === "active" && (condition.kind === "time" && watch.next_due_at_utc ? t(`다음 ${when(watch.next_due_at_utc)}`, `Next ${when(watch.next_due_at_utc)}`)
          : watch.last_checked_at_utc ? t(`마지막 확인 ${when(watch.last_checked_at_utc)}`, `Last checked ${when(watch.last_checked_at_utc)}`) : t("아직 확인 전입니다. 정규장에만 확인합니다.", "Not checked yet. Checks run in market hours only."))}
        {status === "active" && t(` · ${when(watch.expires_at_utc)}까지`, ` · until ${when(watch.expires_at_utc)}`)}
        {watch.created_by === "agent" && t(" · AI가 만듦", " · made by AI")}
      </p>
      {watch.last_error && <p className="text-warning-text">{watch.last_error}</p>}
      {fired && notice && <p className="text-muted-foreground">{notice}</p>}
      <div className="flex gap-1.5">
        {status === "active" && <Button size="sm" variant="outline" onClick={onEdit}>{t("고치기", "Edit")}</Button>}
        <Button size="sm" variant="ghost" onClick={onDelete}>{t("지우기", "Delete")}</Button>
        {condition.kind === "price" && <Button size="sm" variant="ghost" onClick={() => openChart(condition.symbol)}>{t("차트", "Chart")}</Button>}
      </div>
    </li>
  );
}

const DAYS = [1, 7, 30, 90] as const;

function AlertForm({ watch, onSave, onCancel }: { watch: Watch | null; onSave: (request: WatchRequest) => Promise<void>; onCancel: () => void }) {
  const { symbol: current } = useWorkbench();
  const t = useCopy();
  const before = watch?.condition;
  const [kind, setKind] = useState<WatchCondition["kind"]>(before?.kind ?? "price");
  const [symbol, setSymbol] = useState<SymbolId>(before?.kind === "price" ? before.symbol : current);
  const [operator, setOperator] = useState<"gte" | "lte">(before?.kind === "price" ? before.operator : "gte");
  const [price, setPrice] = useState(before?.kind === "price" ? before.price : "");
  const [at, setAt] = useState(before?.kind === "time" ? before.at : "08:50");
  const [timezone, setTimezone] = useState<"Asia/Seoul" | "America/New_York">(before?.kind === "time" ? before.timezone : "Asia/Seoul");
  const [repeat, setRepeat] = useState<"once" | "daily">(before?.kind === "time" ? before.repeat : "once");
  const [note, setNote] = useState(watch?.note ?? "");
  // An edit leaves the end date alone unless the user picks a new one.
  const [days, setDays] = useState<string>(watch ? "" : "30");
  const [saving, setSaving] = useState(false);
  const [failure, setFailure] = useState<string | null>(null);

  const priceOk = DecimalStringSchema.safeParse(price.trim()).success && decimalSign(price.trim()) > 0;
  const ready = kind === "price" ? priceOk : /^\d{2}:\d{2}$/.test(at);

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!ready || saving) return;
    setSaving(true);
    setFailure(null);
    try {
      await onSave({
        condition: kind === "price" ? { kind, symbol, operator, price: price.trim() } : { kind, at, timezone, repeat },
        note: note.trim(), ...(days ? { expires_in_days: Number(days) } : {}),
      });
    } catch (error) {
      setFailure(describeFailure(error));
      setSaving(false);
    }
  }

  // Enter in a field would start an alert from a form that is complete before anything was typed.
  const onlyButtonSubmits = (event: KeyboardEvent) => { if (event.key === "Enter" && event.target instanceof HTMLInputElement) event.preventDefault(); };
  return (
    <form onSubmit={(event) => void submit(event)} onKeyDown={onlyButtonSubmits} aria-label={watch ? t("감시 고치기", "Edit alert") : t("새 감시", "New alert")} className="space-y-2.5 border-t border-border bg-canvas p-3">
      <fieldset className="grid grid-cols-2 gap-1 rounded-md bg-surface-muted p-1">
        <legend className="sr-only">{t("무엇을 감시할지", "What to watch")}</legend>
        {(["price", "time"] as const).map((value) => (
          <label key={value} className="cursor-pointer rounded-sm py-0.5 text-center text-xs font-medium text-muted-foreground has-checked:bg-segment has-checked:text-foreground has-focus-visible:ring-2 has-focus-visible:ring-ring">
            <input type="radio" name="alert-kind" className="sr-only" checked={kind === value} onChange={() => setKind(value)} />{value === "price" ? t("가격", "Price") : t("시각", "Time")}
          </label>
        ))}
      </fieldset>
      {kind === "price" ? (
        <>
          <div className="space-y-1">
            <p className="text-xs"><SymbolLabel symbol={symbol} /></p>
            <SymbolSearch label={t("감시할 종목", "Symbol to watch")} placeholder={t("다른 종목 찾기", "Change symbol")} onSelect={setSymbol} />
          </div>
          <div className="grid grid-cols-[1fr_auto] items-end gap-1.5">
            <div className="space-y-1">
              <Label htmlFor="alert-price">{t(`가격 (${orderCurrency(symbol) === "KRW" ? "원" : "달러"})`, `Price (${orderCurrency(symbol)})`)}</Label>
              <Input id="alert-price" inputMode="decimal" autoComplete="off" className="sl-tabular text-right" value={price} aria-invalid={price !== "" && !priceOk} onChange={({ target }) => setPrice(target.value)} />
            </div>
            <Select aria-label={t("비교", "Comparison")} className="w-24" value={operator} onChange={({ target }) => setOperator(target.value === "lte" ? "lte" : "gte")}>
              <option value="gte">{t("이상", "or above")}</option><option value="lte">{t("이하", "or below")}</option>
            </Select>
          </div>
          {price !== "" && !priceOk && <p className="text-xs text-warning-text">{t("0보다 큰 숫자를 쉼표 없이 입력하세요.", "Enter a number above 0, without commas.")}</p>}
          <p className="text-xs text-muted-foreground">{t("정규장에 1분 남짓마다 확인하고, 한 번 울리면 끝납니다.", "Checked about once a minute in market hours. It fires once.")}</p>
        </>
      ) : (
        <div className="grid grid-cols-3 gap-1.5">
          <div className="space-y-1"><Label htmlFor="alert-at">{t("시각", "Time")}</Label><Input id="alert-at" type="time" className="px-1.5" value={at} onChange={({ target }) => setAt(target.value)} /></div>
          <div className="space-y-1"><Label htmlFor="alert-zone">{t("시간대", "Zone")}</Label>
            <Select id="alert-zone" className="px-1.5" value={timezone} onChange={({ target }) => setTimezone(target.value === "America/New_York" ? "America/New_York" : "Asia/Seoul")}>
              <option value="Asia/Seoul">{t("서울", "Seoul")}</option><option value="America/New_York">{t("뉴욕", "New York")}</option>
            </Select>
          </div>
          <div className="space-y-1"><Label htmlFor="alert-repeat">{t("반복", "Repeat")}</Label>
            <Select id="alert-repeat" className="px-1.5" value={repeat} onChange={({ target }) => setRepeat(target.value === "daily" ? "daily" : "once")}>
              <option value="once">{t("한 번", "Once")}</option><option value="daily">{t("매일", "Daily")}</option>
            </Select>
          </div>
        </div>
      )}
      <div className="grid grid-cols-[1fr_auto] items-end gap-1.5">
        <div className="space-y-1"><Label htmlFor="alert-note">{t("메모 (선택)", "Note (optional)")}</Label><Input id="alert-note" value={note} maxLength={200} onChange={({ target }) => setNote(target.value)} /></div>
        <div className="space-y-1"><Label htmlFor="alert-days">{t("기간", "Lasts")}</Label>
          <Select id="alert-days" className="w-24" value={days} onChange={({ target }) => setDays(target.value)}>
            {watch && <option value="">{t("그대로", "Unchanged")}</option>}
            {DAYS.map((value) => <option key={value} value={value}>{t(`${value}일`, value === 1 ? "1 day" : `${value} days`)}</option>)}
          </Select>
        </div>
      </div>
      {failure && <p role="alert" className="text-xs text-warning-text">{failure}</p>}
      <div className="flex gap-1.5">
        <Button type="submit" size="sm" disabled={!ready || saving}>{saving ? t("저장 중", "Saving") : watch ? t("저장", "Save") : t("감시 시작", "Start")}</Button>
        <Button type="button" size="sm" variant="outline" onClick={onCancel}>{t("취소", "Cancel")}</Button>
      </div>
    </form>
  );
}
