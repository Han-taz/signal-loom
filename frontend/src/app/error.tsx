"use client";

import { AlertTriangle, RefreshCw } from "lucide-react";

export default function RouteError({
  error,
  reset,
}: {
  error: Error & { digest?: string };
  reset: () => void;
}) {
  return (
    <main className="mx-auto flex min-h-[60vh] max-w-lg flex-col items-center justify-center gap-4 p-6 text-center text-foreground">
      <div className="flex h-12 w-12 items-center justify-center rounded-2xl border border-danger-border bg-surface text-danger-text">
        <AlertTriangle size={22} aria-hidden="true" />
      </div>
      <h1 className="text-lg font-semibold">페이지를 불러오는 중 오류가 발생했습니다</h1>
      <p className="text-sm text-muted-foreground">
        일시적인 화면 오류입니다. 주문이나 킬 스위치 상태는 백엔드에 안전하게 유지됩니다.
      </p>
      {error?.message && (
        <code className="max-w-full overflow-x-auto rounded-lg border border-border bg-surface px-3 py-1.5 font-mono text-xs text-muted-foreground">
          {error.message}
        </code>
      )}
      <button
        type="button"
        onClick={reset}
        className="inline-flex items-center gap-2 rounded-lg bg-accent px-4 py-2 text-sm font-medium text-accent-foreground transition-opacity hover:opacity-90"
      >
        <RefreshCw size={14} aria-hidden="true" />
        <span>다시 시도</span>
      </button>
    </main>
  );
}
