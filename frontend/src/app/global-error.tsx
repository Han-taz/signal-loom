"use client";

export default function GlobalError({
  error,
  reset,
}: {
  error: Error & { digest?: string };
  reset: () => void;
}) {
  return (
    <html lang="ko" data-theme="dark" data-market-palette="kr">
      <body className="flex min-h-screen items-center justify-center bg-canvas p-6 text-foreground antialiased">
        <main className="w-full max-w-md space-y-4 rounded-xl border border-border-strong bg-surface p-6 text-center">
          <h1 className="text-base font-semibold">SignalLoom 화면 복구가 필요합니다</h1>
          <p className="text-xs leading-relaxed text-muted-foreground">
            치명적인 클라이언트 렌더링 오류를 격리했습니다. 아래 버튼으로 다시 불러오거나 페이지를 새로고침해 주세요.
          </p>
          {error?.message && (
            <pre className="overflow-x-auto rounded-md border border-border bg-canvas p-2 text-left font-mono text-xs text-muted-foreground">
              {error.message}
            </pre>
          )}
          <button
            type="button"
            onClick={reset}
            className="rounded-lg bg-accent px-4 py-2 text-xs font-semibold text-accent-foreground"
          >
            다시 불러오기
          </button>
        </main>
      </body>
    </html>
  );
}
