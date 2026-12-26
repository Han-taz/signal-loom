"use client";

import { useCallback, useMemo, useState } from "react";

import { TimeCell } from "@/components/dock/cells";
import { SymbolLabel } from "@/components/frame/symbol-name";
import { useTrading } from "@/components/frame/trading";
import {
  changesBetween, LIMIT_FIELDS, MIN_REASON, NO_EDITS, reviewEdits, toInput, updateRequest,
  type LimitChange, type LimitEdits, type LimitField, type LimitReview,
} from "@/components/settings/limit-draft";
import { Panel } from "@/components/settings/Panel";
import { announceRiskChange } from "@/components/risk/RiskShieldPill";
import { dailyLoss, drawdown, symbolWeight } from "@/components/today/attention";
import { Button, ConfirmDialog, DataTable, EmptyState, Input, Label, ResourceView, type DataColumn } from "@/components/ui";
import { useCopy, useI18n } from "@/design-system/i18n";
import { compareDecimal, formatAmount, percent } from "@/lib/format";
import { RiskApiClient } from "@/lib/risk-api";
import type { RiskLimitsAuditEntry, RiskLimitsResponse } from "@/lib/risk-schemas";
import type { AccountSnapshot, Currency } from "@/lib/schemas";
import { resourceData, usePolledResource } from "@/lib/trading/resource";

function useLimitText() {
  const { locale } = useI18n();
  const t = useCopy();
  const names: Record<LimitChange["key"], string> = {
    max_order_notional_krw: t("한 번에 사는 금액 (국내)", "Per buy (Korea)"),
    max_order_notional_usd: t("한 번에 사는 금액 (미국)", "Per buy (US)"),
    max_symbol_weight: t("한 종목 비중", "Weight of one symbol"),
    max_daily_loss_pct: t("하루 손실", "Loss in a day"),
    max_drawdown_pct: t("최고점 대비 하락", "Fall from peak"),
    enforce_market_hours: t("정규장에만 주문", "Market hours only"),
  };
  const value = (key: LimitChange["key"], raw: string | boolean): string => {
    if (typeof raw === "boolean") return raw ? t("켜짐", "on") : t("꺼짐", "off");
    if (key === "max_order_notional_krw") return formatAmount(raw, "KRW", locale);
    if (key === "max_order_notional_usd") return formatAmount(raw, "USD", locale);
    return percent(raw);
  };
  return { names, value };
}

export function LimitsTab() {
  const t = useCopy();
  const risk = useMemo(() => new RiskApiClient(), []);
  const load = useCallback((signal: AbortSignal) => risk.getRiskLimits(signal), [risk]);
  const { resource, refresh } = usePolledResource(load, 0);
  const changed = async () => {
    announceRiskChange();
    await refresh();
  };
  return (
    <div className="space-y-4">
      <ResourceView resource={resource} label={t("위험 한도", "risk limits")} onRetry={() => void refresh()}>
        {(limits) => <>
          <LimitForm limits={limits} client={risk} onChanged={changed} />
          <PeakReset client={risk} onChanged={changed} />
          <LimitHistory entries={limits.audit_history} />
        </>}
      </ResourceView>
    </div>
  );
}

interface LimitFormProps { limits: RiskLimitsResponse; client: RiskApiClient; onChanged: () => Promise<void> }

function LimitForm({ limits, client, onChanged }: LimitFormProps) {
  const { account } = useTrading();
  const { names, value } = useLimitText();
  const t = useCopy();
  const [edits, setEdits] = useState<LimitEdits>(NO_EDITS);
  const [dialog, setDialog] = useState<"save" | "restore" | "undo" | null>(null);
  const [saved, setSaved] = useState<string | null>(null);
  const review = reviewEdits(limits, edits);
  const restore: LimitReview = useMemo(() => {
    const changes = changesBetween(limits.active, limits.defaults);
    return { problems: {}, changes, loosened: changes.some(({ loosened }) => loosened) };
  }, [limits]);
  /** The values before the newest change, for the limits that change touched. */
  const last = limits.audit_history[0];
  const undo: LimitReview = useMemo(() => {
    const touched = last ? changesBetween(last.before_config, last.after_config).map(({ key }) => key) : [];
    const changes = last ? changesBetween(limits.active, last.before_config).filter(({ key }) => touched.includes(key)) : [];
    return { problems: {}, changes, loosened: changes.some(({ loosened }) => loosened) };
  }, [last, limits.active]);
  const undoText = undo.changes.map(({ key, before, after }) => `${names[key]} ${value(key, before)} → ${value(key, after)}`).join(", ");
  const shown = { save: review, restore, undo }[dialog ?? "save"];
  const snapshot = resourceData(account);
  const hours = edits.marketHours ?? limits.active.enforce_market_hours;

  function edit(next: Partial<LimitEdits>) {
    setSaved(null);
    setEdits((current) => ({ ...current, ...next }));
  }
  async function apply(reason: string) {
    if (dialog === "restore") await client.resetRiskLimits(reason.trim() || "reset-to-defaults");
    else await client.updateRiskLimits(updateRequest(shown.changes, reason));
    setEdits(NO_EDITS);
    setSaved(t("서버가 새 한도를 적용했습니다.", "The server applied the new limits."));
    await onChanged();
  }

  return (
    <Panel title={t("위험 한도", "Risk limits")}
      hint={limits.active.enforce_market_hours
        ? t("금액, 비중, 손실 한도는 매수만 막습니다. 매도는 정규장이 아닐 때와 전체 정지 중에 막힙니다.", "Amount, weight and loss limits stop buys only. Sells are blocked outside market hours and while trading is halted.")
        : t("금액, 비중, 손실 한도는 매수만 막습니다. 매도는 전체 정지 중에만 막힙니다.", "Amount, weight and loss limits stop buys only. Sells are blocked only while trading is halted.")}>
      <form onSubmit={(event) => { event.preventDefault(); if (review.changes.length > 0 && Object.keys(review.problems).length === 0) setDialog("save"); }}>
        <table className="sl-data-table" aria-label={t("위험 한도", "Risk limits")}>
          <thead><tr>
            <th scope="col">{t("한도", "Limit")}</th><th scope="col">{t("지금 사용", "Used now")}</th><th scope="col">{t("적용 중", "In force")}</th>
            <th scope="col">{t("새 값", "New value")}</th><th scope="col">{t("기본값", "Default")}</th><th scope="col">{t("넘을 수 없는 최대", "Ceiling")}</th>
          </tr></thead>
          <tbody>
            {LIMIT_FIELDS.map((field) => {
              const problem = review.problems[field.key];
              const id = `limit-${field.key}`;
              return (
                <tr key={field.key}>
                  <td data-title><label htmlFor={id} className="font-medium">{names[field.key]}</label></td>
                  <td data-label={t("지금 사용", "Used now")}><Usage field={field} account={snapshot} cap={limits.active[field.key]} /></td>
                  <td data-label={t("적용 중", "In force")} data-testid={`active-${field.key}`}>{value(field.key, limits.active[field.key])}</td>
                  <td data-label={t("새 값", "New value")} className="max-[759px]:col-span-2">
                    <span className="inline-flex flex-wrap items-center gap-1.5 py-1">
                      <Input id={id} inputMode="decimal" className="h-7 w-32 text-right" autoComplete="off" aria-invalid={problem !== undefined} aria-describedby={problem && `${id}-problem`}
                        value={edits.numbers[field.key] ?? toInput(field, limits.active[field.key])}
                        onChange={({ target }) => edit({ numbers: { ...edits.numbers, [field.key]: target.value } })} />
                      <span className="w-4 text-xs text-muted-foreground">{field.unit === "KRW" ? t("원", "₩") : field.unit === "USD" ? "$" : "%"}</span>
                      {problem && <span id={`${id}-problem`} role="alert" className="text-xs text-warning-text">{problem === "over_ceiling" ? t("최대를 넘었습니다", "Over the ceiling") : t("0보다 큰 숫자를 넣으세요", "Enter a number above 0")}</span>}
                    </span>
                  </td>
                  <td data-label={t("기본값", "Default")} className="text-muted-foreground">{value(field.key, limits.defaults[field.key])}</td>
                  <td data-label={t("넘을 수 없는 최대", "Ceiling")} className="text-muted-foreground">{value(field.key, limits.hard_bounds[field.ceiling])}</td>
                </tr>
              );
            })}
            <tr>
              <td data-title className="font-medium">{names.enforce_market_hours}</td>
              <td data-label={t("지금 사용", "Used now")} className="text-muted-foreground">—</td>
              <td data-label={t("적용 중", "In force")}>{value("enforce_market_hours", limits.active.enforce_market_hours)}</td>
              <td data-label={t("새 값", "New value")} className="max-[759px]:col-span-2">
                <label className="inline-flex items-center gap-2 py-1">
                  <input type="checkbox" checked={hours} disabled={limits.hard_bounds.market_hours_locked_true} onChange={({ target }) => edit({ marketHours: target.checked })} />
                  {limits.hard_bounds.market_hours_locked_true ? t("실전에서는 끌 수 없습니다", "Cannot be turned off in live mode") : t("정규장이 아니면 매수와 매도를 모두 거절", "Refuse buys and sells outside hours")}
                </label>
              </td>
              <td data-label={t("기본값", "Default")} className="text-muted-foreground">{value("enforce_market_hours", limits.defaults.enforce_market_hours)}</td>
              <td data-label={t("넘을 수 없는 최대", "Ceiling")} className="text-muted-foreground">—</td>
            </tr>
          </tbody>
        </table>
        <div className="flex flex-wrap items-center gap-2 p-3">
          <Button type="submit" data-testid="limits-save" disabled={review.changes.length === 0 || Object.keys(review.problems).length > 0}>{t("바꿀 내용 확인", "Review changes")}</Button>
          <Button type="button" variant="ghost" disabled={edits === NO_EDITS} onClick={() => setEdits(NO_EDITS)}>{t("입력 취소", "Discard typing")}</Button>
          {last && undo.changes.length > 0 && <Button type="button" variant="ghost" data-testid="limits-undo" title={undoText} onClick={() => { setSaved(null); setDialog("undo"); }}>{t("마지막 변경 되돌리기", "Undo the last change")}</Button>}
          <Button type="button" variant="outline" className="ml-auto" data-testid="limits-restore" disabled={restore.changes.length === 0} onClick={() => { setSaved(null); setDialog("restore"); }}>{t("기본값으로 되돌리기", "Restore defaults")}</Button>
          {saved && <p role="status" className="basis-full text-xs text-success-text">{saved}</p>}
        </div>
      </form>
      <ReasonDialog open={dialog !== null} onClose={() => setDialog(null)} loosened={shown.loosened} onConfirm={apply}
        title={dialog === "restore" ? t("기본 한도로 되돌립니다", "Restore the default limits") : dialog === "undo" ? t("마지막 변경을 되돌립니다", "Undo the last change") : shown.loosened ? t("한도를 느슨하게 바꿉니다", "Loosen the limits") : t("한도를 바꿉니다", "Change the limits")}
        description={shown.loosened ? t("더 큰 손실이 날 수 있습니다. 이유를 적어야 저장되고, 아래 변경 기록에 남습니다.", "Larger losses become possible. A reason is required and stays in the change log.")
          : t("서버가 확인하면 바로 적용되고 변경 기록에 남습니다.", "It applies once the server confirms, and stays in the change log.")}>
        <ul className="sl-tabular mt-3 space-y-1 text-sm">
          {shown.changes.map((change) => (
            <li key={change.key} className="flex flex-wrap justify-between gap-x-4">
              <span>{names[change.key]}</span>
              <span>{value(change.key, change.before)} → <strong className={change.loosened ? "text-warning-text" : undefined}>{value(change.key, change.after)}</strong> <span className="text-xs text-muted-foreground">{change.loosened ? t("느슨해짐", "looser") : t("엄격해짐", "stricter")}</span></span>
            </li>
          ))}
        </ul>
      </ReasonDialog>
    </Panel>
  );
}

/** How much of a limit the account uses. Per-buy limits have no running use. */
function Usage({ field, account, cap }: { field: LimitField; account: AccountSnapshot | null; cap: string }) {
  const t = useCopy();
  if (field.key === "max_order_notional_krw" || field.key === "max_order_notional_usd") return <span className="text-muted-foreground">{t("주문마다 검사", "checked per order")}</span>;
  if (!account) return <span className="text-warning-text">{t("계좌 확인 안 됨", "account unknown")}</span>;
  if (field.key === "max_symbol_weight") {
    const top = account.positions.flatMap((position) => {
      const weight = symbolWeight(position, account);
      return weight === null ? [] : [{ position, weight }];
    }).sort((a, b) => compareDecimal(b.weight, a.weight))[0];
    return top ? <span className="inline-flex items-baseline gap-1.5" title={t("같은 통화 자산에서 가장 큰 종목의 비중", "The largest holding within its currency")}><Used observed={top.weight} cap={cap} /><SymbolLabel symbol={top.position.symbol} /></span> : <span className="text-muted-foreground">{t("보유 없음", "nothing held")}</span>;
  }
  const measure = field.key === "max_daily_loss_pct" ? dailyLoss : drawdown;
  return (
    <span className="inline-flex flex-wrap gap-x-3">
      {(["KRW", "USD"] as const).map((currency) => {
        const balance = account.balances[currency];
        return balance && <span key={currency}><span className="text-xs text-muted-foreground">{currency === "KRW" ? t("원화", "KRW") : t("달러", "USD")}</span> <Used observed={measure(balance)} cap={cap} /></span>;
      })}
    </span>
  );
}

const Used = ({ observed, cap }: { observed: string; cap: string }) => (
  <span className={compareDecimal(observed, cap) >= 0 ? "font-medium text-warning-text" : undefined}>{percent(observed, 2)}</span>
);

interface ReasonDialogProps {
  open: boolean;
  onClose: () => void;
  title: string;
  description: string;
  /** A looser setting needs a written reason. The server checks it too. */
  loosened: boolean;
  onConfirm: (reason: string) => Promise<void>;
  children?: React.ReactNode;
}

function ReasonDialog({ open, onClose, title, description, loosened, onConfirm, children }: ReasonDialogProps) {
  const t = useCopy();
  const [reason, setReason] = useState("");
  const close = () => { setReason(""); onClose(); };
  return (
    <ConfirmDialog open={open} onOpenChange={(next) => { if (!next) close(); }} title={title} description={description} confirmLabel={t("적용", "Apply")}
      confirmDisabled={loosened && reason.trim().length < MIN_REASON} onConfirm={() => onConfirm(reason)}>
      {children}
      <div className="mt-3 space-y-1">
        <Label htmlFor="limit-reason">{loosened ? t(`이유 (필수, ${MIN_REASON}자 이상)`, `Reason (required, ${MIN_REASON} characters or more)`) : t("이유 (선택)", "Reason (optional)")}</Label>
        <Input id="limit-reason" value={reason} maxLength={256} onChange={({ target }) => setReason(target.value)} />
      </div>
    </ConfirmDialog>
  );
}

function PeakReset({ client, onChanged }: Omit<LimitFormProps, "limits">) {
  const { account, refreshBook } = useTrading();
  const { locale } = useI18n();
  const t = useCopy();
  const [target, setTarget] = useState<Currency | null>(null);
  const [done, setDone] = useState<string | null>(null);
  return (
    <Panel title={t("최고점 다시 잡기", "Reset the peak")}
      hint={t("입금하거나 출금한 뒤에 씁니다. 출금은 손실처럼 보여서 '최고점 대비 하락' 한도에 걸릴 수 있습니다.", "Use it after a deposit or withdrawal. A withdrawal looks like a loss and can hit the fall-from-peak limit.")}>
      <div className="divide-y divide-border">
        <ResourceView resource={account} label={t("계좌", "account")} onRetry={() => void refreshBook()}>
          {({ balances }) => (["KRW", "USD"] as const).map((currency) => {
            const balance = balances[currency];
            const name = currency === "KRW" ? t("원화", "KRW") : t("달러", "USD");
            return (
              <div key={currency} className="sl-tabular flex flex-wrap items-center gap-x-4 gap-y-1 px-3 py-2 text-sm">
                <span className="w-10 font-medium">{name}</span>
                {balance ? <>
                  <span className="flex-1">{t("최고점", "Peak")} {formatAmount(balance.peak_equity, currency, locale)} · {t("지금", "now")} {formatAmount(balance.total_equity, currency, locale)} · {t("하락", "down")} {percent(drawdown(balance), 2)}</span>
                  <Button size="sm" variant="outline" data-testid={`peak-reset-${currency}`} onClick={() => { setDone(null); setTarget(currency); }}>{t(`${name} 최고점 다시 잡기`, `Reset ${name} peak`)}</Button>
                </> : <span className="text-muted-foreground">{t("계좌 정보 없음", "No account data")}</span>}
              </div>
            );
          })}
        </ResourceView>
        {done && <p role="status" className="px-3 py-2 text-xs text-success-text">{done}</p>}
      </div>
      <ReasonDialog open={target !== null} onClose={() => setTarget(null)} loosened title={t("지금 자산을 새 최고점으로 정합니다", "Make today's equity the new peak")}
        description={t("그동안의 하락과 하루 손실이 0부터 다시 계산됩니다. 손실 때문에 막힌 매수도 풀리므로, 실제 손실이라면 누르지 마세요.",
          "The fall and today's loss start again from zero. This also unblocks buys that a loss had stopped, so do not use it for a real loss.")}
        onConfirm={async (reason) => {
          if (!target) return;
          await client.resetAccountHwm(target, reason.trim());
          setDone(t("서버가 최고점을 다시 잡았습니다.", "The server reset the peak."));
          await Promise.all([refreshBook(), onChanged()]);
        }} />
    </Panel>
  );
}

/** What the server writes when the user gave no reason. */
const SERVER_REASONS: ReadonlySet<string> = new Set(["reset-to-defaults", "tightened-risk-limits"]);

function LimitHistory({ entries }: { entries: readonly RiskLimitsAuditEntry[] }) {
  const { names, value } = useLimitText();
  const t = useCopy();
  const summary = (entry: RiskLimitsAuditEntry) =>
    changesBetween(entry.before_config, entry.after_config).map(({ key, before, after }) => `${names[key]} ${value(key, before)} → ${value(key, after)}`).join(", ");
  const columns: DataColumn<RiskLimitsAuditEntry>[] = [
    { id: "time", header: t("시각", "Time"), cell: ({ changed_at_utc }) => <TimeCell iso={changed_at_utc} />, compare: (a, b) => a.changed_at_utc.localeCompare(b.changed_at_utc) },
    { id: "kind", header: t("구분", "Kind"), cell: ({ action, loosened }) => `${action === "reset" ? t("기본값 복원", "Restored") : t("변경", "Changed")}, ${loosened ? t("느슨해짐", "looser") : t("엄격해짐", "stricter")}` },
    { id: "what", title: true, header: t("바뀐 한도", "Limits"), cell: (row) => summary(row) || t("바뀐 값 없음", "No value changed") },
    { id: "reason", header: t("이유", "Reason"), grow: true, cell: ({ reason }) => reason && !SERVER_REASONS.has(reason) ? <span title={reason}>{reason}</span> : "—" },
  ];
  return (
    <Panel title={t("변경 기록", "Change log")} count={entries.length}>
      <div className="overflow-x-auto">
        <DataTable label={t("한도 변경 기록", "Limit changes")} rows={entries} columns={columns} rowKey={({ audit_id }) => audit_id}
          empty={<EmptyState title={t("아직 바꾼 적이 없습니다", "No changes yet")} />} />
      </div>
    </Panel>
  );
}
