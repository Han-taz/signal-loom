"use client";

import { useState } from "react";

import { AI_PROVIDERS_CHANGED_EVENT } from "@/components/settings/AIProvidersPanel";
import { Panel } from "@/components/settings/Panel";
import { Alert, Badge, Button, Input, Label, ResourceView, Select, StateBadge } from "@/components/ui";
import { useCopy, useI18n } from "@/design-system/i18n";
import { describeFailure } from "@/lib/plain-error";
import { usePolledResource } from "@/lib/trading/resource";
import { getSearchSetup, saveSearchSetup, testSearch, type SearchProviderId, type SearchSetup, type SearchSetupPatch, type SearchTest } from "@/lib/web-search";

/** News search for the assistant. Without a provider the assistant has no search tool at all. */
export function WebSearchPanel() {
  const t = useCopy();
  const { resource, refresh } = usePolledResource(getSearchSetup, 0);
  const [failure, setFailure] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function save(patch: SearchSetupPatch): Promise<boolean> {
    setBusy(true);
    setFailure(null);
    try {
      await saveSearchSetup(patch);
      await refresh();
      window.dispatchEvent(new CustomEvent(AI_PROVIDERS_CHANGED_EVENT));
      return true;
    } catch (error) {
      setFailure(`${t("바꾸지 못했습니다", "Not changed")}: ${describeFailure(error)}`);
      return false;
    } finally {
      setBusy(false);
    }
  }
  return (
    <Panel title={t("웹 검색", "Web search")} hint={t("AI 비서가 뉴스를 찾을 때 씁니다. 보유 종목과 계좌 금액은 검색어에 넣지 않습니다.", "Lets the assistant look up news. Holdings and account values never go into a search.")}
      actions={resource.kind === "ready" && resource.data.connected && <Button size="sm" variant="outline" disabled={busy} onClick={() => void save({ provider: null })}>{t("검색 끄기", "Turn off")}</Button>}>
      {failure && <Alert role="alert" tone="warning" className="m-2 text-xs">{failure}</Alert>}
      <ResourceView resource={resource} label={t("웹 검색 설정", "web search setup")} onRetry={() => void refresh()}>
        {(setup) => (
          <ul className="divide-y divide-border">
            {setup.providers.map((provider) => <ProviderRow key={provider.id} provider={provider} active={setup.active_provider === provider.id} busy={busy} onSave={save} />)}
          </ul>
        )}
      </ResourceView>
    </Panel>
  );
}

interface ProviderRowProps { provider: SearchSetup["providers"][number]; active: boolean; busy: boolean; onSave: (patch: SearchSetupPatch) => Promise<boolean> }

function ProviderRow({ provider, active, busy, onSave }: ProviderRowProps) {
  const t = useCopy();
  const [key, setKey] = useState("");
  const [testing, setTesting] = useState(false);
  const [result, setResult] = useState<SearchTest | { failed: string } | null>(null);
  const { id, needs_key, configured } = provider;
  const typed = key.trim();
  const usable = configured || (needs_key && typed !== "");
  const ai = id === "ai";

  async function test() {
    setTesting(true);
    setResult(null);
    try {
      setResult(await testSearch({ provider: id, ...(typed ? { api_key: typed } : {}) }));
    } catch (error) {
      setResult({ failed: describeFailure(error) });
    } finally {
      setTesting(false);
    }
  }
  async function use() {
    if (await onSave({ provider: id, ...(typed ? { api_key: typed } : {}) })) setKey("");
  }

  return (
    <li className="space-y-2 px-3 py-2.5 text-sm" data-testid={`search-${id}`}>
      <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
        <div className="min-w-0 flex-1 basis-72">
          <p className="flex items-center gap-2 font-medium">{provider.label}{provider.recommended && <Badge>{t("추천", "Recommended")}</Badge>}<StateBadge tone={active ? "ok" : "off"}>{active ? t("사용 중", "In use") : provider.fallback ? t("예비", "Fallback") : configured && needs_key ? t("키 저장됨", "Key stored") : t("꺼짐", "Off")}</StateBadge></p>
          <p className="mt-0.5 text-xs text-muted-foreground">{t(provider.limits_ko, provider.limits_en)}{" "}
            {provider.signup_url && <><a className="underline" href={provider.signup_url} target="_blank" rel="noreferrer">{t("키 받기", "Get a key")}</a> · </>}
            <a className="underline" href={provider.terms_url} target="_blank" rel="noreferrer">{t("이용 약관", "Terms")}</a></p>
        </div>
        <Button size="sm" variant="outline" disabled={testing || busy || !usable} onClick={() => void test()}>{testing ? t("검색해 보는 중 (최대 30초)", "Searching (up to 30 s)") : t("검색 시험", "Try a search")}</Button>
        <Button size="sm" disabled={busy || !usable || (active && !typed)} onClick={() => void use()}>{busy && ai ? t("검색해 보고 켜는 중", "Trying a search first") : active && needs_key ? t("키 바꾸기", "Replace key") : t("사용하기", "Use")}</Button>
      </div>
      {provider.fallback && <p className="text-xs text-muted-foreground">{t("쓰고 있는 검색이 실패하면 대신 찾습니다. 모두 끄려면 '검색 끄기'를 누르세요.", "Takes over when the search in use fails. Turn off removes it too.")}</p>}
      {ai && !configured && <p className="text-xs text-warning-text">{t("먼저 위에서 LiteLLM을 연결해 주세요. 다른 AI 연결로는 아직 검색할 수 없습니다.", "Connect LiteLLM above first. Other AI connections cannot search yet.")}</p>}
      {ai && configured && provider.models.length > 0 && (
        <div className="max-w-sm space-y-1"><Label htmlFor="search-model">{t("검색에 쓸 모델", "Model that searches")}</Label>
          <Select id="search-model" value={provider.model ?? ""} disabled={busy} onChange={({ target }) => void onSave(target.value ? { provider: id, model: target.value } : { provider: id })}>
            <option value="">{t("자동으로 고르기", "Choose automatically")}</option>
            {[...new Set([...(provider.model ? [provider.model] : []), ...provider.models])].map((name) => <option key={name} value={name} data-original>{name}</option>)}
          </Select>
          <p className="text-xs text-muted-foreground">{t("고르면 한 번 검색해 보고, 되면 바꿉니다.", "Your choice is tried with one search before it is used.")}</p></div>
      )}
      {needs_key && (
        <div className="flex flex-wrap items-end gap-2">
          <div className="min-w-56 flex-1 space-y-1"><Label htmlFor={`search-key-${id}`}>{t("API 키", "API key")}</Label>
            <Input id={`search-key-${id}`} type="password" autoComplete="off" value={key} placeholder={configured ? t("저장됨. 바꿀 때만 새로 넣으세요", "Stored. Enter only to replace") : ""} onChange={({ target }) => setKey(target.value)} /></div>
          {configured && <Button size="sm" variant="ghost" disabled={busy} onClick={() => void onSave({ provider: id, api_key: "" })}>{t("키 지우기", "Delete key")}</Button>}
        </div>
      )}
      {result && <TestResult id={id} result={result} />}
    </li>
  );
}

function TestResult({ id, result }: { id: SearchProviderId; result: SearchTest | { failed: string } }) {
  const t = useCopy();
  const { locale } = useI18n();
  if ("failed" in result || !result.ok) {
    const reason = "failed" in result ? result.failed : (locale === "ko" && result.error_ko) || result.error;
    return <Alert role="alert" tone="warning" className="text-xs">{t("검색하지 못했습니다", "The search failed")}: {reason ?? t("이유를 알 수 없음", "unknown reason")}</Alert>;
  }
  return (
    <div role="status" className="space-y-1 text-xs">
      <p className="text-success-text">{result.results.length > 0 ? t(`검색됩니다. ${result.results.length}건을 ${(result.latency_ms / 1000).toFixed(1)}초 만에 찾았습니다.${result.model ? ` 모델: ${result.model}` : ""}`, `It works. ${result.results.length} results in ${(result.latency_ms / 1000).toFixed(1)} s.`)
        : t("연결은 됐지만 찾은 글이 없습니다.", "Connected, but nothing was found.")}</p>
      <ul className="space-y-0.5">
        {result.results.slice(0, 3).map(({ url, title, source, date, date_kind }) => (
          <li key={url}><a className="underline" href={url} target="_blank" rel="noopener noreferrer">{title}</a> <span className="text-muted-foreground">{source}{date && ` · ${date_kind === "seen" ? t("수집", "found") : date_kind === "updated" ? t("갱신", "updated") : t("발행", "published")} ${new Date(date).toLocaleDateString(locale)}`}</span></li>
        ))}
      </ul>
      {id === "gdelt" && <p className="text-muted-foreground">{t("출처", "Source")}: <a className="underline" href="https://www.gdeltproject.org/" target="_blank" rel="noreferrer">The GDELT Project</a></p>}
    </div>
  );
}
