"use client";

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
  Card,
  CardTitle,
  Input,
  Label,
} from "@/components/ui";
import { useI18n } from "@/design-system/i18n";
import type { KillSwitchState } from "@/lib/schemas";

interface KillSwitchControlProps {
  state: KillSwitchState | null;
  onToggle: (nextActive: boolean, reason: string) => Promise<void>;
}

/**
 * Global emergency Kill Switch control.
 * F.2: Never optimistically flips `active`; requires Radix AlertDialog confirmation
 * and waits for backend confirmation before updating displayed state.
 */
export function KillSwitchControl({ state, onToggle }: KillSwitchControlProps) {
  const { messages } = useI18n();
  const t = messages.killSwitch;

  const [open, setOpen] = useState(false);
  const [reason, setReason] = useState("");
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const isActive = state?.active ?? true;
  const targetActive = !isActive;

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
    <Card aria-label={t.regionLabel} tone={isActive ? "danger" : "success"}>
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="space-y-1">
          <CardTitle>{t.title}</CardTitle>
          <p
            data-testid="kill-switch-status"
            className={`flex items-center gap-2 text-base font-bold ${
              isActive ? "text-danger-text" : "text-success-text"
            }`}
          >
            {isActive ? (
              <ShieldAlert className="h-4 w-4 shrink-0" />
            ) : (
              <ShieldCheck className="h-4 w-4 shrink-0" />
            )}
            <span>
              {state === null
                ? t.statusUnknown
                : isActive
                  ? t.statusActive
                  : t.statusDisarmed}
            </span>
          </p>
          {state?.reason ? (
            <p className="text-xs text-muted-foreground">
              {t.reasonPrefix}: {state.reason}
            </p>
          ) : null}
        </div>

        <Button
          type="button"
          variant={isActive ? "secondary" : "danger"}
          disabled={state === null || pending}
          data-testid="kill-switch-trigger"
          onClick={() => {
            setError(null);
            setOpen(true);
          }}
        >
          {isActive ? t.resumeAction : t.activateAction}
        </Button>
      </div>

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
              disabled={pending}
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
    </Card>
  );
}
