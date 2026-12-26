"use client";

import { useState, type ReactNode } from "react";

import { Alert } from "@/components/ui/alert";
import {
  AlertDialog, AlertDialogContent, AlertDialogDescription, AlertDialogFooter, AlertDialogHeader, AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Button } from "@/components/ui/button";
import { useCopy } from "@/design-system/i18n";
import { describeFailure } from "@/lib/plain-error";

interface ConfirmDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  title: string;
  /** Says what happens and what does not. */
  description: ReactNode;
  confirmLabel: string;
  /** For a dialog about a cancellation, where "Cancel" would mean both answers. */
  dismissLabel?: string;
  /** Closes the dialog when it resolves. A rejection stays open and shows the message. */
  onConfirm: () => Promise<void> | void;
  /** Set while a required answer in `children` is missing. */
  confirmDisabled?: boolean;
  children?: ReactNode;
}

export function ConfirmDialog({ open, onOpenChange, title, description, confirmLabel, dismissLabel, onConfirm, confirmDisabled, children }: ConfirmDialogProps) {
  const t = useCopy();
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string | null>(null);

  function change(next: boolean) {
    if (pending) return;
    setError(null);
    onOpenChange(next);
  }

  async function confirm() {
    setPending(true);
    setError(null);
    try {
      await onConfirm();
      onOpenChange(false);
    } catch (failure) {
      setError(describeFailure(failure));
    } finally {
      setPending(false);
    }
  }

  return (
    <AlertDialog open={open} onOpenChange={change}>
      <AlertDialogContent>
        <AlertDialogHeader>
          <AlertDialogTitle>{title}</AlertDialogTitle>
          <AlertDialogDescription asChild><div>{description}</div></AlertDialogDescription>
        </AlertDialogHeader>
        {children}
        {error && <Alert role="alert" tone="error" className="mt-3">{error}</Alert>}
        <AlertDialogFooter>
          <Button variant="outline" disabled={pending} onClick={() => change(false)}>{dismissLabel ?? t("취소", "Cancel")}</Button>
          <Button disabled={pending || confirmDisabled} data-testid="confirm-dialog-confirm" onClick={() => void confirm()}>
            {pending ? t("처리 중", "Working") : confirmLabel}
          </Button>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  );
}
