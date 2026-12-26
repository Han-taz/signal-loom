"use client";

import { CircleCheck, ClipboardCheck, OctagonX, TriangleAlert } from "lucide-react";
import Link from "next/link";
import { Fragment, useState, type ReactNode } from "react";

import { SymbolCell, TimeCell } from "@/components/dock/cells";
import { useLastHaltText } from "@/components/frame/HaltControl";
import { HaltDialog, type HaltAction } from "@/components/frame/HaltDialog";
import { SymbolLabel } from "@/components/frame/symbol-name";
import { useTrading } from "@/components/frame/trading";
import { useWorkbench } from "@/components/frame/workbench";
import { ResolveOrderDialog } from "@/components/ResolveOrderDialog";
import { ApprovalItem } from "@/components/today/ApprovalItem";
import { STOP_NOT_WORKING, type Attention, type AttentionItem, type NearLimit, type Source } from "@/components/today/attention";
import { Button, LoadingState, SectionHeader } from "@/components/ui";
import { useCopy, useI18n } from "@/design-system/i18n";
import { decimalSign, formatAmount, percent } from "@/lib/format";
import { haltReasonText } from "@/lib/halt-reason";
import { markNoticesSeen, type OwnerNotice } from "@/lib/ownership";
import { describeFailure } from "@/lib/plain-error";
import { explainScheduleError } from "@/lib/plain-schedule";
import type { OrderRecord, SymbolId } from "@/lib/schemas";
import type { StrategySchedule } from "@/lib/workflow-schemas";
import { symbolKey } from "@/lib/symbols";
import { useNow } from "@/lib/use-now";
import { deleteWatch } from "@/lib/watches";

/** More rows than this push the account off the first screen. Approvals always show. */
const FIRST = 4;

interface AttentionListProps {
  attention: Attention;
  /** To say what an approval would sell now. */
  schedules: readonly StrategySchedule[];
  /** Reads every source again. */
  onRetry: () => Promise<void>;
}

/** Never behind "show more": an answer is waited for, or shares are without the stop their owner counts on. */
const ALWAYS_SHOWN: ReadonlySet<AttentionItem["kind"]> = new Set(["approval", "notice", ...STOP_NOT_WORKING]);

const itemKey = (item: AttentionItem): string => {
  switch (item.kind) {
    case "halted": case "halt_unknown": return "halt";
    case "unreadable": return "unreadable";
    case "old": return `old-${item.source}`;
    case "approval": return item.approval.approval_id;
    case "unresolved_order": return item.order.idempotency_key;
    case "unresolved_attempt": return item.attempt.signature;
    case "strategy": return item.schedule.schedule_id;
    case "unguarded": case "sale_withheld": case "sale_waits": case "sale_given_up": case "partly_guarded": return `${item.kind}-${item.schedule.schedule_id}`;
    case "disputed": case "being_checked": return `shares-${item.schedule.schedule_id}-${item.holding.symbol}`;
    case "notice": return `notice-${item.notice.notice_id}`;
    case "notices": return "notices";
    case "lists_down": return "lists_down";
    case "limits": return "limits";
    case "watch": return item.watch.watch_id;
    default: {
      const _exhaustive: never = item;
      return _exhaustive;
    }
  }
};

/** 할 일. Everything that needs the owner, most urgent first, each with what to do about it. */
export function AttentionList({ attention, schedules, onRetry }: AttentionListProps) {
  const { client, refreshBook } = useTrading();
  const t = useCopy();
  const now = useNow(15_000);
  const [notice, setNotice] = useState<string | null>(null);
  const [resolving, setResolving] = useState<OrderRecord | null>(null);
  const [haltAction, setHaltAction] = useState<HaltAction | null>(null);
  const [all, setAll] = useState(false);
  const { items, complete } = attention;
  const first = items.filter((item, index) => index < FIRST || ALWAYS_SHOWN.has(item.kind));
  const shown = all ? items : first;

  return (
    <section aria-label={t("할 일", "Needs action")} data-testid="attention" className="rounded-lg border border-border bg-surface">
      <div className="border-b border-border px-3 py-0.5">
        <SectionHeader title={t("할 일", "Needs action")} count={complete ? items.length : undefined} hint={!complete && items.length > 0 && t("나머지를 확인하는 중", "Checking the rest")} />
      </div>
      {notice && <p role="status" className="border-b border-border px-3 py-2 text-xs">{notice}</p>}
      {items.length > 0 ? (
        <ul className="divide-y divide-border">
          {shown.map((item) => (
            <li key={itemKey(item)} data-kind={item.kind} className="flex gap-2.5 px-3 py-2.5">
              <span className="mt-0.5 shrink-0">
                {item.kind === "approval" ? <ClipboardCheck size={16} aria-hidden />
                  : item.kind === "halted" || item.kind === "halt_unknown" ? <OctagonX size={16} aria-hidden className="text-warning-text" />
                    : <TriangleAlert size={16} aria-hidden className="text-warning-text" />}
              </span>
              <div className="@container min-w-0 flex-1">
                {item.kind === "approval" ? <ApprovalItem approval={item.approval} schedule={schedules.find(({ schedule_id }) => schedule_id === item.approval.schedule_id)} now={now} onDecided={setNotice} />
                  : <PlainItem item={item} onRetry={onRetry} onNotice={setNotice} onResolve={setResolving} onHalt={setHaltAction} />}
              </div>
            </li>
          ))}
          {items.length > first.length && (
            <li className="px-2 py-1"><Button size="sm" variant="ghost" aria-expanded={all} onClick={() => setAll(!all)}>{all ? t("접기", "Show less") : t(`나머지 ${items.length - first.length}건 보기`, `Show ${items.length - first.length} more`)}</Button></li>
          )}
        </ul>
      ) : complete ? (
        <p className="flex items-center gap-2 px-3 py-3 text-sm">
          <CircleCheck size={16} aria-hidden className="text-success-text" />
          {t("지금 처리할 일이 없습니다.", "Nothing needs action now.")}
          <span className="text-xs text-muted-foreground">{t("전체 정지 여부, 승인, 주문, 일정, 한도, 알림을 모두 확인했습니다.", "The halt, approvals, orders, schedules, limits, notices and alerts were all checked.")}</span>
        </p>
      ) : <LoadingState title={t("할 일을 확인하는 중", "Checking what needs action")} />}
      <HaltDialog action={haltAction} onClose={() => setHaltAction(null)} />
      {resolving && <ResolveOrderDialog order={resolving} client={client} onClose={() => setResolving(null)} onResolved={refreshBook} />}
    </section>
  );
}

function Row({ title, detail, children }: { title: ReactNode; detail: ReactNode; children?: ReactNode }) {
  return (
    <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2">
      <div className="min-w-0 flex-1 basis-72">
        <div className="flex flex-wrap items-baseline gap-x-2 text-sm font-medium">{title}</div>
        <div className="mt-0.5 text-xs text-muted-foreground">{detail}</div>
      </div>
      {children && <div className="flex shrink-0 flex-wrap gap-2">{children}</div>}
    </div>
  );
}

interface PlainItemProps {
  item: Exclude<AttentionItem, { kind: "approval" }>;
  onRetry: () => Promise<void>;
  onNotice: (message: string) => void;
  onResolve: (order: OrderRecord) => void;
  onHalt: (action: HaltAction) => void;
}

function PlainItem({ item, onRetry, onNotice, onResolve, onHalt }: PlainItemProps) {
  const { client, refreshBook } = useTrading();
  const { showPane, showDock, focusOrder, openTicket } = useWorkbench();
  const { locale, messages } = useI18n();
  const t = useCopy();
  const lastHaltText = useLastHaltText();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function act(action: () => Promise<unknown>) {
    setBusy(true);
    setError(null);
    try {
      await action();
    } catch (failure) {
      setError(describeFailure(failure));
    } finally {
      setBusy(false);
    }
  }
  const button = (label: string, action: () => Promise<unknown>) => (
    <Button size="sm" variant="outline" disabled={busy} onClick={() => void act(action)}>{busy ? t("처리 중", "Working") : label}</Button>
  );
  const seen = async (ids: readonly number[]) => { await markNoticesSeen(client, ids); await onRetry(); };
  const failed = error && <span role="alert" className="block text-warning-text">{error}</span>;

  const unread: Record<Source, [string, string]> = {
    approvals: [t("승인 대기 주문을 확인하지 못했습니다", "Could not check orders awaiting approval"), t("기다리는 주문이 있을 수 있습니다.", "There may be orders waiting.")],
    orders: [t("주문 목록을 확인하지 못했습니다", "Could not check the orders"), t("접수가 확인되지 않은 주문이 있을 수 있습니다.", "There may be unconfirmed orders.")],
    schedules: [t("전략 일정을 확인하지 못했습니다", "Could not check the schedules"), t("멈춘 전략이 있을 수 있습니다.", "A strategy may have stopped.")],
    account: [t("계좌를 확인하지 못했습니다", "Could not check the account"), t("한도에 가까운지 알 수 없습니다.", "Closeness to the limits is unknown.")],
    limits: [t("위험 한도를 확인하지 못했습니다", "Could not check the risk limits"), t("한도에 가까운지 알 수 없습니다.", "Closeness to the limits is unknown.")],
    notices: [t("앱이 남긴 알림을 확인하지 못했습니다", "Could not check the app's notices"), t("손절이나 매도에 관한 알림이 있을 수 있습니다.", "There may be notices about stops or sales.")],
    watches: [t("알림 조건을 확인하지 못했습니다", "Could not check the alerts"), t("도달한 조건이 있을 수 있습니다.", "A condition may have been met.")],
  };
  const sourceName: Record<Source, string> = {
    approvals: t("승인 대기 주문", "Approvals"), orders: t("주문", "Orders"), schedules: t("전략 일정", "Schedules"),
    account: t("계좌", "Account"), limits: t("위험 한도", "Risk limits"), watches: t("알림 조건", "Alerts"), notices: t("알림", "Notices"),
  };

  switch (item.kind) {
    case "halted":
      return (
        <Row title={t("전체 정지 중입니다", "All trading is halted")}
          detail={<>
            {t("전략, 손절, 직접 매도까지 모든 주문이 막혀 있습니다.", "Every order is blocked, including stop-losses and manual sells.")}
            {" "}<TimeCell iso={item.state.updated_at_utc} />{haltReasonText(item.state.reason, locale) && ` · ${haltReasonText(item.state.reason, locale)}`}
          </>}>
          <Button size="sm" variant="outline" onClick={() => onHalt("resume")}>{messages.killSwitch.resumeAction}</Button>
        </Row>
      );
    case "halt_unknown":
      return (
        <Row title={t("정지 중인지 확인하지 못했습니다", "Could not check whether trading is halted")}
          detail={<>
            {t("그래서 이 화면에서는 주문을 막았습니다. 자동 전략은 서버에서 따로 돌기 때문에 주문이 나갈 수도, 막혀 있을 수도 있습니다.",
              "So this screen blocks orders. Automatic strategies run on the server, and may or may not be ordering.")}
            {item.last && <> {lastHaltText(item.last)}</>}
          </>}>
          {button(t("다시 확인", "Check again"), onRetry)}
          <Button size="sm" variant="outline" onClick={() => onHalt("halt")}>{messages.killSwitch.activateAction}</Button>
          <Button size="sm" variant="outline" onClick={() => onHalt("resume")}>{messages.killSwitch.resumeAction}</Button>
        </Row>
      );
    case "unreadable":
      return (
        <Row title={item.sources.length === 1 ? unread[item.sources[0]][0] : t(`서버에서 ${item.sources.length}가지를 확인하지 못했습니다`, `${item.sources.length} things could not be checked`)}
          detail={item.sources.length === 1 ? unread[item.sources[0]][1] : <ul>{item.sources.map((source) => <li key={source}>{unread[source][0]}. {unread[source][1]}</li>)}</ul>}>
          {button(t("다시 확인", "Check again"), onRetry)}
        </Row>
      );
    case "old":
      return (
        <Row title={t(`${sourceName[item.source]} 정보가 오래됐습니다`, `${sourceName[item.source]}: data is old`)}
          detail={t(`${new Date(item.loadedAt).toLocaleTimeString(locale)} 이후 새로 읽지 못했습니다. 화면의 값은 그때 값입니다.`,
            `Not refreshed since ${new Date(item.loadedAt).toLocaleTimeString(locale)}. The screen shows values from then.`)}>
          {button(t("다시 확인", "Check again"), onRetry)}
        </Row>
      );
    case "unresolved_order": {
      const { order } = item;
      return (
        <Row title={<><SymbolCell symbol={order.symbol} />{messages.orderSide[order.side]} {order.quantity}{t("주: 증권사가 받았는지 모릅니다", " sh: not confirmed by the broker")}</>}
          detail={<>
            <TimeCell iso={order.created_at_utc} />{" "}
            {order.broker_order_id
              ? t("체결 동기화로 확인하세요.", "Sync fills to find out.")
              : t("확인될 때까지 이 종목의 새 매수가 막힙니다. 증권사 앱에서 확인한 뒤 정리하세요.", "New buys of this symbol are blocked until it is settled. Check the broker's own app, then settle it here.")}
            {failed}
          </>}>
          {order.broker_order_id
            ? button(t("체결 동기화", "Sync fills"), async () => { await client.reconcileOrders(); await refreshBook(); })
            : <Button size="sm" variant="outline" onClick={() => onResolve(order)}>{t("접수 여부 정리", "Settle it")}</Button>}
          <Button size="sm" variant="ghost" onClick={() => { showDock("orders"); focusOrder(order.idempotency_key); }}>{t("주문 보기", "Show order")}</Button>
        </Row>
      );
    }
    case "unresolved_attempt": {
      const { intent } = item.attempt;
      return (
        <Row title={<><SymbolCell symbol={intent.symbol} />{messages.orderSide[intent.side]} {intent.quantity}{t("주: 서버 답을 받지 못했습니다", " sh: no answer from the server")}</>}
          detail={t("주문서에서 확인하거나 같은 주문을 다시 보낼 수 있습니다. 두 번 주문되지 않습니다.", "Check it or send it again from the ticket. It cannot order twice.")}>
          <Button size="sm" variant="outline" onClick={() => showPane("order")}>{t("주문서에서 확인", "Open the ticket")}</Button>
        </Row>
      );
    }
    case "strategy": {
      const { schedule, failure } = item;
      return (
        <Row title={<Link href={`/strategies/${encodeURIComponent(schedule.workflow_id)}?tab=run`} className="hover:underline">
            {schedule.name}{failure === "stopped" ? t(": 마지막 실행이 실패했습니다", ": the last run failed") : t(": 주문이 모두 거절됐습니다", ": every order was refused")}
          </Link>}
          detail={<>
            {schedule.last_error && explainScheduleError(schedule.last_error, locale, schedule.last_error.includes("KRX:") ? "KRW" : "USD")}{" "}
            {schedule.last_run_at_utc && <TimeCell iso={schedule.last_run_at_utc} />}{failed}
          </>}>
          <Button asChild size="sm" variant="outline"><Link href={`/strategies/${encodeURIComponent(schedule.workflow_id)}?tab=run`}>{t("운용 열기", "Open")}</Link></Button>
          {button(t("멈추기", "Pause"), async () => { await client.toggleSchedule(schedule.schedule_id, false); await onRetry(); })}
        </Row>
      );
    }
    case "disputed": case "being_checked": {
      const { schedule, symbol, holding } = item;
      const none = decimalSign(holding.guarded) === 0;
      return item.kind === "disputed" ? (
        <Row title={<><SymbolLabel symbol={symbol} />{none ? t("손절이 이 주식을 지키지 못합니다", "The stop protects none of these shares") : t(`손절이 ${holding.bought}주 중 ${holding.guarded}주만 지킵니다`, `The stop protects ${holding.guarded} of ${holding.bought} shares`)}</>}
          detail={t(`앱 밖에서 팔린 주식이 있거나 기록이 계좌와 맞지 않아, ‘${schedule.name}’ 전략의 것이 확실한 ${holding.guarded}주까지만 팝니다. 몇 주가 남았는지 알려 주면 풀립니다.`,
            `A sale outside the app may have taken shares of “${schedule.name}”, or its records do not match the account. So it sells only the ${holding.guarded} that are surely its own. State how many are left to settle it.`)}>
          <Button asChild size="sm" variant="outline"><Link href={runLink(schedule)}>{t("내 주식 수 알려주기", "State my shares")}</Link></Button>
        </Row>
      ) : (
        <Row title={<><SymbolLabel symbol={symbol} />{t("손절이 잠시 팔 수 없습니다", "The stop cannot sell at the moment")}</>}
          detail={t(`계좌의 주식 수가 바뀌었는데 증권사 주문 목록에 아직 이유가 없습니다. ‘${schedule.name}’ 전략은 이유를 알 때까지 팔지 않습니다. 저절로 풀리고, 보통 몇 초, 길면 30분 남짓 걸립니다. 급하면 직접 파세요.`,
            `The account changed and the broker's order list does not say why yet. “${schedule.name}” sells nothing until it does. This ends by itself, normally within seconds, at most a little over 30 minutes. Sell by hand if it is urgent.`)}>
          <Button size="sm" variant="outline" onClick={() => openTicket({ symbol, side: "sell" })}>{t("직접 팔기", "Sell by hand")}</Button>
        </Row>
      );
    }
    case "sale_waits": case "sale_given_up": {
      const { schedule, symbols, kind } = item;
      const [first] = symbols;
      return (
        <Row title={kind === "sale_waits" ? t("팔려는 주식이 기다리고 있습니다", "A sale is waiting") : t("오늘은 더 팔지 않는 전략이 있습니다", "A strategy stopped trying to sell today")}
          detail={<><StockNames symbols={symbols} />{kind === "sale_waits"
            ? t(`: ‘${schedule.name}’ 전략이 팔려고 하지만, 계좌가 바뀐 이유를 증권사 주문 목록에서 확인하고 있습니다. 30초마다 다시 시도합니다. 급하면 직접 파세요.`,
              `: “${schedule.name}” wants to sell and waits for the broker's order list to explain a change of the account. It tries again every 30 seconds. Sell by hand if it is urgent.`)
            : t(`: ‘${schedule.name}’ 전략의 매도가 오늘 여러 번 거절되거나 앱 밖에서 취소됐습니다. 내일까지 이 주식을 지키는 것이 없습니다. 직접 팔거나, 운용 탭에서 ‘지금 한 번 실행’을 누르세요.`,
              `: sales of “${schedule.name}” were refused or cancelled elsewhere too often today. Nothing protects these shares until tomorrow. Sell by hand, or press “Run once now” in the Run tab.`)}</>}>
          {first && <Button size="sm" variant="outline" onClick={() => openTicket({ symbol: first, side: "sell" })}>{t("직접 팔기", "Sell by hand")}</Button>}
          <Button asChild size="sm" variant="ghost"><Link href={runLink(schedule)}>{t("운용 열기", "Open")}</Link></Button>
        </Row>
      );
    }
    case "lists_down": {
      const which = item.markets.length === 2 ? t("국내와 미국", "Korean and US") : item.markets[0] === "kr" ? t("국내", "Korean") : t("미국", "US");
      return (
        <Row title={t(`증권사에서 ${which} 주문 내역을 읽지 못하고 있습니다`, `The broker's ${which} order list cannot be read`)}
          detail={<><TimeCell iso={item.since} />{t("부터 읽지 못했습니다. 이 앱만 거래하는 동안에는 손절이 그대로 팝니다. 앱 밖에서 거래가 있으면, 내역을 다시 읽을 때까지 그 종목의 손절이 기다립니다.",
            ": not readable since. Stops still sell while only this app trades. After a trade outside the app, the stop of that stock waits until the list can be read again.")}{failed}</>}>
          {button(t("다시 확인", "Check again"), onRetry)}
        </Row>
      );
    }
    case "partly_guarded": {
      const { schedule, symbols, noticeIds } = item;
      return (
        <Row title={t("보유 주식의 일부만 전략이 지킵니다", "A strategy guards only part of a position")}
          detail={<><StockNames symbols={symbols} />{t(`: 계좌에 ‘${schedule.name}’ 전략이 산 것보다 많은 주식이 있습니다. 손절은 전략이 산 주식만 팔고, 나머지는 떨어져도 그대로 둡니다.`,
            `: the account holds more than “${schedule.name}” bought. Its stop sells only what it bought and leaves the rest alone, however far it falls.`)}{failed}</>}>
          <Button asChild size="sm" variant="outline"><Link href={runLink(schedule)}>{t("몇 주인지 보기", "See how many")}</Link></Button>
          {button(t("확인함", "Got it"), () => seen(noticeIds))}
        </Row>
      );
    }
    case "notice": {
      const { notice } = item;
      return (
        <Row title={<span lang="ko" data-original={locale === "en" ? "" : undefined}>{notice.title}</span>}
          detail={<><span lang="ko" data-original={locale === "en" ? "" : undefined}>{notice.message}</span> <TimeCell iso={notice.occurred_at_utc} />{failed}</>}>
          {button(t("확인함", "Got it"), () => seen([notice.notice_id]))}
        </Row>
      );
    }
    case "notices":
      return <NoticesItem notices={item.notices} failed={failed}>{button(item.notices.length > 1 ? t("모두 확인함", "Got them all") : t("확인함", "Got it"), () => seen(item.notices.map(({ notice_id }) => notice_id)))}</NoticesItem>;
    case "unguarded": case "sale_withheld": {
      const { schedule, symbols, kind } = item;
      const link = `/strategies/${encodeURIComponent(schedule.workflow_id)}`;
      const stocks = <StockNames symbols={symbols} />;
      return kind === "unguarded" ? (
        <Row title={t("손절이 지키지 않는 주식이 있습니다", "A stop does not protect some of your shares")}
          detail={<>{stocks}{t(`: ‘${schedule.name}’ 전략이 산 주식이 아니라서, 떨어져도 이 전략이 팔지 않습니다. 업데이트 전에는 함께 지켰습니다. 다시 지키게 하려면 규칙의 주문 비중 블록에서 ‘이 전략이 산 주식만 판다’를 끄세요. 그러면 직접 산 주식도 전략이 팝니다. 이 알림은 전략이 다음에 확인할 때 사라집니다.`,
            `: “${schedule.name}” did not buy these shares, so it no longer sells them when they fall. It guarded them before the update. To protect them again, turn off “Sell only shares this strategy bought” in the sizing block of the rule. The strategy then also sells shares you bought. This notice goes away at its next check.`)}</>}>
          <Button asChild size="sm" variant="outline"><Link href={`${link}?tab=rule`}>{t("규칙 열기", "Open the rule")}</Link></Button>
        </Row>
      ) : (
        <Row title={t("취소한 매도를 전략이 다시 내지 않고 있습니다", "A sale you cancelled is not repeated")}
          detail={<>{stocks}{t(`: ‘${schedule.name}’ 전략은 팔아야 한다고 보지만, 직접 취소한 매도라 그 장이 끝날 때까지 다시 내지 않습니다. 취소한 것이 손절이면 그동안 이 주식을 지키는 것이 없습니다. 지금 팔려면 운용 탭에서 ‘지금 한 번 실행’을 누르세요.`,
            `: “${schedule.name}” wants to sell, but you cancelled that sale, so it is not sent again until that session ends. If it was a stop-loss, nothing protects these shares meanwhile. To sell now, press “Run once now” in the Run tab.`)}</>}>
          <Button asChild size="sm" variant="outline"><Link href={`${link}?tab=run`}>{t("운용 열기", "Open")}</Link></Button>
        </Row>
      );
    }
    case "limits":
      return <LimitsItem near={item.near} />;
    case "watch": {
      const { watch } = item;
      const { condition } = watch;
      return (
        <Row title={condition.kind === "price"
            ? <><SymbolCell symbol={condition.symbol} />{t(`알림: ${formatAmount(condition.price, condition.symbol.exchange === "KRX" || condition.symbol.exchange === "NXT" ? "KRW" : "USD", locale)} ${condition.operator === "gte" ? "이상" : "이하"}에 도달했습니다`,
                `Alert: reached ${condition.operator === "gte" ? "at least" : "at most"} ${condition.price}`)}</>
            : t(`알림: ${condition.at}이 됐습니다`, `Alert: it is ${condition.at}`)}
          detail={<>
            {watch.last_triggered_at_utc && <TimeCell iso={watch.last_triggered_at_utc} />} {watch.note}{" "}
            {t("보낼 알림 채널이 없어 여기에만 보여줍니다.", "No notification channel is set up, so it only shows here.")}{failed}
          </>}>
          {button(t("확인하고 지우기", "Seen, remove"), async () => { await deleteWatch(watch.watch_id); onNotice(t("알림을 지웠습니다.", "The alert was removed.")); await onRetry(); })}
        </Row>
      );
    }
    default: {
      const _exhaustive: never = item;
      return _exhaustive;
    }
  }
}

const runLink = (schedule: StrategySchedule) => `/strategies/${encodeURIComponent(schedule.workflow_id)}?tab=run`;

function StockNames({ symbols }: { symbols: readonly SymbolId[] }) {
  return <span className="font-medium text-foreground">{symbols.map((symbol, index) => <Fragment key={symbolKey(symbol)}>{index > 0 && ", "}<SymbolLabel symbol={symbol} /></Fragment>)}</span>;
}

/** The newest alert in full, and the others by title until the owner opens them. */
function NoticesItem({ notices, failed, children }: { notices: readonly OwnerNotice[]; failed: ReactNode; children: ReactNode }) {
  const t = useCopy();
  const { locale } = useI18n();
  const [open, setOpen] = useState(false);
  const shown = open ? notices : notices.slice(0, 1);
  return (
    <Row title={notices.length === 1 ? t("확인하지 않은 알림이 있습니다", "There is a notice you have not read") : t(`확인하지 않은 알림이 ${notices.length}건 있습니다`, `${notices.length} notices you have not read`)}
      detail={<>
        <ul className="space-y-1" lang="ko" data-original={locale === "en" ? "" : undefined}>
          {shown.map((notice) => <li key={notice.notice_id}><span className="font-medium text-foreground">{notice.title}</span> <TimeCell iso={notice.occurred_at_utc} /><span className="block">{notice.message}</span></li>)}
        </ul>
        {notices.length > 1 && <button type="button" className="mt-1 underline underline-offset-2" aria-expanded={open} onClick={() => setOpen(!open)}>{open ? t("접기", "Show less") : t(`나머지 ${notices.length - 1}건 보기`, `Show ${notices.length - 1} more`)}</button>}
        {failed}
      </>}>
      {children}
    </Row>
  );
}

function LimitsItem({ near }: { near: NearLimit[] }) {
  const t = useCopy();
  const account = ({ currency }: NearLimit) => currency === "KRW" ? t("원화", "KRW") : t("달러", "USD");
  const name = (item: NearLimit): string => ({
    daily_loss: t(`${account(item)} 하루 손실`, `${account(item)} loss in a day`),
    drawdown: t(`${account(item)} 최고점 대비 하락`, `${account(item)} fall from peak`),
    symbol_weight: t(`${account(item)} 한 종목 비중`, `Weight of one symbol, ${account(item)}`),
  })[item.limit];
  const effect = ({ limit, reached, ...item }: NearLimit): string => limit === "symbol_weight"
    ? reached ? t("더 살 수 없음", "cannot be bought further") : t("닿으면 더 살 수 없음", "at the limit, no more buys")
    : reached ? t(`${account({ limit, reached, ...item })} 새 매수가 모두 막힘`, "all new buys are blocked") : t(`닿으면 ${account({ limit, reached, ...item })} 새 매수가 모두 막힘`, "at the limit, all new buys stop");
  const reached = near.some((item) => item.reached);
  return (
    <Row title={reached ? t("도달한 한도가 있습니다", "A limit has been reached") : t("한도에 가까워졌습니다", "Close to a limit")}
      detail={
        <ul className="sl-tabular space-y-0.5">
          {near.map((item) => (
            <li key={`${item.limit}-${item.currency}`} className="flex flex-wrap gap-x-2">
              <span>{name(item)} <strong className={`font-semibold ${item.reached ? "text-warning-text" : "text-foreground"}`}>{percent(item.observed, 2)}</strong> / {percent(item.cap, 2)}</span>
              {item.symbols.map((symbol) => <SymbolLabel key={symbolKey(symbol)} symbol={symbol} />)}
              <span>{effect(item)}</span>
            </li>
          ))}
          <li>{t("이 한도는 매수만 막고 매도는 막지 않습니다.", "These limits stop buys, not sells.")}</li>
        </ul>
      }>
      <Button asChild size="sm" variant="outline"><Link href="/settings?tab=limits">{t("한도 보기", "See limits")}</Link></Button>
    </Row>
  );
}
