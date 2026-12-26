"use client";

import { ChevronDown, RefreshCw } from "lucide-react";
import { useCallback, useEffect, useId, useState } from "react";

import { CodexDeviceSignIn } from "@/components/settings/CodexDeviceSignIn";
import { Panel } from "@/components/settings/Panel";
import { Alert, Button, ConfirmDialog, Input, Label, ResourceView, Select, StateBadge } from "@/components/ui";
import { useCopy, useI18n } from "@/design-system/i18n";
import type { AIProviderId, ProviderConnectionTestResult, ProviderCredentialsPatch, ProviderStatusPublic } from "@/lib/ai-provider-schemas";
import type { SignalLoomApiClient } from "@/lib/api";
import { failureWithSource } from "@/lib/plain-error";
import { usePolledResource } from "@/lib/trading/resource";

export const AI_PROVIDERS_CHANGED_EVENT = "signalloom:ai-providers-changed";

const announce = () => window.dispatchEvent(new CustomEvent(AI_PROVIDERS_CHANGED_EVENT));
const messageOf = failureWithSource;

/** What the user needs to have. No model names here, because they change without us. */
const NEEDS: Record<AIProviderId, { ko: string; en: string }> = {
  codex: { ko: "ChatGPT 유료 계정으로 로그인합니다. API 키는 필요 없습니다.", en: "Sign in with a paid ChatGPT account. No API key." },
  openai: { ko: "OpenAI API 키가 필요합니다.", en: "Needs an OpenAI API key." },
  gemini: { ko: "Google AI Studio API 키가 필요합니다.", en: "Needs a Google AI Studio API key." },
  anthropic: { ko: "Anthropic API 키가 필요합니다.", en: "Needs an Anthropic API key." },
  deepseek: { ko: "DeepSeek API 키가 필요합니다.", en: "Needs a DeepSeek API key." },
  glm: { ko: "Zhipu(Z.ai) API 키가 필요합니다.", en: "Needs a Zhipu (Z.ai) API key." },
  ollama: { ko: "내 컴퓨터나 집 서버에서 돌아가는 Ollama 주소가 필요합니다. 키는 없어도 됩니다.", en: "Needs the address of your own Ollama server. A key is optional." },
  local_openai: { ko: "OpenAI 방식으로 답하는 내 서버 주소가 필요합니다 (vLLM, LM Studio, llama.cpp).", en: "Needs the address of your OpenAI-compatible server (vLLM, LM Studio, llama.cpp)." },
  litellm: { ko: "LiteLLM 같은 중계 서버의 주소와 키가 필요합니다.", en: "Needs the address and key of a gateway such as LiteLLM." },
};

/** Model connections of the assistant and the AI step in strategies. Keys go to the server and never come back. */
export function AIProvidersPanel({ client }: { client: SignalLoomApiClient }) {
  const t = useCopy();
  const { locale } = useI18n();
  const load = useCallback((signal: AbortSignal) => client.listAiProviders(false, signal), [client]);
  const { resource, refresh } = usePolledResource(load, 0);
  const [reading, setReading] = useState(false);
  const [open, setOpen] = useState<AIProviderId | null>(null);
  const [failure, setFailure] = useState<string | null>(null);

  /** Asks every provider for its models again, then reloads the stored answer. */
  const reload = useCallback(async () => {
    setReading(true);
    setFailure(null);
    try {
      await client.listAiProviders(true);
    } catch (error) {
      setFailure(messageOf(error));
    } finally {
      await refresh();
      setReading(false);
      announce();
    }
  }, [client, refresh]);

  async function chooseDefault(ref: string) {
    setReading(true);
    setFailure(null);
    try {
      await client.updateAiSettings(ref || null);
      await refresh();
      announce();
    } catch (error) {
      setFailure(messageOf(error));
    } finally {
      setReading(false);
    }
  }

  return (
    <div data-testid="ai-providers-panel">
      <Panel title={t("AI 모델 연결", "AI models")} hint={t("AI 비서와 전략의 AI 검토에 씁니다. 연결하지 않아도 나머지 기능은 모두 됩니다.", "Used by the assistant and the AI step in strategies. Everything else works without it.")}
        actions={<Button size="sm" variant="ghost" disabled={reading} onClick={() => void reload()}><RefreshCw size={13} aria-hidden className={reading ? "animate-spin" : ""} />{t("모델 다시 읽기", "Reload models")}</Button>}>
        {failure && <Alert role="alert" tone="warning" className="m-2 text-xs">{failure}</Alert>}
        <ResourceView resource={resource} label={t("AI 연결", "AI connections")} onRetry={() => void refresh()}>
          {({ providers, default_model }) => {
            const models = providers.filter(({ configured }) => configured).flatMap(({ label, models: own }) => own.map((model) => ({ ...model, provider: label })));
            return (
              <>
                <div className="flex flex-wrap items-center gap-x-3 gap-y-1 border-b border-border px-3 py-2.5">
                  <Label htmlFor="ai-default-model-select">{t("기본 모델", "Default model")}</Label>
                  <Select id="ai-default-model-select" data-testid="ai-default-model-select" className="w-auto max-w-full min-w-64" disabled={reading || models.length === 0} value={default_model ?? ""} onChange={({ target }) => void chooseDefault(target.value)}>
                    <option value="">{models.length === 0 ? t("연결된 모델이 없습니다", "No model is connected") : t("자동 (연결된 첫 모델)", "Automatic (first connected)")}</option>
                    {models.map(({ ref, label, provider }) => <option key={ref} value={ref} data-original>{`${provider} · ${label}`}</option>)}
                  </Select>
                </div>
                <ul className="divide-y divide-border">
                  {providers.map((provider) => (
                    <li key={provider.id} data-testid={`provider-${provider.id}`}>
                      <button type="button" aria-expanded={open === provider.id} data-testid={`open-provider-${provider.id}`} onClick={() => setOpen(open === provider.id ? null : provider.id)}
                        className="flex w-full items-center gap-3 px-3 py-2 text-left text-sm hover:bg-surface-elevated">
                        <span className="min-w-0 flex-1"><span className="font-medium">{provider.label}</span>{" "}
                          <span className="text-xs text-muted-foreground">{NEEDS[provider.id][locale]}</span></span>
                        {provider.configured && provider.models.length > 0 && <span className="sl-tabular shrink-0 text-xs text-muted-foreground">{t(`모델 ${provider.models.length}개`, `${provider.models.length} models`)}</span>}
                        <StateBadge tone={!provider.configured ? "off" : provider.models_error ? "problem" : "ok"} title={provider.models_error ? t("모델 목록을 읽지 못했습니다", "Its models could not be read") : undefined}>
                          {!provider.configured ? t("연결 안 됨", "Not connected") : provider.models_error ? t("응답 오류", "Error") : t("연결됨", "Connected")}
                        </StateBadge>
                        <ChevronDown size={15} aria-hidden className={`shrink-0 text-muted-foreground ${open === provider.id ? "rotate-180" : ""}`} />
                      </button>
                      {open === provider.id && <ProviderForm client={client} provider={provider} onReload={reload} />}
                    </li>
                  ))}
                </ul>
              </>
            );
          }}
        </ResourceView>
        <p className="border-t border-border px-3 py-2 text-xs text-muted-foreground">{t("키는 서버의 파일에만 저장되고 브라우저로 다시 보내지 않습니다.", "Keys are kept in a file on the server and never sent back to the browser.")}</p>
      </Panel>
    </div>
  );
}

interface ProviderFormProps { client: SignalLoomApiClient; provider: ProviderStatusPublic; onReload: () => Promise<void> }

function ProviderForm({ client, provider, onReload }: ProviderFormProps) {
  const t = useCopy();
  const fieldId = useId();
  const { id, configured, configured_via: via } = provider;
  const isCodex = id === "codex";
  const isServer = provider.auth_kind === "local_server";
  const savedUrl = provider.base_url ?? provider.default_base_url;
  const savedPath = provider.token_path ?? "";

  const [apiKey, setApiKey] = useState("");
  const [baseUrl, setBaseUrl] = useState(savedUrl);
  const [tokenPath, setTokenPath] = useState(savedPath);
  const [showPath, setShowPath] = useState(savedPath !== "");
  const [busy, setBusy] = useState<"test" | "save" | null>(null);
  const [removing, setRemoving] = useState(false);
  /** The exact input a test passed with. Any later edit differs from it, so saving is off again. */
  const [passed, setPassed] = useState<{ input: string; result: ProviderConnectionTestResult } | null>(null);
  const [message, setMessage] = useState<{ ok: boolean; text: string } | null>(null);
  useEffect(() => setBaseUrl(savedUrl), [savedUrl]);
  useEffect(() => setTokenPath(savedPath), [savedPath]);

  const key = apiKey.trim();
  const url = baseUrl.trim();
  const path = tokenPath.trim();
  const urlChanged = url !== savedUrl;
  const input = JSON.stringify([key, url, path]);
  const verified = passed?.input === input;
  const unsaved = isCodex ? path !== savedPath || urlChanged
    : isServer ? url !== "" && (!configured || urlChanged || key !== "") : key !== "" || urlChanged;
  const testable = isCodex ? configured || path !== "" : isServer ? url !== "" : key !== "" || (configured && !urlChanged);

  function patch(): ProviderCredentialsPatch | undefined {
    const next: ProviderCredentialsPatch = {
      ...(isCodex && path && path !== savedPath ? { token_path: path } : {}),
      ...(!isCodex && key ? { api_key: key } : {}),
      ...(url && (urlChanged || isServer || id === "litellm") && !(isCodex && !urlChanged) ? { base_url: url } : {}),
    };
    return Object.keys(next).length > 0 ? next : undefined;
  }

  async function test() {
    setMessage(null);
    if ((isServer || id === "litellm") && !url) {
      setMessage({ ok: false, text: t("서버 주소를 먼저 넣으세요.", "Enter the server address first.") });
      return;
    }
    setBusy("test");
    try {
      setPassed({ input, result: await client.testAiProviderConnection(id, patch()) });
    } catch (error) {
      setPassed(null);
      setMessage({ ok: false, text: `${t("연결하지 못했습니다", "Could not connect")}: ${messageOf(error)}` });
    } finally {
      setBusy(null);
    }
  }
  async function save() {
    if (!unsaved || !verified) return;
    setBusy("save");
    setMessage(null);
    try {
      await client.updateAiProviderCredentials(id, patch() ?? {});
      setApiKey("");
      setPassed(null);
      setMessage({ ok: true, text: t("연결을 저장했습니다. 이제 모델을 고를 수 있습니다.", "Saved. Its models can now be chosen.") });
      await onReload();
    } catch (error) {
      setMessage({ ok: false, text: `${t("저장하지 못했습니다", "Not saved")}: ${messageOf(error)}` });
    } finally {
      setBusy(null);
    }
  }
  async function disconnect() {
    await client.updateAiProviderCredentials(id, isCodex ? { token_path: "" } : isServer ? { base_url: "", api_key: "" } : { api_key: "" });
    setApiKey("");
    setPassed(null);
    setMessage({ ok: true, text: t("저장된 연결 정보를 지웠습니다.", "The stored connection was removed.") });
    await onReload();
  }

  const pathField = (
    <div className="space-y-1">
      <Label htmlFor={`${fieldId}-path`}>{t("Codex 로그인 파일 경로 (홈 폴더 안만 됩니다)", "Codex sign-in file (inside the home folder)")}</Label>
      <Input id={`${fieldId}-path`} value={tokenPath} placeholder={provider.default_token_path ?? "~/.codex/auth.json"} onChange={({ target }) => setTokenPath(target.value)} />
    </div>
  );
  return (
    <div className="space-y-3 border-t border-border bg-canvas px-3 py-3">
      {isCodex ? (
        <>
          <CodexDeviceSignIn client={client} onAuthChanged={() => void onReload()} />
          {showPath ? pathField : <Button size="sm" variant="ghost" onClick={() => setShowPath(true)}>{t("이미 로그인된 Codex 파일 쓰기", "Use an existing Codex sign-in file")}</Button>}
        </>
      ) : (
        <div className="grid gap-3 @2xl:grid-cols-2">
          <div className="space-y-1">
            <Label htmlFor={`${fieldId}-key`}>{isServer ? t("키 (필요할 때만)", "Key (only if needed)") : t("API 키", "API key")}</Label>
            <Input id={`${fieldId}-key`} type="password" autoComplete="off" data-testid={`input-apikey-${id}`} value={apiKey}
              placeholder={configured && !isServer ? t("저장됨. 바꿀 때만 새로 넣으세요", "Stored. Enter only to replace") : ""} onChange={({ target }) => setApiKey(target.value)} />
          </div>
          <div className="space-y-1">
            <Label htmlFor={`${fieldId}-url`}>{isServer || id === "litellm" ? t("서버 주소", "Server address") : t("서버 주소 (보통 그대로 둡니다)", "Server address (usually unchanged)")}</Label>
            <Input id={`${fieldId}-url`} type="url" data-testid={`input-baseurl-${id}`} value={baseUrl} placeholder={provider.default_base_url || "https://"} onChange={({ target }) => setBaseUrl(target.value)} />
          </div>
        </div>
      )}
      {!isCodex && !isServer && configured && urlChanged && !key && (
        <p role="note" className="text-xs text-warning-text">{t("주소를 바꾸면 키도 다시 넣어야 합니다. 저장된 키를 다른 주소로 보내지 않기 위해서입니다.", "A new address needs the key again, so a stored key is never sent to another host.")}</p>
      )}
      <div className="flex flex-wrap items-center gap-2">
        <Button size="sm" variant="outline" disabled={!testable || busy !== null} data-testid={`test-provider-${id}`} onClick={() => void test()}>{busy === "test" ? t("확인 중", "Testing") : t("연결 확인", "Test connection")}</Button>
        {(!isCodex || showPath) && <Button size="sm" disabled={!unsaved || !verified || busy !== null} data-testid={`save-provider-${id}`} onClick={() => void save()}>{busy === "save" ? t("저장 중", "Saving") : t("저장", "Save")}</Button>}
        {unsaved && !verified && <span className="text-xs text-muted-foreground" data-testid={`test-required-hint-${id}`}>{t("연결 확인을 통과해야 저장할 수 있습니다", "Saving needs a passed test")}</span>}
        {configured && via !== "env" && via !== "oauth" && <Button size="sm" variant="ghost" className="ml-auto" disabled={busy !== null} data-testid={`clear-provider-${id}`} onClick={() => setRemoving(true)}>{t("연결 해제", "Disconnect")}</Button>}
        {via === "env" && <span className="ml-auto text-xs text-muted-foreground">{t("서버 환경변수로 연결됨. 여기서는 해제할 수 없습니다", "Set by a server variable. It cannot be removed here")}</span>}
      </div>
      {passed && verified && (
        <p role="status" data-testid={`test-ok-${id}`} className="sl-tabular text-xs text-success-text">
          {t(`연결됐습니다. ${passed.result.tested_model}이 ${passed.result.latency_ms}ms 만에 답했고 모델 ${passed.result.model_count}개를 쓸 수 있습니다.`, `Connected. ${passed.result.tested_model} answered in ${passed.result.latency_ms} ms, ${passed.result.model_count} models available.`)}
        </p>
      )}
      {provider.models_error && !message && <Alert tone="warning" className="text-xs">{t("모델 목록을 읽지 못했습니다. 서비스가 보낸 원문:", "Its models could not be read. The service said:")} <span data-original>{provider.models_error}</span></Alert>}
      {message && <Alert role={message.ok ? "status" : "alert"} tone={message.ok ? "success" : "warning"} className="text-xs">{message.text}</Alert>}
      <ConfirmDialog open={removing} onOpenChange={setRemoving} title={t(`${provider.label} 연결을 해제합니다`, `Disconnect ${provider.label}`)}
        description={t("저장된 키를 지웁니다. 이 모델을 쓰는 전략의 AI 검토는 신호를 보류하게 됩니다.", "The stored key is deleted. AI steps that use its models will hold their signals.")} confirmLabel={t("연결 해제", "Disconnect")} onConfirm={disconnect} />
    </div>
  );
}
