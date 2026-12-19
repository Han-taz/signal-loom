"use client";

import { Badge } from "@astryxdesign/core/Badge";
import { Button } from "@astryxdesign/core/Button";
import { HStack } from "@astryxdesign/core/HStack";
import { Text } from "@astryxdesign/core/Text";
import { VStack } from "@astryxdesign/core/VStack";
import { Check, Copy, ExternalLink, LogIn, LogOut, X } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";

import { Alert } from "@/components/ui";
import { useI18n } from "@/design-system/i18n";
import type { CodexDeviceStatus } from "@/lib/ai-provider-schemas";
import { ApiRequestError, type SignalLoomApiClient } from "@/lib/api";

interface CodexDeviceSignInProps {
  client: SignalLoomApiClient;
  onAuthChanged: () => void;
}

function formatRemaining(expiresAtUtc: string, nowMs: number): string {
  const sec = Math.max(0, Math.ceil((Date.parse(expiresAtUtc) - nowMs) / 1000));
  const min = Math.floor(sec / 60);
  const rem = sec % 60;
  return `${min}:${String(rem).padStart(2, "0")}`;
}

export function CodexDeviceSignIn({ client, onAuthChanged }: CodexDeviceSignInProps) {
  const { locale } = useI18n();
  const ko = locale === "ko";
  const [status, setStatus] = useState<CodexDeviceStatus | null>(null);
  const [busy, setBusy] = useState<"start" | "cancel" | "signout" | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);
  const [nowMs, setNowMs] = useState(() => Date.now());
  const wasSignedInRef = useRef<boolean | null>(null);
  const aliveRef = useRef(true);

  const applyStatus = useCallback(
    (next: CodexDeviceStatus) => {
      const isSignedIn = Boolean(next.signed_in);
      if (wasSignedInRef.current !== null && wasSignedInRef.current !== isSignedIn) {
        onAuthChanged();
      }
      wasSignedInRef.current = isSignedIn;
      setStatus(next);
    },
    [onAuthChanged],
  );

  const loadStatus = useCallback(async () => {
    try {
      const next = await client.getCodexDeviceStatus();
      if (aliveRef.current) applyStatus(next);
    } catch {
      // Keep previous status if transient poll fails
    }
  }, [client, applyStatus]);

  useEffect(() => {
    aliveRef.current = true;
    void loadStatus();
    return () => {
      aliveRef.current = false;
    };
  }, [loadStatus]);

  const pending = status?.flow?.state === "pending" ? status.flow : null;
  const failed = status?.flow?.state === "failed" ? status.flow : null;

  useEffect(() => {
    if (!pending) return;
    const pollMs = Math.max(1500, pending.interval_seconds * 1000);
    const timer = window.setInterval(() => {
      setNowMs(Date.now());
      void loadStatus();
    }, pollMs);
    return () => window.clearInterval(timer);
  }, [pending, loadStatus]);

  async function handleStart() {
    setBusy("start");
    setError(null);
    setCopied(false);
    try {
      const flow = await client.startCodexDeviceSignIn();
      setNowMs(Date.now());
      setStatus((prev) => ({ signed_in: prev?.signed_in ?? null, flow }));
    } catch (err) {
      setError(err instanceof ApiRequestError ? err.message : String(err));
    } finally {
      setBusy(null);
    }
  }

  async function handleCancel() {
    setBusy("cancel");
    setError(null);
    try {
      const next = await client.cancelCodexDeviceSignIn();
      applyStatus(next);
    } catch (err) {
      setError(err instanceof ApiRequestError ? err.message : String(err));
    } finally {
      setBusy(null);
    }
  }

  async function handleSignOut() {
    setBusy("signout");
    setError(null);
    try {
      const next = await client.signOutCodexDevice();
      applyStatus(next);
    } catch (err) {
      setError(err instanceof ApiRequestError ? err.message : String(err));
    } finally {
      setBusy(null);
    }
  }

  async function handleCopyCode(code: string) {
    try {
      await navigator.clipboard.writeText(code);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 2500);
    } catch {
      // Clipboard unavailable in headless/non-HTTPS test environments
    }
  }

  return (
    <VStack gap={3} data-testid="codex-oauth-section">
      {status?.signed_in ? (
        <HStack gap={2} align="center" justify="between" wrap="wrap">
          <HStack gap={2} align="center" wrap="wrap">
            <Badge
              variant="success"
              label={
                status.signed_in.account
                  ? `${ko ? "OAuth 로그인됨" : "Signed in"} · ${status.signed_in.account}`
                  : ko
                    ? "ChatGPT OAuth 로그인됨"
                    : "ChatGPT OAuth connected"
              }
            />
          </HStack>
          <Button
            type="button"
            size="sm"
            variant="secondary"
            icon={<LogOut size={14} />}
            isDisabled={busy !== null}
            data-testid="codex-signout-btn"
            label={ko ? "로그아웃" : "Sign out"}
            onClick={() => void handleSignOut()}
          />
        </HStack>
      ) : pending ? (
        <div
          className="space-y-3 rounded-lg border border-border-strong bg-canvas p-3"
          data-testid="codex-device-pending"
        >
          <Text size="sm" color="secondary">
            {ko
              ? "아래 코드를 복사한 뒤 ChatGPT 인증 페이지를 열어 입력해 주세요. 승인되면 자동으로 연결됩니다."
              : "Copy the code below, open the ChatGPT verification page, and enter it. Connection completes automatically."}
          </Text>
          <HStack gap={2} align="center" justify="between" wrap="wrap">
            <code
              data-testid="codex-user-code"
              className="rounded-md border border-border-strong bg-surface px-3 py-1.5 font-mono text-base font-bold tracking-widest text-foreground"
            >
              {pending.user_code}
            </code>
            <HStack gap={2} align="center" wrap="wrap">
              <Button
                type="button"
                size="sm"
                variant="secondary"
                icon={copied ? <Check size={14} /> : <Copy size={14} />}
                label={copied ? (ko ? "복사됨" : "Copied") : ko ? "코드 복사" : "Copy code"}
                onClick={() => void handleCopyCode(pending.user_code)}
              />
              <a
                href={pending.verification_url}
                target="_blank"
                rel="noopener noreferrer"
                className="inline-flex items-center gap-1.5 rounded-md border border-accent bg-accent px-3 py-1.5 text-xs font-semibold text-accent-foreground transition-opacity hover:opacity-90"
              >
                <ExternalLink size={13} />
                {ko ? "인증 페이지 열기" : "Open sign-in page"}
              </a>
            </HStack>
          </HStack>
          <HStack gap={2} align="center" justify="between">
            <Text size="sm" color="secondary">
              {ko
                ? `승인 대기 중… 남은 시간 ${formatRemaining(pending.expires_at_utc, nowMs)}`
                : `Waiting for approval… ${formatRemaining(pending.expires_at_utc, nowMs)} left`}
            </Text>
            <Button
              type="button"
              size="sm"
              variant="secondary"
              icon={<X size={14} />}
              isDisabled={busy !== null}
              label={ko ? "취소" : "Cancel"}
              onClick={() => void handleCancel()}
            />
          </HStack>
        </div>
      ) : (
        <HStack gap={2} align="center" wrap="wrap">
          <Button
            type="button"
            size="sm"
            variant="primary"
            icon={<LogIn size={14} />}
            isDisabled={busy !== null}
            data-testid="codex-signin-btn"
            label={
              busy === "start"
                ? ko
                  ? "코드 발급 중…"
                  : "Starting…"
                : ko
                  ? "ChatGPT (Codex OAuth) 로그인"
                  : "Sign in with ChatGPT (Codex OAuth)"
            }
            onClick={() => void handleStart()}
          />
          <Text size="sm" color="secondary">
            {ko
              ? "ChatGPT 요금제 계정으로 API 키 없이 바로 연결합니다."
              : "Connect your ChatGPT subscription without an API key."}
          </Text>
        </HStack>
      )}

      {failed && (
        <Alert role="alert" tone="error">
          {failed.message}
        </Alert>
      )}
      {error && <Alert role="alert" tone="error">{error}</Alert>}
    </VStack>
  );
}
