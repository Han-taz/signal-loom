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
      setError(
        err instanceof Error ? err.message : "Failed to update Kill Switch",
      );
    } finally {
      setPending(false);
    }
  }

  return (
    <Card aria-label="Global Kill Switch" tone={isActive ? "danger" : "success"}>
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="space-y-1">
          <CardTitle>Global Kill Switch</CardTitle>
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
                ? "UNKNOWN (FAIL-CLOSED)"
                : isActive
                  ? "ACTIVE — ALL NEW ORDERS BLOCKED"
                  : "DISARMED — RISK ENGINE ARMED"}
            </span>
          </p>
          {state?.reason ? (
            <p className="text-xs text-muted-foreground">
              Reason: {state.reason}
            </p>
          ) : null}
        </div>

        <Button
          type="button"
          variant={isActive ? "secondary" : "danger"}
          disabled={state === null || pending}
          onClick={() => {
            setError(null);
            setOpen(true);
          }}
        >
          {isActive ? "Resume Trading..." : "Activate Kill Switch..."}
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
              {targetActive
                ? "Activate Global Kill Switch?"
                : "Disarm Global Kill Switch?"}
            </AlertDialogTitle>
            <AlertDialogDescription>
              {targetActive
                ? "Confirm blocking all new order submissions across all strategies?"
                : "Confirm disarming Kill Switch and re-enabling risk-gated order submission?"}
            </AlertDialogDescription>
          </AlertDialogHeader>

          <div className="mt-3 space-y-1.5">
            <Label htmlFor="kill-switch-reason">Audit reason</Label>
            <Input
              id="kill-switch-reason"
              type="text"
              value={reason}
              onChange={(e) => setReason(e.target.value)}
              placeholder={
                targetActive ? "e.g. unexpected volatility" : "e.g. verified healthy"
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
              Cancel
            </Button>
            <Button
              type="button"
              variant={targetActive ? "danger" : "success"}
              disabled={pending}
              onClick={() => void handleConfirm()}
            >
              {pending
                ? "Submitting..."
                : targetActive
                  ? "Confirm Activate Kill Switch"
                  : "Confirm Resume Trading"}
            </Button>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </Card>
  );
}
