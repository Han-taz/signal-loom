"use client";

import { Check, Copy, ExternalLink } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";

import { Alert, Button, StateBadge } from "@/components/ui";
import { useCopy } from "@/design-system/i18n";
import type { CodexDeviceStatus } from "@/lib/ai-provider-schemas";
import type { SignalLoomApiClient } from "@/lib/api";
import { describeFailure } from "@/lib/plain-error";

interface CodexDeviceSignInProps {
  client: SignalLoomApiClient;
  onAuthChanged: () => void;
}

function remaining(expiresAtUtc: string, nowMs: number): string {
  const seconds = Math.max(0, Math.ceil((Date.parse(expiresAtUtc) - nowMs) / 1000));
  return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}`;
}

/** Signs in to ChatGPT with a code the user types on OpenAI's own page. */
export function CodexDeviceSignIn({ client, onAuthChanged }: CodexDeviceSignInProps) {
  const t = useCopy();
  const [status, setStatus] = useState<CodexDeviceStatus | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);
  const [nowMs, setNowMs] = useState(() => Date.now());
  const signedIn = useRef<boolean | null>(null);
  const alive = useRef(true);

  const show = useCallback((next: CodexDeviceStatus) => {
    const now = Boolean(next.signed_in);
    if (signedIn.current !== null && signedIn.current !== now) onAuthChanged();
    signedIn.current = now;
    setStatus(next);
  }, [onAuthChanged]);
  const load = useCallback(async () => {
    try {
      const next = await client.getCodexDeviceStatus();
      if (alive.current) show(next);
    } catch {
      // The next poll tries again. The last known state stays on screen.
    }
  }, [client, show]);

  useEffect(() => {
    alive.current = true;
    void load();
    return () => { alive.current = false; };
  }, [load]);

  const pending = status?.flow?.state === "pending" ? status.flow : null;
  const failed = status?.flow?.state === "failed" ? status.flow : null;
  useEffect(() => {
    if (!pending) return;
    const timer = window.setInterval(() => {
      setNowMs(Date.now());
      void load();
    }, Math.max(1500, pending.interval_seconds * 1000));
    return () => window.clearInterval(timer);
  }, [load, pending]);

  async function act(action: () => Promise<void>) {
    setBusy(true);
    setError(null);
    try {
      await action();
    } catch (failure) {
      setError(describeFailure(failure));
    } finally {
      setBusy(false);
    }
  }
  const start = () => act(async () => {
    setCopied(false);
    const flow = await client.startCodexDeviceSignIn();
    setNowMs(Date.now());
    setStatus((current) => ({ signed_in: current?.signed_in ?? null, flow }));
  });
  async function copy(code: string) {
    try {
      await navigator.clipboard.writeText(code);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 2500);
    } catch {
      // Without clipboard access the code can still be read and typed.
    }
  }

  return (
    <div className="space-y-2 text-sm" data-testid="codex-oauth-section">
      {status?.signed_in ? (
        <div className="flex flex-wrap items-center gap-2">
          <StateBadge tone="ok">{t("로그인됨", "Signed in")}</StateBadge>
          {status.signed_in.account && <span>{status.signed_in.account}</span>}
          <Button size="sm" variant="outline" disabled={busy} data-testid="codex-signout-btn" onClick={() => void act(async () => show(await client.signOutCodexDevice()))}>{t("로그아웃", "Sign out")}</Button>
        </div>
      ) : pending ? (
        <div className="space-y-2" data-testid="codex-device-pending">
          <p>{t("인증 페이지를 열고 이 코드를 넣으세요. 승인하면 자동으로 연결됩니다.", "Open the sign-in page and enter this code. It connects by itself once approved.")}</p>
          <div className="flex flex-wrap items-center gap-2">
            <code data-testid="codex-user-code" className="rounded-md border border-border-strong bg-surface px-3 py-1 text-base font-semibold tracking-widest">{pending.user_code}</code>
            <Button size="sm" variant="outline" onClick={() => void copy(pending.user_code)}>{copied ? <Check size={13} aria-hidden /> : <Copy size={13} aria-hidden />}{copied ? t("복사됨", "Copied") : t("코드 복사", "Copy code")}</Button>
            <Button asChild size="sm"><a href={pending.verification_url} target="_blank" rel="noopener noreferrer"><ExternalLink size={13} aria-hidden />{t("인증 페이지 열기", "Open sign-in page")}</a></Button>
            <span className="sl-tabular text-xs text-muted-foreground">{t(`${remaining(pending.expires_at_utc, nowMs)} 남음`, `${remaining(pending.expires_at_utc, nowMs)} left`)}</span>
            <Button size="sm" variant="ghost" disabled={busy} onClick={() => void act(async () => show(await client.cancelCodexDeviceSignIn()))}>{t("취소", "Cancel")}</Button>
          </div>
        </div>
      ) : (
        <Button size="sm" disabled={busy} data-testid="codex-signin-btn" onClick={() => void start()}>{busy ? t("코드를 받는 중", "Getting a code") : t("ChatGPT로 로그인", "Sign in with ChatGPT")}</Button>
      )}
      {failed && <Alert role="alert" tone="warning" className="text-xs">{failed.message}</Alert>}
      {error && <Alert role="alert" tone="warning" className="text-xs">{error}</Alert>}
    </div>
  );
}
