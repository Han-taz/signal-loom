"use client";

import { Badge } from "@astryxdesign/core/Badge";
import { Button } from "@astryxdesign/core/Button";
import { Card } from "@astryxdesign/core/Card";
import { Heading } from "@astryxdesign/core/Heading";
import { HStack } from "@astryxdesign/core/HStack";
import { StatusDot } from "@astryxdesign/core/StatusDot";
import { Text } from "@astryxdesign/core/Text";
import { VStack } from "@astryxdesign/core/VStack";
import { CheckCircle2, KeyRound, PlugZap, RefreshCw, ShieldCheck, Trash2 } from "lucide-react";
import { useCallback, useEffect, useId, useMemo, useState } from "react";

import { CodexDeviceSignIn } from "@/components/settings/CodexDeviceSignIn";
import { Alert, Input, Label, Select } from "@/components/ui";
import { useI18n } from "@/design-system/i18n";
import type {
  AIProvidersOverview,
  ProviderConnectionTestResult,
  ProviderCredentialsPatch,
  ProviderStatusPublic,
} from "@/lib/ai-provider-schemas";
import { ApiRequestError, type SignalLoomApiClient } from "@/lib/api";

export const AI_PROVIDERS_CHANGED_EVENT = "signalloom:ai-providers-changed";

export function notifyAiProvidersChanged() {
  if (typeof window !== "undefined") {
    window.dispatchEvent(new CustomEvent(AI_PROVIDERS_CHANGED_EVENT));
  }
}

interface AIProvidersPanelProps {
  client: SignalLoomApiClient;
  onChanged?: () => void;
}

const PROVIDER_HINTS_KO: Record<string, string> = {
  codex: "ChatGPT OAuth 디바이스 로그인 또는 로컬 ~/.codex/auth.json 토큰 파일로 연결합니다.",
  openai: "OpenAI API 키 (sk-...)로 GPT-4o / o3 계열 모델을 사용합니다.",
  gemini: "Google AI Studio API 키로 Gemini 2.5 Pro / Flash 모델을 사용합니다.",
  anthropic: "Anthropic API 키 (sk-ant-...)로 Claude Sonnet / Opus / Haiku 모델을 사용합니다.",
  deepseek: "DeepSeek API 키로 DeepSeek V3 / R1 모델을 사용합니다.",
  glm: "Zhipu GLM (Z.ai) API 키로 GLM-4.5 계열 모델을 사용합니다.",
  ollama: "로컬 또는 홈랩(LAN/Tailscale) Ollama 서버 URL로 설치된 오픈소스 모델을 API 키 없이 연결합니다.",
  local_openai: "vLLM · LM Studio · llama.cpp 등 자체 서빙 OpenAI 호환 서버 URL을 연결합니다 (API 키 선택).",
  litellm: "LiteLLM 프록시 또는 OpenAI 호환 커스텀 게이트웨이 URL과 키를 등록합니다.",
};

const PROVIDER_HINTS_EN: Record<string, string> = {
  codex: "Connect via ChatGPT OAuth device sign-in or a local ~/.codex/auth.json file.",
  openai: "Use GPT-4o / o3 models directly with an OpenAI API key.",
  gemini: "Use Gemini 2.5 Pro / Flash models with a Google AI Studio API key.",
  anthropic: "Use Claude Sonnet / Opus / Haiku models with an Anthropic API key.",
  deepseek: "Use DeepSeek V3 / R1 models with a DeepSeek API key.",
  glm: "Use Zhipu GLM-4.5 models (supports open.bigmodel.cn or api.z.ai).",
  ollama: "Connect a local or homelab/Tailscale Ollama server (no API key required).",
  local_openai: "Connect any self-hosted OpenAI-compatible server (vLLM, LM Studio, llama.cpp).",
  litellm: "Connect a LiteLLM proxy or any OpenAI-compatible gateway URL.",
};

function ProviderConfigCard({
  client,
  provider,
  onReload,
}: {
  client: SignalLoomApiClient;
  provider: ProviderStatusPublic;
  onReload: () => Promise<void>;
}) {
  const { locale } = useI18n();
  const ko = locale === "ko";
  const fieldId = useId();
  const isCodex = provider.id === "codex";
  const isLocalServer = provider.auth_kind === "local_server";
  const isLiteLlm = provider.id === "litellm";

  const [apiKey, setApiKey] = useState("");
  const [tokenPath, setTokenPath] = useState(provider.token_path ?? "");
  const [baseUrl, setBaseUrl] = useState(provider.base_url ?? provider.default_base_url ?? "");
  const [advancedOpen, setAdvancedOpen] = useState(false);

  const [busy, setBusy] = useState<"test" | "save" | "clear" | null>(null);
  const [verifiedFingerprint, setVerifiedFingerprint] = useState<string | null>(null);
  const [testResult, setTestResult] = useState<ProviderConnectionTestResult | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  useEffect(() => {
    setTokenPath(provider.token_path ?? "");
  }, [provider.token_path]);

  useEffect(() => {
    setBaseUrl(provider.base_url ?? provider.default_base_url ?? "");
  }, [provider.base_url, provider.default_base_url]);

  const trimmedKey = apiKey.trim();
  const trimmedPath = tokenPath.trim();
  const trimmedUrl = baseUrl.trim();
  const effectiveSavedUrl = provider.base_url ?? provider.default_base_url ?? "";
  const urlChanged = trimmedUrl !== effectiveSavedUrl;

  // Exact fingerprint of the unsaved inputs so editing AFTER a test invalidates verification
  const currentFingerprint = isCodex
    ? `codex|${trimmedPath}|${trimmedUrl}`
    : `${provider.id}|${trimmedKey}|${trimmedUrl}`;
  const isVerifiedForCurrentInput = verifiedFingerprint !== null && verifiedFingerprint === currentFingerprint;

  const hasUnsavedInput = isCodex
    ? trimmedPath !== (provider.token_path ?? "") || urlChanged
    : isLocalServer
      ? trimmedUrl.length > 0 && (!provider.configured || urlChanged || trimmedKey.length > 0)
      : trimmedKey.length > 0 || urlChanged;

  const canRunTest = isCodex
    ? provider.configured || trimmedPath.length > 0
    : isLocalServer
      ? trimmedUrl.length > 0
      : trimmedKey.length > 0 || (provider.configured && !urlChanged);

  // API-key and local-server providers REQUIRE passing connection test on exact unsaved input before registering
  const canSave = hasUnsavedInput && isVerifiedForCurrentInput;

  function buildCandidatePatch(): ProviderCredentialsPatch | undefined {
    if (isCodex) {
      const patch: ProviderCredentialsPatch = {};
      if (trimmedPath && trimmedPath !== (provider.token_path ?? "")) {
        patch.token_path = trimmedPath;
      }
      if (urlChanged) {
        patch.base_url = trimmedUrl;
      }
      return Object.keys(patch).length > 0 ? patch : undefined;
    }
    const patch: ProviderCredentialsPatch = {};
    if (trimmedKey) patch.api_key = trimmedKey;
    if (isLocalServer) {
      if (trimmedUrl) patch.base_url = trimmedUrl;
      return Object.keys(patch).length > 0 ? patch : undefined;
    }
    if (urlChanged) patch.base_url = trimmedUrl;
    if (isLiteLlm && trimmedUrl && !patch.base_url) {
      patch.base_url = trimmedUrl;
    }
    return Object.keys(patch).length > 0 ? patch : undefined;
  }

  async function handleTest() {
    setError(null);
    setNotice(null);
    if (!isCodex && !isLocalServer && urlChanged && !trimmedKey && provider.configured) {
      setError(
        ko
          ? "Base URL을 변경할 때는 보안을 위해 API 키를 함께 다시 입력해야 합니다."
          : "Re-enter the API key when changing Base URL so stored keys are never sent to a new host.",
      );
      return;
    }
    if ((isLiteLlm || isLocalServer) && !trimmedUrl) {
      setError(
        ko ? "서버 Base URL을 먼저 입력해 주세요." : "Enter a server Base URL first.",
      );
      return;
    }
    setBusy("test");
    try {
      const candidate = buildCandidatePatch();
      const res = await client.testAiProviderConnection(provider.id, candidate);
      setTestResult(res);
      setVerifiedFingerprint(currentFingerprint);
    } catch (err) {
      setTestResult(null);
      setVerifiedFingerprint(null);
      setError(err instanceof ApiRequestError ? err.message : String(err));
    } finally {
      setBusy(null);
    }
  }

  async function handleSave() {
    if (!canSave) return;
    setError(null);
    setNotice(null);
    setBusy("save");
    try {
      const patch = buildCandidatePatch() ?? {};
      await client.updateAiProviderCredentials(provider.id, patch);
      setApiKey("");
      setVerifiedFingerprint(null);
      setNotice(
        ko
          ? "연결이 등록되었습니다. 이제 모든 화면에서 이 프로바이더의 모델을 선택할 수 있습니다."
          : "Credentials saved. Models from this provider are now selectable across SignalLoom.",
      );
      await onReload();
      notifyAiProvidersChanged();
    } catch (err) {
      setError(err instanceof ApiRequestError ? err.message : String(err));
    } finally {
      setBusy(null);
    }
  }

  async function handleClear() {
    setError(null);
    setNotice(null);
    setTestResult(null);
    setVerifiedFingerprint(null);
    setBusy("clear");
    try {
      await client.updateAiProviderCredentials(
        provider.id,
        isCodex
          ? { token_path: "" }
          : isLocalServer
            ? { base_url: "", api_key: "" }
            : { api_key: "" },
      );
      setApiKey("");
      setTokenPath("");
      setNotice(ko ? "저장된 인증 정보를 삭제했습니다." : "Stored credentials cleared.");
      await onReload();
      notifyAiProvidersChanged();
    } catch (err) {
      setError(err instanceof ApiRequestError ? err.message : String(err));
    } finally {
      setBusy(null);
    }
  }

  const viaLabel =
    provider.configured_via === "oauth"
      ? "OAuth"
      : provider.configured_via === "env"
        ? ".env"
        : provider.configured_via === "token_path"
          ? "CLI Token"
          : provider.configured_via === "stored"
            ? isLocalServer
              ? ko
                ? "로컬 서버 연결됨"
                : "Server connected"
              : ko
                ? "API 키 등록됨"
                : "API key saved"
            : null;

  return (
    <Card padding={4} data-testid={`provider-card-${provider.id}`}>
      <VStack gap={3}>
        <HStack gap={2} align="center" justify="between" wrap="wrap">
          <HStack gap={2} align="center" wrap="wrap">
            <StatusDot
              variant={provider.configured ? "success" : "neutral"}
              label={provider.configured ? (ko ? "연결됨" : "Connected") : ko ? "미연결" : "Not connected"}
            />
            <Heading level={4}>{provider.label}</Heading>
            {viaLabel && <Badge variant="info" label={viaLabel} />}
            {provider.configured && provider.models.length > 0 && (
              <Badge
                variant="success"
                label={ko ? `${provider.models.length}개 모델` : `${provider.models.length} models`}
              />
            )}
          </HStack>
          {provider.configured && provider.configured_via !== "env" && !isCodex && (
            <Button
              type="button"
              size="sm"
              variant="secondary"
              icon={<Trash2 size={14} />}
              isDisabled={busy !== null}
              data-testid={`clear-provider-${provider.id}`}
              label={ko ? "연결 해제" : "Disconnect"}
              onClick={() => void handleClear()}
            />
          )}
        </HStack>

        <Text size="sm" color="secondary">
          {ko ? PROVIDER_HINTS_KO[provider.id] : PROVIDER_HINTS_EN[provider.id]}
        </Text>

        {isCodex ? (
          <VStack gap={3}>
            <CodexDeviceSignIn
              client={client}
              onAuthChanged={() => {
                void onReload();
                notifyAiProvidersChanged();
              }}
            />
            <HStack gap={2} align="center" wrap="wrap">
              <Button
                type="button"
                size="sm"
                variant="secondary"
                icon={<PlugZap size={14} />}
                isDisabled={!canRunTest || busy !== null}
                data-testid="test-provider-codex"
                label={
                  busy === "test"
                    ? ko
                      ? "연결 테스트 중…"
                      : "Testing…"
                    : ko
                      ? "연결 테스트"
                      : "Test connection"
                }
                onClick={() => void handleTest()}
              />
              <Button
                type="button"
                size="sm"
                variant="secondary"
                label={
                  advancedOpen
                    ? ko
                      ? "CLI 토큰 경로 숨기기"
                      : "Hide CLI token path"
                    : ko
                      ? "고급: ~/.codex/auth.json 경로 사용"
                      : "Advanced: use ~/.codex/auth.json"
                }
                onClick={() => setAdvancedOpen((prev) => !prev)}
              />
            </HStack>

            {advancedOpen && (
              <div className="space-y-2 rounded-lg border border-border bg-canvas p-3">
                <Label htmlFor={`${fieldId}-token-path`}>
                  {ko ? "Codex CLI 토큰 파일 경로 ($HOME 내부만 허용)" : "Codex CLI token path (inside $HOME)"}
                </Label>
                <HStack gap={2} align="center">
                  <Input
                    id={`${fieldId}-token-path`}
                    value={tokenPath}
                    placeholder={provider.default_token_path ?? "~/.codex/auth.json"}
                    onChange={(e) => {
                      setTokenPath(e.target.value);
                      setVerifiedFingerprint(null);
                      setTestResult(null);
                      setError(null);
                    }}
                  />
                  {provider.default_token_path && tokenPath !== provider.default_token_path && (
                    <Button
                      type="button"
                      size="sm"
                      variant="secondary"
                      label={ko ? "기본 경로" : "Use default"}
                      onClick={() => {
                        setTokenPath(provider.default_token_path ?? "");
                        setVerifiedFingerprint(null);
                        setTestResult(null);
                      }}
                    />
                  )}
                </HStack>
                <HStack gap={2} align="center" wrap="wrap">
                  <Button
                    type="button"
                    size="sm"
                    variant="primary"
                    isDisabled={!canSave || busy !== null}
                    data-testid="save-provider-codex"
                    label={ko ? "토큰 경로 저장" : "Save token path"}
                    onClick={() => void handleSave()}
                  />
                  {provider.token_path && (
                    <Button
                      type="button"
                      size="sm"
                      variant="secondary"
                      isDisabled={busy !== null}
                      label={ko ? "경로 삭제" : "Clear path"}
                      onClick={() => void handleClear()}
                    />
                  )}
                </HStack>
              </div>
            )}
          </VStack>
        ) : (
          <VStack gap={3}>
            <div className="grid gap-2 md:grid-cols-2">
              <div className="space-y-1">
                <Label htmlFor={`${fieldId}-url`}>
                  {isLocalServer
                    ? ko
                      ? "서버 Base URL (필수 · 로컬/LAN/Tailscale 허용)"
                      : "Server Base URL (required · localhost/LAN/Tailscale)"
                    : isLiteLlm
                      ? ko
                        ? "LiteLLM / 게이트웨이 Base URL (필수)"
                        : "LiteLLM / Gateway Base URL (required)"
                      : ko
                        ? "Base URL (선택 · 기본값 사용 권장)"
                        : "Base URL (optional)"}
                </Label>
                <Input
                  id={`${fieldId}-url`}
                  type="url"
                  data-testid={`input-baseurl-${provider.id}`}
                  value={baseUrl}
                  placeholder={
                    provider.default_base_url || "https://litellm.example.com"
                  }
                  onChange={(e) => {
                    setBaseUrl(e.target.value);
                    setVerifiedFingerprint(null);
                    setTestResult(null);
                    setError(null);
                    setNotice(null);
                  }}
                />
              </div>

              <div className="space-y-1">
                <Label htmlFor={`${fieldId}-key`}>
                  <span className="inline-flex items-center gap-1">
                    <KeyRound size={12} />
                    {isLocalServer
                      ? ko
                        ? "인증 토큰 / API 키 (선택 · 로컬 Ollama는 비워두세요)"
                        : "Auth token / API Key (optional)"
                      : ko
                        ? "API 키 (저장 전용 · 절대 노출 안 됨)"
                        : "API Key (write-only)"}
                  </span>
                </Label>
                <Input
                  id={`${fieldId}-key`}
                  type="password"
                  autoComplete="off"
                  data-testid={`input-apikey-${provider.id}`}
                  value={apiKey}
                  placeholder={
                    isLocalServer
                      ? ko
                        ? "인증이 필요한 경우에만 입력"
                        : "Optional (leave blank for local Ollama)"
                      : provider.configured
                        ? ko
                          ? "등록됨 (변경 시 새 키 입력)"
                          : "Configured (enter new key to rotate)"
                        : ko
                          ? "API 키를 입력하세요"
                          : "Enter API key"
                  }
                  onChange={(e) => {
                    setApiKey(e.target.value);
                    setVerifiedFingerprint(null);
                    setTestResult(null);
                    setError(null);
                    setNotice(null);
                  }}
                />
              </div>
            </div>

            <HStack gap={2} align="center" wrap="wrap">
              <Button
                type="button"
                size="sm"
                variant="secondary"
                icon={<PlugZap size={14} />}
                isDisabled={!canRunTest || busy !== null}
                data-testid={`test-provider-${provider.id}`}
                label={
                  busy === "test"
                    ? ko
                      ? "연결 테스트 중…"
                      : "Testing…"
                    : ko
                      ? "연결 테스트"
                      : "Test connection"
                }
                onClick={() => void handleTest()}
              />
              <Button
                type="button"
                size="sm"
                variant="primary"
                icon={<ShieldCheck size={14} />}
                isDisabled={!canSave || busy !== null}
                data-testid={`save-provider-${provider.id}`}
                label={
                  busy === "save"
                    ? ko
                      ? "등록 중…"
                      : "Saving…"
                    : isLocalServer
                      ? ko
                        ? "서버 등록"
                        : "Register server"
                      : ko
                        ? "키 등록"
                        : "Register key"
                }
                onClick={() => void handleSave()}
              />
              {hasUnsavedInput && !isVerifiedForCurrentInput && (
                <Text size="sm" color="secondary" data-testid={`test-required-hint-${provider.id}`}>
                  {ko
                    ? "등록 전 [연결 테스트] 통과가 필요합니다."
                    : "Run & pass connection test before registering."}
                </Text>
              )}
            </HStack>
          </VStack>
        )}

        {testResult && isVerifiedForCurrentInput && (
          <div
            className="flex flex-wrap items-center gap-2 rounded-md border border-border-strong bg-canvas px-3 py-2 text-xs"
            data-testid={`test-ok-${provider.id}`}
          >
            <CheckCircle2 size={15} className="text-positive" />
            <span className="font-medium text-foreground">
              {ko
                ? `연결 성공 · ${testResult.tested_model} (${testResult.latency_ms}ms · ${testResult.model_count}개 모델 확인)`
                : `Connected · ${testResult.tested_model} (${testResult.latency_ms}ms · ${testResult.model_count} models)`}
            </span>
          </div>
        )}

        {provider.models_error && !error && (
          <Alert tone="warning">{provider.models_error}</Alert>
        )}
        {error && <Alert role="alert" tone="error">{error}</Alert>}
        {notice && <Alert tone="info">{notice}</Alert>}
      </VStack>
    </Card>
  );
}

export function AIProvidersPanel({ client, onChanged }: AIProvidersPanelProps) {
  const { locale } = useI18n();
  const ko = locale === "ko";
  const [overview, setOverview] = useState<AIProvidersOverview | null>(null);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [savingDefault, setSavingDefault] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(
    async (refresh = false) => {
      setError(null);
      if (refresh) setRefreshing(true);
      try {
        const data = await client.listAiProviders(refresh);
        setOverview(data);
        onChanged?.();
      } catch (err) {
        setError(err instanceof ApiRequestError ? err.message : String(err));
      } finally {
        setLoading(false);
        setRefreshing(false);
      }
    },
    [client, onChanged],
  );

  useEffect(() => {
    void load(false);
  }, [load]);

  const allModels = useMemo(() => {
    if (!overview) return [];
    return overview.providers
      .filter((p) => p.configured)
      .flatMap((p) => p.models.map((m) => ({ ...m, providerLabel: p.label })));
  }, [overview]);

  async function handleDefaultModelChange(nextRef: string) {
    setSavingDefault(true);
    setError(null);
    try {
      const saved = await client.updateAiSettings(nextRef || null);
      setOverview((prev) => (prev ? { ...prev, default_model: saved.default_model ?? null } : prev));
      notifyAiProvidersChanged();
      onChanged?.();
    } catch (err) {
      setError(err instanceof ApiRequestError ? err.message : String(err));
    } finally {
      setSavingDefault(false);
    }
  }

  return (
    <VStack gap={4} data-testid="ai-providers-panel">
      <HStack gap={2} align="center" justify="between" wrap="wrap">
        <VStack gap={1}>
          <Heading level={3}>
            {ko ? "AI 프로바이더 및 모델 연결" : "AI Providers & Model Routing"}
          </Heading>
          <Text size="sm" color="secondary">
            {ko
              ? "Codex OAuth, 클라우드 API(OpenAI·Gemini·Claude·DeepSeek·GLM), 로컬 Ollama·자체 서빙(vLLM/LM Studio/llama.cpp)·LiteLLM까지 모두 연결해 원하는 모델을 사용하세요."
              : "Connect Codex OAuth, cloud APIs (OpenAI, Gemini, Claude, DeepSeek, GLM), local Ollama, self-hosted OpenAI-compatible servers, or LiteLLM."}
          </Text>
        </VStack>
        <Button
          type="button"
          size="sm"
          variant="secondary"
          icon={<RefreshCw size={14} className={refreshing ? "animate-spin" : ""} />}
          isDisabled={refreshing}
          label={ko ? "모델 새로고침" : "Refresh models"}
          onClick={() => void load(true)}
        />
      </HStack>

      {error && <Alert role="alert" tone="error">{error}</Alert>}

      <Card padding={4}>
        <VStack gap={2}>
          <Label htmlFor="ai-default-model-select">
            {ko ? "기본 AI 모델 (연결된 모든 프로바이더 통합)" : "Default AI Model (across connected providers)"}
          </Label>
          <Select
            id="ai-default-model-select"
            data-testid="ai-default-model-select"
            disabled={savingDefault || allModels.length === 0}
            value={overview?.default_model ?? ""}
            onChange={(e) => void handleDefaultModelChange(e.target.value)}
          >
            {allModels.length === 0 ? (
              <option value="">
                {ko
                  ? "먼저 아래에서 AI 프로바이더를 1개 이상 연결해 주세요"
                  : "Connect at least one AI provider below"}
              </option>
            ) : (
              <>
                <option value="">
                  {ko ? "자동 선택 (연결된 첫 모델)" : "Auto-select (first connected model)"}
                </option>
                {allModels.map((item) => (
                  <option key={item.ref} value={item.ref}>
                    {`${item.providerLabel} · ${item.label} (${item.ref})`}
                  </option>
                ))}
              </>
            )}
          </Select>
          <Text size="sm" color="secondary">
            {ko
              ? "모든 API 키와 OAuth 토큰은 서버 로컬에만 0600 권한으로 저장되며 브라우저로 다시 전송되지 않습니다."
              : "All API keys and OAuth tokens are stored write-only (mode 0600) on the server and never returned to the browser."}
          </Text>
        </VStack>
      </Card>

      {loading && !overview ? (
        <Text size="sm" color="secondary">
          {ko ? "프로바이더 상태를 불러오는 중…" : "Loading AI providers…"}
        </Text>
      ) : (
        <VStack gap={3}>
          {(overview?.providers ?? []).map((provider) => (
            <ProviderConfigCard
              key={provider.id}
              client={client}
              provider={provider}
              onReload={() => load(true)}
            />
          ))}
        </VStack>
      )}
    </VStack>
  );
}
