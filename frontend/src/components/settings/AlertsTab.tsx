"use client";

import { useState, type FormEvent } from "react";

import { SymbolCell, TimeCell } from "@/components/dock/cells";
import { SymbolLabel } from "@/components/frame/symbol-name";
import { SymbolSearch } from "@/components/frame/SymbolSearch";
import { Panel } from "@/components/settings/Panel";
import { priceProblem } from "@/components/ticket/ticket-draft";
import { Alert, Button, DataTable, EmptyState, Input, Label, ResourceView, Select, StateBadge, type DataColumn } from "@/components/ui";
import { useCopy, useI18n } from "@/design-system/i18n";
import { formatAmount } from "@/lib/format";
import { listNotificationChannels } from "@/lib/notification-channels";
import { describeFailure } from "@/lib/plain-error";
import { sendTestRadarBriefing } from "@/lib/radar-api";
import type { RadarBriefingDeliveryResult } from "@/lib/radar-schemas";
import { orderCurrency } from "@/lib/risk-reason";
import type { SymbolId } from "@/lib/schemas";
import { resourceData, usePolledResource } from "@/lib/trading/resource";
import { createWatch, deleteWatch, listWatches, type Watch, type WatchCondition, type WatchList } from "@/lib/watches";

/** 알림. Where alerts go, and the price or time conditions the server watches. */
export function AlertsTab() {
  return <div className="space-y-4"><Channels /><Watches /></div>;
}

type TestState = { kind: "idle" | "sending" } | { kind: "done"; result: RadarBriefingDeliveryResult } | { kind: "failed"; message: string };

const VARIABLES: Record<string, string> = { telegram: "TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID", mattermost: "MATTERMOST_WEBHOOK_URL" };

function Channels() {
  const t = useCopy();
  const channels = usePolledResource(listNotificationChannels, 60_000);
  const [state, setState] = useState<TestState>({ kind: "idle" });
  const none = resourceData(channels.resource)?.channels.every(({ configured }) => !configured) ?? false;
  async function test() {
    setState({ kind: "sending" });
    try {
      setState({ kind: "done", result: await sendTestRadarBriefing() });
    } catch (error) {
      setState({ kind: "failed", message: describeFailure(error) });
    }
  }
  return (
    <Panel title={t("알림 받을 곳", "Where alerts go")} actions={<Button size="sm" variant="outline" disabled={state.kind === "sending" || none} title={none ? t("설정된 채널이 없어 보낼 수 없습니다", "No channel is set up") : undefined} data-testid="test-alert" onClick={() => void test()}>{state.kind === "sending" ? t("보내는 중", "Sending") : t("시험 알림 보내기", "Send a test")}</Button>}>
      <div className="space-y-2 p-3 text-sm">
        {state.kind === "done" && !state.result.sent && (
          <Alert role="alert" tone="warning" className="text-xs">{t("보내지 않았습니다. 서버에 설정된 알림 채널이 없습니다.", "Nothing was sent. The server has no notification channel.")}</Alert>
        )}
        {state.kind === "done" && state.result.sent && (
          // The server swallows a channel's error, so it cannot say that the message arrived.
          <Alert role="status" tone="info" className="text-xs">
            {t(`채널 ${state.result.channel_count}곳으로 보내기를 시도했습니다. 서버는 도착했는지 알 수 없으니 메신저에서 직접 확인하세요. 오지 않았다면 토큰이나 주소가 틀렸을 수 있고, 자세한 이유는 서버 로그에 있습니다.`,
              `Tried to send to ${state.result.channel_count} channel(s). The server cannot tell whether it arrived, so check your messenger. If nothing came, the token or address may be wrong. The server log has the reason.`)}
          </Alert>
        )}
        {state.kind === "failed" && <Alert role="alert" tone="warning" className="text-xs">{t("시험 알림을 보내지 못했습니다", "The test failed")}: {state.message}</Alert>}
        <ResourceView resource={channels.resource} label={t("알림 채널", "channels")} onRetry={() => void channels.refresh()}>
          {({ channels: found, undelivered, failed_since_utc }) => {
            const ready = found.filter(({ configured }) => configured);
            const names: Record<string, string> = { telegram: t("텔레그램", "Telegram"), mattermost: t("매터모스트", "Mattermost") };
            return (
              <>
                {ready.length === 0 && <Alert role="alert" tone="warning" className="text-xs">{t("알림을 받을 곳이 없습니다. 승인 요청, 체결, 오류가 생겨도 이 앱을 열어야만 알 수 있습니다.", "There is nowhere to send alerts. You only learn of approvals, fills and errors by opening this app.")}</Alert>}
                {undelivered > 0 && failed_since_utc && <Alert role="alert" tone="warning" className="text-xs">{t(`보내지 못한 알림이 ${undelivered}개 있습니다. 가장 오래된 것은`, `${undelivered} alerts were not delivered. The oldest is from`)} <TimeCell iso={failed_since_utc} />{t("입니다. 토큰과 주소가 맞는지 확인하세요.", ". Check the token and the address.")}</Alert>}
                <ul className="divide-y divide-border rounded-md border border-border">
                  {found.map(({ name, configured }) => (
                    <li key={name} className="flex flex-wrap items-center gap-x-3 gap-y-1 px-3 py-1.5" data-testid={`channel-${name}`}>
                      <span className="w-24 font-medium">{names[name] ?? t("다른 채널", "Another channel")}</span>
                      <StateBadge tone={configured ? "ok" : "off"}>{configured ? t("설정됨", "Set up") : t("설정 안 됨", "Not set up")}</StateBadge>
                      {!configured && VARIABLES[name] && <span className="text-xs text-muted-foreground">{t("서버의 .env 파일에 이 값을 넣고 서버를 다시 시작하세요:", "Set")} <code>{VARIABLES[name]}</code>{t("", " in the server's .env file and restart it.")}</span>}
                    </li>
                  ))}
                </ul>
              </>
            );
          }}
        </ResourceView>
        <p className="text-xs text-muted-foreground">
          {t("알리는 일: 승인 요청, 주문 접수와 체결과 거절, 접수를 확인하지 못한 주문, 전략 오류, 전체 정지, 한도 완화, 야간 보호 아침 요약, 장 시작 전 시장 신호, 아래 조건 도달.",
            "Alerts cover approval requests, orders sent, filled or refused, unconfirmed orders, strategy errors, trading halts, loosened limits, the night guard summary, signals before the open, and the conditions below.")}
        </p>
      </div>
    </Panel>
  );
}

function Watches() {
  const t = useCopy();
  const { locale } = useI18n();
  const { resource, refresh } = usePolledResource(listWatches, 60_000);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  async function remove(watch: Watch) {
    setBusy(watch.watch_id);
    setError(null);
    try {
      await deleteWatch(watch.watch_id);
      await refresh();
    } catch (failure) {
      setError(`${t("지우지 못했습니다", "Not deleted")}: ${describeFailure(failure)}`);
    } finally {
      setBusy(null);
    }
  }
  const describe = (condition: WatchCondition) => condition.kind === "price"
    ? t(`${formatAmount(condition.price, orderCurrency(condition.symbol), locale)} ${condition.operator === "gte" ? "이상" : "이하"}이면`, `${condition.operator === "gte" ? "at or above" : "at or below"} ${formatAmount(condition.price, orderCurrency(condition.symbol), locale)}`)
    : t(`${condition.repeat === "daily" ? "매일" : "한 번"} ${condition.at} (${condition.timezone === "Asia/Seoul" ? "서울" : "뉴욕"})`, `${condition.repeat === "daily" ? "daily" : "once"} at ${condition.at} (${condition.timezone === "Asia/Seoul" ? "Seoul" : "New York"})`);
  const state = (watch: Watch) => {
    if (watch.status === "expired") return <StateBadge tone="off">{t("기간 끝남", "Expired")}</StateBadge>;
    if (watch.notice === "no_channel") return <StateBadge tone="problem">{t("도달, 보낼 채널 없음", "Met, no channel")}</StateBadge>;
    if (watch.status === "triggered") return <StateBadge tone="ok">{watch.notice === "handed_over" ? t("도달, 알림 넘김", "Met, handed over") : t("도달", "Met")}</StateBadge>;
    if (watch.last_error) return <StateBadge tone="problem" title={t("마지막 확인에서 시세를 읽지 못했습니다. 다음 확인 때 다시 봅니다.", "The last check could not read a price. The next check tries again.")}>{t("시세를 못 읽음", "No price")}</StateBadge>;
    return <StateBadge tone="waiting">{t("감시 중", "Active")}</StateBadge>;
  };
  const columns: DataColumn<Watch>[] = [
    { id: "what", title: true, header: t("대상", "What"), cell: ({ condition }) => condition.kind === "price" ? <SymbolCell symbol={condition.symbol} /> : <span className="font-medium">{t("시각", "Time")}</span> },
    { id: "when", header: t("조건", "Condition"), cell: ({ condition }) => describe(condition) },
    { id: "note", header: t("메모", "Note"), grow: true, cell: ({ note }) => <span title={note}>{note || "—"}</span> },
    { id: "by", header: t("만든 쪽", "Made by"), cell: ({ created_by }) => created_by === "agent" ? t("AI 비서", "Assistant") : t("나", "You") },
    { id: "expires", header: t("기한", "Until"), cell: ({ expires_at_utc }) => <TimeCell iso={expires_at_utc} />, compare: (a, b) => a.expires_at_utc.localeCompare(b.expires_at_utc) },
    { id: "state", header: t("상태", "State"), cell: state },
    { id: "actions", header: t("동작", "Actions"), align: "end", actions: true, cell: (row) => (
      <Button size="sm" variant="ghost" disabled={busy !== null} aria-label={t(`${row.condition.kind === "price" ? row.condition.symbol.ticker : row.condition.at} 알림 지우기`, `Delete alert ${row.condition.kind === "price" ? row.condition.symbol.ticker : row.condition.at}`)} onClick={() => void remove(row)}>{t("지우기", "Delete")}</Button>
    ) },
  ];
  return (
    <Panel title={t("가격·시각 알림", "Price and time alerts")} hint={t("조건이 맞으면 알리기만 합니다. 주문은 하지 않습니다.", "They only notify. They never order.")}>
      {error && <Alert role="alert" tone="warning" className="m-2 text-xs">{error}</Alert>}
      <ResourceView resource={resource} label={t("알림 조건", "alerts")} onRetry={() => void refresh()}>
        {(list) => <>
          <div className="overflow-x-auto">
            <DataTable label={t("가격·시각 알림", "Alerts")} rows={list.watches} columns={columns} rowKey={({ watch_id }) => watch_id}
              empty={<EmptyState title={t("지켜보는 조건이 없습니다", "No alerts yet")} detail={t("아래에서 가격이나 시각을 정하면 서버가 지켜봅니다. 가격은 정규장에서 1~2분마다 확인합니다.", "Set a price or a time below. Prices are checked every one to two minutes in market hours.")} />} />
          </div>
          <NewWatch list={list} onAdded={refresh} />
        </>}
      </ResourceView>
    </Panel>
  );
}

function NewWatch({ list, onAdded }: { list: WatchList; onAdded: () => Promise<void> }) {
  const t = useCopy();
  const [kind, setKind] = useState<WatchCondition["kind"]>("price");
  const [symbol, setSymbol] = useState<SymbolId | null>(null);
  const [operator, setOperator] = useState<"gte" | "lte">("gte");
  const [price, setPrice] = useState("");
  const [at, setAt] = useState("");
  const [timezone, setTimezone] = useState<"Asia/Seoul" | "America/New_York">("Asia/Seoul");
  const [repeat, setRepeat] = useState<"once" | "daily">("daily");
  const [note, setNote] = useState("");
  const [days, setDays] = useState("30");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const cleanPrice = price.trim().replaceAll(",", "");
  const condition: WatchCondition | null = kind === "price"
    ? symbol && !priceProblem(cleanPrice) ? { kind, symbol, operator, price: cleanPrice } : null
    : at ? { kind, at, timezone, repeat } : null;
  const full = list.active_count >= list.active_limit;

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!condition || busy) return;
    setBusy(true);
    setError(null);
    try {
      await createWatch({ condition, note: note.trim(), expires_in_days: Number(days) });
      setPrice("");
      setNote("");
      await onAdded();
    } catch (failure) {
      setError(`${t("추가하지 못했습니다", "Not added")}: ${describeFailure(failure)}`);
    } finally {
      setBusy(false);
    }
  }
  return (
    <form onSubmit={(event) => void submit(event)} className="flex flex-wrap items-end gap-2 border-t border-border p-3" aria-label={t("새 알림", "New alert")}>
      <div className="space-y-1"><Label htmlFor="watch-kind">{t("종류", "Kind")}</Label>
        <Select id="watch-kind" className="w-auto" value={kind} onChange={({ target }) => setKind(target.value === "time" ? "time" : "price")}><option value="price">{t("가격", "Price")}</option><option value="time">{t("시각", "Time")}</option></Select></div>
      {kind === "price" ? <>
        <div className="w-60 space-y-1 text-sm"><span className="block text-xs font-medium text-muted-foreground">{t("종목", "Symbol")}</span>
          {symbol ? <span className="flex h-8 items-center gap-2"><SymbolLabel symbol={symbol} /><Button size="sm" variant="ghost" onClick={() => setSymbol(null)} type="button">{t("바꾸기", "Change")}</Button></span>
            : <SymbolSearch label={t("알림 종목", "Alert symbol")} placeholder={t("이름이나 코드", "Name or code")} onSelect={(next) => setSymbol(next)} />}</div>
        <div className="space-y-1"><Label htmlFor="watch-price">{t("가격", "Price")}</Label><Input id="watch-price" inputMode="decimal" className="w-28 text-right" value={price} onChange={({ target }) => setPrice(target.value)} /></div>
        <div className="space-y-1"><Label htmlFor="watch-operator">{t("방향", "Direction")}</Label>
          <Select id="watch-operator" className="w-auto" value={operator} onChange={({ target }) => setOperator(target.value === "lte" ? "lte" : "gte")}><option value="gte">{t("이상이면", "at or above")}</option><option value="lte">{t("이하이면", "at or below")}</option></Select></div>
      </> : <>
        <div className="space-y-1"><Label htmlFor="watch-at">{t("시각", "Time")}</Label><Input id="watch-at" type="time" className="w-32" value={at} onChange={({ target }) => setAt(target.value)} /></div>
        <div className="space-y-1"><Label htmlFor="watch-zone">{t("기준", "Zone")}</Label>
          <Select id="watch-zone" className="w-auto" value={timezone} onChange={({ target }) => setTimezone(target.value === "America/New_York" ? "America/New_York" : "Asia/Seoul")}><option value="Asia/Seoul">{t("서울", "Seoul")}</option><option value="America/New_York">{t("뉴욕", "New York")}</option></Select></div>
        <div className="space-y-1"><Label htmlFor="watch-repeat">{t("반복", "Repeat")}</Label>
          <Select id="watch-repeat" className="w-auto" value={repeat} onChange={({ target }) => setRepeat(target.value === "once" ? "once" : "daily")}><option value="daily">{t("매일", "Daily")}</option><option value="once">{t("한 번", "Once")}</option></Select></div>
      </>}
      <div className="min-w-32 flex-1 space-y-1"><Label htmlFor="watch-note">{t("메모", "Note")}</Label><Input id="watch-note" maxLength={200} value={note} onChange={({ target }) => setNote(target.value)} /></div>
      <div className="space-y-1"><Label htmlFor="watch-days">{t("기간", "Keep for")}</Label>
        <Select id="watch-days" className="w-auto" value={days} onChange={({ target }) => setDays(target.value)}>{["7", "30", "90"].map((value) => <option key={value} value={value}>{t(`${value}일`, `${value} days`)}</option>)}</Select></div>
      <Button type="submit" variant="outline" disabled={!condition || busy || full}>{busy ? t("추가 중", "Adding") : t("알림 추가", "Add alert")}</Button>
      <p className="sl-tabular basis-full text-xs text-muted-foreground">{full ? t(`최대 ${list.active_limit}개를 모두 쓰고 있습니다. 하나를 지워야 추가할 수 있습니다.`, `All ${list.active_limit} are in use. Delete one to add another.`) : t(`${list.active_limit}개 중 ${list.active_count}개 사용 중`, `${list.active_count} of ${list.active_limit} in use`)}</p>
      {error && <p role="alert" className="basis-full text-xs text-warning-text">{error}</p>}
    </form>
  );
}
