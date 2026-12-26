"use client";

import { useCallback, useState } from "react";

import { useTrading } from "@/components/frame/trading";
import { EmptyState, Input, ResourceView } from "@/components/ui";
import { useCopy } from "@/design-system/i18n";
import { getGlossary } from "@/lib/agent-api";
import { usePolledResource } from "@/lib/trading/resource";

/** The words the chat understands. Pressing an example puts it into the message field, so nothing is sent by reading. */
export function GlossaryPanel({ onUse }: { onUse: (example: string) => void }) {
  const { client } = useTrading();
  const t = useCopy();
  const [query, setQuery] = useState("");
  const load = useCallback((signal: AbortSignal) => getGlossary(client, signal), [client]);
  const { resource, refresh } = usePolledResource(load, 0);
  const wanted = query.replace(/\s/g, "").toLowerCase();
  const fits = (...texts: string[]) => !wanted || texts.some((text) => text.replace(/\s/g, "").toLowerCase().includes(wanted));
  const example = (text: string) => (
    <button type="button" onClick={() => onUse(text)} className="rounded-sm text-left underline decoration-border-strong underline-offset-2 hover:decoration-foreground">{text}</button>
  );

  return (
    <div className="space-y-4 px-3 pt-1 pb-4 text-[13px]" data-testid="agent-glossary">
      <p className="text-xs text-muted-foreground">{t("전략을 바꿀 때 이렇게 말하면 알아듣습니다. 밑줄 친 예문을 누르면 입력란에 들어갑니다.", "The chat understands these Korean words about a strategy. Press an example to put it into the message field.")}</p>
      <Input aria-label={t("용어 찾기", "Find a word")} placeholder={t("용어 찾기", "Find a word")} value={query} onChange={({ target }) => setQuery(target.value)} />
      <ResourceView resource={resource} label={t("용어사전", "glossary")} onRetry={() => void refresh()}>
        {({ frames, groups }) => {
          const forms = frames.filter(({ form, example: text, means }) => fits(form, text, means));
          const shown = groups.map((group) => ({ ...group, words: group.words.filter(({ name, means, says }) => fits(name, means, ...says)) })).filter(({ words }) => words.length > 0);
          if (forms.length + shown.length === 0) return <EmptyState title={t("찾는 말이 사전에 없습니다", "This word is not in the glossary")} detail={t("비슷한 다른 말로 찾아보세요.", "Try another word.")} />;
          return (
            <>
              {forms.length > 0 && (
                <section aria-label={t("말하는 방법", "Ways to say it")} className="space-y-1.5">
                  <h4 className="text-xs font-semibold text-muted-foreground">{t("말하는 방법", "Ways to say it")}</h4>
                  <dl className="divide-y divide-border">
                    {forms.map(({ form, example: text, means }) => (
                      <div key={form} className="py-1.5"><dt className="font-medium">{form}</dt><dd>{example(text)}</dd><dd className="text-xs text-muted-foreground">{means}</dd></div>
                    ))}
                  </dl>
                </section>
              )}
              {shown.map(({ title, words }) => (
                <section key={title} aria-label={title} className="space-y-1.5">
                  <h4 className="text-xs font-semibold text-muted-foreground">{title}</h4>
                  <dl className="divide-y divide-border">
                    {words.map((word) => (
                      <div key={word.name} className="py-1.5">
                        <dt className="font-medium">{word.name}</dt>
                        <dd className="break-words">{word.says.join(" · ")}</dd>
                        <dd className="text-xs text-muted-foreground">{word.means}</dd>
                        {word.example && <dd className="text-xs">{t("예: ", "Example: ")}{example(word.example)}</dd>}
                      </div>
                    ))}
                  </dl>
                </section>
              ))}
            </>
          );
        }}
      </ResourceView>
    </div>
  );
}
