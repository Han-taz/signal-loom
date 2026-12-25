"use client";

import { Button as Action } from "@astryxdesign/core/Button";
import { ShieldAlert, ShieldCheck } from "lucide-react";
import { useState } from "react";

import {
  Alert,
  AlertDialog,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
  Button,
  Input,
  Label,
} from "@/components/ui";
import { useI18n } from "@/design-system/i18n";
import type { KillSwitchState } from "@/lib/schemas";

interface KillSwitchControlProps {
  unverified: boolean;
  state: KillSwitchState | null;
  onToggle: (nextActive: boolean, reason: string) => Promise<void>;
}

/**
 * Global emergency Kill Switch control.
 * A halt is always available. A resume needs a verified "halted" status.
 * F.2: Never optimistically flips `active`; requires Radix AlertDialog confirmation
 * and waits for backend confirmation before updating displayed state.
 */
export function KillSwitchControl({ state, unverified, onToggle }: KillSwitchControlProps) {
  const { messages } = useI18n();
  const t = messages.killSwitch;

  const [open, setOpen] = useState(false);
  const [reason, setReason] = useState("");
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const isActive = state?.active ?? true;
  const canResume = state?.active === true && !unverified;
  const [targetActive, setTargetActive] = useState(true);
  const summary = !state ? t.statusUnknown : isActive ? t.statusActive : t.statusDisarmed;
  const short = unverified ? messages.workspace.unknown : isActive ? messages.workspace.halted : messages.workspace.normal;

  async function handleConfirm() {
    setPending(true);
    setError(null);
    try {
      await onToggle(
        targetActive,
        reason.trim() || (targetActive ? "operator-halt" : "operator-resume"),
      );
      setOpen(false);
      setReason("");
    } catch (err) {
      setError(err instanceof Error ? err.message : t.defaultError);
    } finally {
      setPending(false);
    }
  }

  return (
    <div className="flex items-center gap-3" aria-label={t.regionLabel}>
      <div data-testid="kill-switch-status" title={`${summary} ${state?.reason ?? ""}`}
        className={`flex items-center gap-1.5 text-xs font-semibold ${unverified ? "text-warning-text" : isActive ? "text-danger-text" : "text-success-text"}`}>
        {isActive || unverified ? <ShieldAlert size={17} /> : <ShieldCheck size={17} />}
        <span>{short}</span>
        <span className="sr-only">{summary}</span>
      </div>
      <Action size="sm" variant={canResume ? "secondary" : "destructive"}
        label={canResume ? t.resumeAction : t.activateAction}
        isDisabled={pending} data-testid="kill-switch-trigger"
        onClick={() => {
          setError(null);
          setTargetActive(!canResume);
          setOpen(true);
        }} />

      <AlertDialog
        open={open}
        onOpenChange={(nextOpen) => {
          if (!pending) {
            setOpen(nextOpen);
            if (!nextOpen) {
              setError(null);
            }
          }
        }}
      >
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>
              {targetActive ? t.dialogActivateTitle : t.dialogDisarmTitle}
            </AlertDialogTitle>
            <AlertDialogDescription>
              {targetActive ? t.dialogActivateDesc : t.dialogDisarmDesc}
            </AlertDialogDescription>
          </AlertDialogHeader>

          <div className="mt-3 space-y-1.5">
            <Label htmlFor="kill-switch-reason">{t.auditReasonLabel}</Label>
            <Input
              id="kill-switch-reason"
              type="text"
              value={reason}
              onChange={(e) => setReason(e.target.value)}
              placeholder={
                targetActive
                  ? t.reasonPlaceholderActivate
                  : t.reasonPlaceholderResume
              }
            />
          </div>

          {error ? (
            <Alert role="alert" tone="error" className="mt-3">
              {error}
            </Alert>
          ) : null}

          <AlertDialogFooter>
            <Button
              type="button"
              variant="outline"
              disabled={pending}
              onClick={() => {
                setOpen(false);
                setError(null);
              }}
            >
              {t.cancel}
            </Button>
            <Button
              type="button"
              variant={targetActive ? "danger" : "success"}
              disabled={pending || (!targetActive && !canResume)}
              data-testid="kill-switch-confirm"
              onClick={() => void handleConfirm()}
            >
              {pending
                ? t.submitting
                : targetActive
                  ? t.confirmActivate
                  : t.confirmResume}
            </Button>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </div>
  );
}
