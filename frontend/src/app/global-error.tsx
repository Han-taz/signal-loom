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
          <h1 className="text-base font-semibold">화면을 다시 불러와 주세요</h1>
          <p className="text-xs leading-relaxed text-muted-foreground">
            화면을 그리지 못했습니다. 주문과 전체 정지 상태는 서버에 그대로 있습니다.
          </p>
          {error?.message && (
            <details className="text-xs text-muted-foreground">
              <summary className="cursor-pointer">개발자용 오류 내용</summary>
              <pre className="mt-2 overflow-x-auto rounded-md border border-border bg-canvas p-2 text-left font-mono text-xs text-muted-foreground">{error.message}</pre>
            </details>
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
