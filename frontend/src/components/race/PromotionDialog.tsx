"use client";

import { Check, X } from "lucide-react";
import { useState } from "react";

import { canPromote } from "@/components/race/RaceTable";
import { Alert, AlertDialog, AlertDialogContent, AlertDialogDescription, AlertDialogFooter, AlertDialogHeader, AlertDialogTitle, Button, Select } from "@/components/ui";
import { useCopy, useI18n } from "@/design-system/i18n";
import { roundDecimal, signedPercent } from "@/lib/format";
import { describeFailure } from "@/lib/plain-error";
import { fallText, points } from "@/lib/quant-text";
import type { GateCheckResult, ShadowEntryView } from "@/lib/shadow-schemas";

interface PromotionDialogProps {
  entry: ShadowEntryView | null;
  onClose: () => void;
  onPromote: (entry: ShadowEntryView, policy: "APPROVAL_REQUIRED" | "AUTO") => Promise<void>;
}

/** The five conditions with what was observed, and the permission the schedule would get. */
export function PromotionDialog({ entry, onClose, onPromote }: PromotionDialogProps) {
  const t = useCopy();
  const { locale, messages: { autopilot } } = useI18n();
  const [policy, setPolicy] = useState<"APPROVAL_REQUIRED" | "AUTO">("APPROVAL_REQUIRED");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  if (!entry) return null;
  const ready = canPromote(entry);

  function describe({ gate_id, observed, threshold, label_ko, detail }: GateCheckResult): [name: string, value: string] {
    const seen = observed ?? "0";
    const need = threshold ?? "0";
    switch (gate_id) {
      case "min_trading_days": return [t("관찰한 거래일", "Trading days observed"), t(`${roundDecimal(seen, 0)}일 / ${roundDecimal(need, 0)}일`, `${roundDecimal(seen, 0)} / ${roundDecimal(need, 0)}`)];
      case "max_drawdown": return [t("최대 낙폭", "Largest fall"), t(`${fallText(seen, 2)}, 한도 ${fallText(need, 0)}`, `${fallText(seen, 2)}, limit ${fallText(need, 0)}`)];
      case "min_closed_trades": return [t("끝난 거래", "Closed trades"), t(`${roundDecimal(seen, 0)}회 / ${roundDecimal(need, 0)}회`, `${roundDecimal(seen, 0)} / ${roundDecimal(need, 0)}`)];
      case "positive_net_return": return [t("비용 뺀 수익", "Return after costs"), t(`${signedPercent(seen)}, ${signedPercent(need)} 초과`, `${signedPercent(seen)}, above ${signedPercent(need)}`)];
      case "version_integrity": return [t("규칙 변경이나 오류 없음", "No edit and no error"), locale === "ko" ? detail : ""];
      case "beat_benchmark": return [t("그냥 보유한 것보다 나은 수익", "Better than holding"), observed === null ? "—" : points(seen)];
      default: return [locale === "ko" ? label_ko : gate_id, detail];
    }
  }
  function close() {
    if (busy) return;
    setError(null);
    setPolicy("APPROVAL_REQUIRED");
    onClose();
  }
  async function promote(target: ShadowEntryView) {
    setBusy(true);
    setError(null);
    try {
      await onPromote(target, policy);
      onClose();
    } catch (failure) {
      setError(describeFailure(failure));
    } finally {
      setBusy(false);
    }
  }
  return (
    <AlertDialog open onOpenChange={(open) => { if (!open) close(); }}>
      <AlertDialogContent>
        <AlertDialogHeader>
          <AlertDialogTitle>{ready ? t(`‘${entry.workflow_name}’를 운용으로 넘기기`, `Promote “${entry.workflow_name}”`) : t(`‘${entry.workflow_name}’를 운용으로 넘기는 조건`, `Conditions for “${entry.workflow_name}”`)}</AlertDialogTitle>
          <AlertDialogDescription>{t("넘기면 이 전략의 일정을 만들어 모의투자 계좌에서 운용합니다. 모의와 실전 모드를 바꾸지는 않습니다.", "Promotion creates a schedule that runs it on the paper account. It never changes between paper and live.")}</AlertDialogDescription>
        </AlertDialogHeader>
        <ul className="my-3 divide-y divide-border border-y border-border text-sm">
          {entry.graduation.checks.map((check) => {
            const [name, value] = describe(check);
            return (
              <li key={check.gate_id} data-testid={`gate-${check.gate_id}`} className="flex items-center gap-2 py-1.5">
                {check.passed ? <Check size={15} className="shrink-0 text-success-text" aria-hidden /> : <X size={15} className={`shrink-0 ${check.required ? "text-warning-text" : "text-muted-foreground"}`} aria-hidden />}
                <span>{name}{!check.required && <span className="text-muted-foreground"> {t("(참고)", "(for information)")}</span>}</span>
                <span className="sl-tabular ml-auto text-right text-muted-foreground">{value} <span className="font-medium text-foreground">{check.passed ? t("충족", "met") : t("미달", "not met")}</span></span>
              </li>
            );
          })}
        </ul>
        {ready && (
          <label className="block space-y-1 text-xs text-muted-foreground">{t("주문 권한", "Permission")}
            <Select value={policy} disabled={busy} onChange={({ target }) => setPolicy(target.value === "AUTO" ? "AUTO" : "APPROVAL_REQUIRED")}>
              <option value="APPROVAL_REQUIRED">{autopilot.policies.APPROVAL_REQUIRED} {t("(권장)", "(recommended)")}</option><option value="AUTO">{autopilot.policies.AUTO}</option>
            </Select>
          </label>
        )}
        {error && <Alert role="alert" tone="error" className="mt-3">{t("운용으로 넘기지 못했습니다", "Could not promote")}: {error}</Alert>}
        <AlertDialogFooter>
          <Button variant="outline" disabled={busy} onClick={close}>{ready ? t("취소", "Cancel") : t("닫기", "Close")}</Button>
          {ready && <Button disabled={busy} onClick={() => void promote(entry)}>{busy ? t("넘기는 중", "Promoting") : t("모의 운용 시작", "Promote and run on paper")}</Button>}
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  );
}
