"use client";

import { Inbox, LoaderCircle, TriangleAlert } from "lucide-react";
import type { ReactNode } from "react";

import { Button } from "@/components/ui/button";
import { useCopy, useI18n } from "@/design-system/i18n";
import type { Resource } from "@/lib/trading/resource";

interface StateProps {
  title: string;
  /** What to do next, or why this is so. */
  detail?: ReactNode;
  action?: ReactNode;
}

function StateBox({ icon, title, detail, action, role }: StateProps & { icon: ReactNode; role?: "alert" | "status" }) {
  return (
    <div role={role} className="flex min-h-24 flex-col items-center justify-center gap-1.5 px-4 py-6 text-center">
      {icon}
      <p className="text-sm font-medium text-foreground">{title}</p>
      {detail && <p className="max-w-md text-xs text-muted-foreground">{detail}</p>}
      {action && <div className="mt-1.5">{action}</div>}
    </div>
  );
}

/** The read worked and there is nothing. Never use it for a failed read. */
export function EmptyState(props: StateProps) {
  return <StateBox icon={<Inbox size={18} className="text-muted-foreground" aria-hidden />} {...props} />;
}

export function LoadingState({ title }: { title: string }) {
  return (
    <StateBox role="status" title={title}
      icon={<LoaderCircle size={18} className="animate-spin text-muted-foreground" aria-hidden />} />
  );
}

export function ErrorState({ title, detail, onRetry }: { title: string; detail?: ReactNode; onRetry?: () => void }) {
  const t = useCopy();
  return (
    <StateBox role="alert" title={title} detail={detail}
      icon={<TriangleAlert size={18} className="text-warning" aria-hidden />}
      action={onRetry && <Button size="sm" variant="outline" onClick={onRetry}>{t("다시 시도", "Retry")}</Button>} />
  );
}

/** One line above old data. Says when it was last right. */
export function StaleNotice({ loadedAt, error, onRetry }: { loadedAt: number; error?: string; onRetry?: () => void }) {
  const t = useCopy();
  const { locale } = useI18n();
  const time = new Date(loadedAt).toLocaleTimeString(locale, { hour: "2-digit", minute: "2-digit", second: "2-digit" });
  return (
    <div role="status" title={error}
      className="flex items-center gap-2 border-b border-warning-border bg-warning-surface px-3 py-1 text-xs text-warning-text">
      <TriangleAlert size={13} className="shrink-0" aria-hidden />
      <span>{t(`새로 읽지 못했습니다. ${time} 값입니다.`, `Could not refresh. Showing values from ${time}.`)}</span>
      {onRetry && (
        <button type="button" onClick={onRetry} className="ml-auto shrink-0 font-medium underline underline-offset-2">
          {t("다시 시도", "Retry")}
        </button>
      )}
    </div>
  );
}

interface ResourceViewProps<T> {
  resource: Resource<T>;
  /** Names the data in the loading and error text, such as "주문". */
  label: string;
  onRetry?: () => void;
  children: (data: T) => ReactNode;
}

/** Draws loading, error and stale states around `children`, so no screen can forget one. */
export function ResourceView<T>({ resource, label, onRetry, children }: ResourceViewProps<T>) {
  const t = useCopy();
  switch (resource.kind) {
    case "loading":
      return <LoadingState title={t(`${label} 불러오는 중`, `Loading ${label}`)} />;
    case "error":
      return <ErrorState title={t(`${label} 정보를 읽지 못했습니다`, `Could not load ${label}`)} detail={resource.error} onRetry={onRetry} />;
    case "stale":
      return (
        <>
          <StaleNotice loadedAt={resource.loadedAt} error={resource.error} onRetry={onRetry} />
          {children(resource.data)}
        </>
      );
    case "ready":
      return <>{children(resource.data)}</>;
    default: {
      const _exhaustive: never = resource;
      return _exhaustive;
    }
  }
}
