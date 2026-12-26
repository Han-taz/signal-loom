"use client";

import { useState } from "react";

import { useTrading } from "@/components/frame/trading";
import {
  Alert, AlertDialog, AlertDialogContent, AlertDialogDescription, AlertDialogFooter, AlertDialogHeader,
  AlertDialogTitle, Button, Input, Label,
} from "@/components/ui";
import { useCopy, useI18n } from "@/design-system/i18n";
import { describeFailure } from "@/lib/plain-error";

export type HaltAction = "halt" | "resume";

/** Asks once, sends the change, and closes only after the server confirmed it (F.2). */
export function HaltDialog({ action, onClose }: { action: HaltAction | null; onClose: () => void }) {
  const { safety } = useTrading();
  const { locale, messages: { killSwitch: text } } = useI18n();
  const t = useCopy();
  const [reason, setReason] = useState("");
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const resume = action === "resume";

  function close() {
    setError(null);
    onClose();
  }

  async function confirm() {
    if (!action) return;
    setPending(true);
    setError(null);
    try {
      await safety.toggle(!resume, reason.trim() || (resume ? "operator-resume" : "operator-halt"));
      setReason("");
      close();
    } catch (failure) {
      const cause = describeFailure(failure, locale);
      setError(resume
        ? t(`재개를 확인하지 못했습니다. ${cause} 아직 정지 중일 수 있습니다. 다시 시도하세요.`,
            `Resuming is not confirmed. ${cause} Trading may still be halted. Try again.`)
        : t(`정지를 확인하지 못했습니다. ${cause} 아직 주문이 나갈 수 있습니다. 다시 시도하세요.`,
            `The halt is not confirmed. ${cause} Orders may still go out. Try again.`));
    } finally {
      setPending(false);
    }
  }

  return (
    <AlertDialog open={action !== null} onOpenChange={(open) => { if (!open && !pending) close(); }}>
      <AlertDialogContent>
        <AlertDialogHeader>
          <AlertDialogTitle>{resume ? text.dialogDisarmTitle : text.dialogActivateTitle}</AlertDialogTitle>
          <AlertDialogDescription>{resume ? text.dialogDisarmDesc : text.dialogActivateDesc}</AlertDialogDescription>
        </AlertDialogHeader>
        {!resume && (
          <p className="mt-2 text-sm text-foreground">
            {t("이미 증권사에 접수된 주문은 취소되지 않습니다. 아래 주문 탭에서 따로 취소하세요.",
              "Orders already at the broker are not cancelled. Cancel them in the Orders tab.")}
          </p>
        )}
        {resume && safety.halt.kind !== "halted" && (
          <p className="mt-2 text-sm text-warning-text">
            {t("지금 정지 중인지 서버에서 확인하지 못했습니다. 재개를 누르면 정지 중이든 아니든 거래할 수 있는 상태가 됩니다.",
              "The server did not say whether trading is halted now. Resuming allows trading either way.")}
          </p>
        )}
        <div className="mt-3 space-y-1.5">
          <Label htmlFor="kill-switch-reason">{text.auditReasonLabel}</Label>
          <Input id="kill-switch-reason" value={reason} onChange={(event) => setReason(event.target.value)}
            placeholder={resume ? text.reasonPlaceholderResume : text.reasonPlaceholderActivate} />
        </div>
        {error && <Alert role="alert" tone="error" className="mt-3">{error}</Alert>}
        <AlertDialogFooter>
          <Button variant="outline" disabled={pending} onClick={close}>{text.cancel}</Button>
          <Button disabled={pending} data-testid="kill-switch-confirm" onClick={() => void confirm()}>
            {pending ? text.submitting : resume ? text.confirmResume : text.confirmActivate}
          </Button>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  );
}
