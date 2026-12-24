"use client";

import * as AlertDialogPrimitive from "@radix-ui/react-alert-dialog";
import { useCallback, useState, type ComponentPropsWithoutRef, type HTMLAttributes } from "react";

import { cn } from "@/lib/utils";

export const AlertDialog = AlertDialogPrimitive.Root;
export const AlertDialogTrigger = AlertDialogPrimitive.Trigger;
export const AlertDialogPortal = AlertDialogPrimitive.Portal;
export const AlertDialogAction = AlertDialogPrimitive.Action;
export const AlertDialogCancel = AlertDialogPrimitive.Cancel;

export function AlertDialogOverlay({
  className,
  ...props
}: ComponentPropsWithoutRef<typeof AlertDialogPrimitive.Overlay>) {
  return (
    <AlertDialogPrimitive.Overlay
      className={cn("fixed inset-0 z-50 bg-overlay backdrop-blur-xs", className)}
      {...props}
    />
  );
}

export function AlertDialogContent({
  className,
  ...props
}: ComponentPropsWithoutRef<typeof AlertDialogPrimitive.Content>) {
  // A modal <dialog> sits in the browser top layer and makes everything outside it
  // inert, so an alert opened from inside one must portal into that <dialog>.
  const [container, setContainer] = useState<HTMLElement | null>(null);
  const resolveContainer = useCallback((anchor: HTMLSpanElement | null) => {
    if (anchor) setContainer(anchor.closest("dialog") ?? document.body);
  }, []);

  return (
    <>
      <span ref={resolveContainer} hidden />
      {container ? (
        <AlertDialogPortal container={container}>
          <AlertDialogOverlay />
          <AlertDialogPrimitive.Content
            className={cn(
              "fixed top-1/2 left-1/2 z-50 max-h-[calc(100dvh-2rem)] w-[calc(100%-2rem)] max-w-md -translate-x-1/2 -translate-y-1/2 rounded-lg border border-border-strong overflow-y-auto bg-surface p-5 shadow-xl focus:outline-none",
              className,
            )}
            {...props}
          />
        </AlertDialogPortal>
      ) : null}
    </>
  );
}

export function AlertDialogHeader({
  className,
  ...props
}: HTMLAttributes<HTMLDivElement>) {
  return <div className={cn("space-y-1.5", className)} {...props} />;
}

export function AlertDialogFooter({
  className,
  ...props
}: HTMLAttributes<HTMLDivElement>) {
  return (
    <div
      className={cn("mt-4 flex items-center justify-end gap-2", className)}
      {...props}
    />
  );
}

export function AlertDialogTitle({
  className,
  ...props
}: ComponentPropsWithoutRef<typeof AlertDialogPrimitive.Title>) {
  return (
    <AlertDialogPrimitive.Title
      className={cn("text-base font-semibold text-foreground", className)}
      {...props}
    />
  );
}

export function AlertDialogDescription({
  className,
  ...props
}: ComponentPropsWithoutRef<typeof AlertDialogPrimitive.Description>) {
  return (
    <AlertDialogPrimitive.Description
      className={cn("text-sm text-muted-foreground", className)}
      {...props}
    />
  );
}
