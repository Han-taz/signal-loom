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
      <h1 className="text-lg font-semibold">이 화면을 표시하지 못했습니다</h1>
      <p className="text-sm text-muted-foreground">
        주문과 전체 정지 상태는 서버에 그대로 있습니다. 다시 시도해도 같으면 새로고침하세요.
      </p>
      {error?.message && (
        <details className="max-w-full text-xs text-muted-foreground">
          <summary className="cursor-pointer">개발자용 오류 내용</summary>
          <code className="mt-2 block max-w-full overflow-x-auto rounded-lg border border-border bg-surface px-3 py-1.5 font-mono text-xs text-muted-foreground">{error.message}</code>
        </details>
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
