"use client";

import { useState } from "react";

import { SourceList } from "@/components/agent/AnswerParts";
import { useTrading } from "@/components/frame/trading";
import { Badge, Button, Input, Label, ResourceView, StateBadge } from "@/components/ui";
import { useCopy, useI18n } from "@/design-system/i18n";
import { connectSearch, testSearch } from "@/lib/agent-api";
import type { SearchProviderId, SearchStatus, SearchTest } from "@/lib/agent-schemas";
import type { Resource } from "@/lib/trading/resource";
import { describeFailure } from "@/lib/plain-error";

interface SearchSetupProps {
  resource: Resource<SearchStatus>;
  onChanged: () => Promise<void>;
}

/** Connects the news search. Until then nothing leaves the server, and the agent has no search tool. */
export function SearchSetup({ resource, onChanged }: SearchSetupProps) {
  const { client } = useTrading();
  const { locale } = useI18n();
  const ko = locale === "ko";
  const t = useCopy();
  const [key, setKey] = useState("");
  const [busy, setBusy] = useState<string | null>(null);
  const [failure, setFailure] = useState<string | null>(null);
  const [test, setTest] = useState<SearchTest | null>(null);

  async function run(name: string, action: () => Promise<unknown>) {
    setBusy(name);
    setFailure(null);
    try {
      await action();
    } catch (error) {
      setFailure(describeFailure(error));
    } finally {
      setBusy(null);
    }
  }
  const connect = (provider: SearchProviderId | null, apiKey?: string) => run(`connect:${provider}`, async () => {
    await connectSearch(client, provider, apiKey);
    setKey("");
    await onChanged();
  });

  return (
    <ResourceView resource={resource} label={t("뉴스 검색 설정", "news search")} onRetry={() => void onChanged()}>
      {(status) => (
        <div className="space-y-3 p-3 text-xs">
          <p>{t("AI가 뉴스를 찾으려면 검색 서비스가 하나 필요합니다. 검색어만 밖으로 나가고, 보유 종목과 금액은 보내지 않습니다.", "The agent needs one search service to find news. Only the search words leave this server, never your holdings or amounts.")}</p>
          {status.providers.map((provider) => {
            const active = status.active_provider === provider.id;
            const typed = key.trim();
            return (
              <section key={provider.id} aria-label={provider.label} className="space-y-1.5 rounded-md border border-border p-2.5">
                <div className="flex items-center gap-2">
                  <h4 className="text-[13px] font-semibold">{provider.label}</h4>
                  {provider.recommended && <Badge>{t("추천", "Recommended")}</Badge>}
                  {active ? <StateBadge tone="ok">{t("사용 중", "In use")}</StateBadge> : provider.fallback ? <span className="text-muted-foreground">{t("실패하면 대신 검색", "Takes over on failure")}</span> : provider.needs_key && <span className="text-muted-foreground">{provider.configured ? t("키 저장됨", "Key saved") : t("키 필요", "Needs a key")}</span>}
                </div>
                <p className="text-muted-foreground">{ko ? provider.limits_ko : provider.limits_en}</p>
                {provider.id === "ai" && !provider.configured && <p>{t("먼저 설정 > AI 연결에서 LiteLLM을 연결해 주세요.", "Connect LiteLLM under Settings > AI first.")}</p>}
                {provider.needs_key && (
                  <div className="space-y-1">
                    <Label htmlFor={`search-key-${provider.id}`}>{provider.configured ? t("새 API 키 (바꿀 때만)", "New API key (only to replace it)") : t("API 키", "API key")}</Label>
                    <Input id={`search-key-${provider.id}`} type="password" autoComplete="off" value={key} onChange={({ target }) => setKey(target.value)} />
                  </div>
                )}
                <div className="flex flex-wrap items-center gap-1.5">
                  {active && !typed ? <Button size="sm" variant="outline" disabled={busy !== null} onClick={() => void connect(null)}>{t("끄기", "Turn off")}</Button>
                    : <Button size="sm" disabled={busy !== null || !(provider.configured || (provider.needs_key && typed))} onClick={() => void connect(provider.id, typed || undefined)}>
                      {busy === `connect:${provider.id}` ? t("연결 중", "Connecting") : active ? t("키 바꾸기", "Replace key") : t("연결", "Connect")}
                    </Button>}
                  <Button size="sm" variant="outline" disabled={busy !== null || !(provider.configured || (provider.needs_key && typed))}
                    onClick={() => void run(`test:${provider.id}`, async () => { setTest(null); setTest(await testSearch(client, provider.id, typed || undefined)); })}>
                    {busy === `test:${provider.id}` ? t("시험 중 (최대 30초)", "Testing (up to 30 s)") : t("시험 검색", "Test")}
                  </Button>
                  {provider.needs_key && provider.configured && <Button size="sm" variant="ghost" disabled={busy !== null} onClick={() => void connect(provider.id, "")}>{t("키 지우기", "Delete key")}</Button>}
                  <a href={provider.terms_url} target="_blank" rel="noopener noreferrer" className="ml-auto underline underline-offset-2">{t("이용 조건", "Terms")}</a>
                  {provider.signup_url && !provider.configured && <a href={provider.signup_url} target="_blank" rel="noopener noreferrer" className="underline underline-offset-2">{t("키 발급", "Get a key")}</a>}
                </div>
                {test?.provider === provider.id && (test.ok
                  ? <div role="status" className="space-y-1.5"><p>{t(`시험 성공, ${(test.latency_ms / 1000).toFixed(1)}초`, `It works, ${(test.latency_ms / 1000).toFixed(1)} s`)}</p><SourceList sources={test.results.slice(0, 2)} /></div>
                  : <p role="alert" className="text-warning-text">{t("시험에 실패했습니다: ", "The test failed: ")}{(ko && test.error_ko) || test.error}</p>)}
              </section>
            );
          })}
          {failure && <p role="alert" className="text-warning-text">{failure}</p>}
        </div>
      )}
    </ResourceView>
  );
}
