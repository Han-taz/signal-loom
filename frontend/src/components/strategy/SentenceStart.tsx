"use client";

import { CircleAlert, CornerDownLeft, LoaderCircle, TriangleAlert } from "lucide-react";
import { useEffect, useRef, useState } from "react";

import { useTrading } from "@/components/frame/trading";
import type { Candidate } from "@/components/strategy/NewStrategyScreen";
import { Alert, Button } from "@/components/ui";
import { useCopy, useI18n } from "@/design-system/i18n";
import { describeFailure } from "@/lib/plain-error";
import { SECTIONS, sectionName } from "@/lib/rule-outline";
import { readSentence, type ReadSentence, type SentenceUnderstanding } from "@/lib/strategy-sentence";
import type { WorkflowGraph } from "@/lib/workflow-schemas";

const EXAMPLES = [
  "코스피200 ETF가 200일선 위일 때만 보유",
  "삼성전자 RSI 30 이하일 때 5% 비중으로 매수하고 RSI 70 이상이면 매도, 손절 7%",
  "엔비디아가 고점 대비 5% 떨어지고 S&P500 200일선 위일 때 5%씩 분할 매수, 손절 7%, 익절 15%",
  "테슬라 20일 신고가 돌파하면 5% 매수, 추적 손절 7%",
  "네이버 3일 연속 떨어지면 사고 5% 오르면 팔아, 손절 3%",
];

/** The server names the strategy after its rule. The ID loses the parser's prefix. */
const withPlainId = (graph: WorkflowGraph): WorkflowGraph => ({ ...graph, id: graph.id.replace(/^dna-/, "") });

/** Reads a sentence and shows what each part became, before a strategy is made. */
export function SentenceStart({ onCandidate, onBlank }: { onCandidate: (candidate: Candidate | null) => void; onBlank: () => void }) {
  const t = useCopy();
  const { client } = useTrading();
  const [text, setText] = useState("");
  const [state, setState] = useState<{ kind: "idle" } | { kind: "reading" } | { kind: "failed"; message: string } | { kind: "read"; sentence: string; answer: ReadSentence }>({ kind: "idle" });
  const request = useRef<AbortController | null>(null);
  useEffect(() => () => request.current?.abort(), []);

  function read(sentence: string) {
    if (!sentence.trim()) return;
    request.current?.abort();
    const controller = new AbortController();
    request.current = controller;
    setState({ kind: "reading" });
    onCandidate(null);
    readSentence(client, sentence.trim(), controller.signal).then((answer) => {
      if (controller.signal.aborted) return;
      setState({ kind: "read", sentence, answer });
      const partly = (answer.understanding?.not_understood.length ?? 0) > 0;
      onCandidate(answer.graph && { graph: withPlainId(answer.graph), action: partly ? t("이해한 부분만으로 편집 시작", "Edit what was understood") : undefined });
    }, (error: unknown) => {
      if (!controller.signal.aborted) setState({ kind: "failed", message: describeFailure(error) });
    });
  }

  const changed = state.kind === "read" && state.sentence !== text;
  return (
    <div className="space-y-3 p-3">
      <form onSubmit={(event) => { event.preventDefault(); read(text); }}>
        <label htmlFor="strategy-sentence" className="mb-1 block text-xs text-muted-foreground">{t("무엇을, 언제 사고, 언제 팔지 적으세요", "Say what to trade, when to buy and when to sell")}</label>
        <textarea id="strategy-sentence" data-testid="sentence-input" autoFocus rows={3} maxLength={1000} value={text} placeholder={EXAMPLES[0]}
          onChange={({ target }) => setText(target.value)}
          onKeyDown={(event) => {
            if (event.key !== "Enter" || event.shiftKey || event.nativeEvent.isComposing) return;
            event.preventDefault();
            read(text);
          }}
          className="w-full resize-y rounded-md border border-border-strong bg-surface px-2.5 py-2 text-sm leading-relaxed text-foreground placeholder:text-muted-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring" />
        <div className="mt-1.5 flex items-center gap-2">
          <Button type="submit" variant={state.kind === "read" && !changed ? "outline" : undefined} disabled={!text.trim() || state.kind === "reading"} data-testid="read-sentence">
            {state.kind === "reading" ? <LoaderCircle size={14} className="animate-spin" aria-hidden /> : <CornerDownLeft size={14} aria-hidden />}
            {changed ? t("바뀐 문장 다시 읽기", "Read again") : t("규칙으로 읽기", "Read as a rule")}
          </Button>
          {state.kind === "reading" && <Button size="sm" variant="ghost" onClick={() => { request.current?.abort(); setState({ kind: "idle" }); }}>{t("그만두기", "Stop")}</Button>}
        </div>
      </form>

      {state.kind === "failed" && <Alert role="alert" tone="error" className="text-xs">{t("문장을 읽지 못했습니다.", "Could not read the sentence.")} ({state.message})</Alert>}
      {state.kind === "read" && <Understood answer={state.answer} stale={changed} onBlank={onBlank} onSentence={(sentence) => { setText(sentence); read(sentence); }} />}
      {(state.kind === "idle" || (state.kind === "read" && !state.answer.graph)) && (
        <section aria-labelledby="sentence-examples">
          <h2 id="sentence-examples" className="mb-1 text-xs text-muted-foreground">{t("예시. 누르면 바로 읽습니다", "Examples. Click one to read it")}</h2>
          <ul className="space-y-1">
            {EXAMPLES.map((example) => (
              <li key={example}><button type="button" onClick={() => { setText(example); read(example); }}
                className="w-full rounded-md border border-border px-2.5 py-1.5 text-left text-sm hover:border-border-strong hover:bg-surface-elevated focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring">{example}</button></li>
            ))}
          </ul>
        </section>
      )}
    </div>
  );
}

const NOTHING: SentenceUnderstanding = { clauses: [], not_understood: [], reasons: [], assumptions: [], missing: [] };

/** The names that the server gives to sentences about what was typed. Its other suggestions are mere examples. */
const ABOUT_THE_TEXT: Readonly<Record<string, readonly [string, string]>> = {
  "이렇게 이해했습니다": ["이런 뜻이면 누르세요. 앱이 이 문장으로 다시 읽습니다", "Press it if this is what you mean. The app reads it again"],
  "뜻이 가까운 문장": ["말한 그대로는 만들 수 없습니다. 뜻이 가까운 문장입니다", "It cannot be built as said. This is the closest"],
  "예시": ["조건이나 숫자를 말하지 않았습니다. 이런 식으로 할 수 있습니다", "No rule or number was named. These would work"],
  "RSI 값으로 이해하기": ["숫자가 RSI 값이면 누르세요", "Press it if the number is an RSI value"],
};

function Understood({ answer, stale, onBlank, onSentence }: { answer: ReadSentence; stale: boolean; onBlank: () => void; onSentence: (sentence: string) => void }) {
  const t = useCopy();
  const ko = useI18n().locale === "ko";
  const { clauses, not_understood: lost, reasons, assumptions, missing } = answer.understanding ?? NOTHING;
  const offered = answer.suggestions.filter(({ label_ko: label }) => label in ABOUT_THE_TEXT);
  const offerTitle = ABOUT_THE_TEXT[offered[0]?.label_ko ?? ""];
  return (
    <section aria-labelledby="understood" data-testid="understanding" aria-live="polite" className={stale ? "opacity-50" : undefined}>
      <h2 id="understood" className="mb-1 text-sm font-semibold">{t("이렇게 이해했습니다", "This is how it was read")}</h2>
      {lost.length > 0 && (
        <div data-testid="not-understood" className="mb-2 rounded-md border border-warning-border bg-warning-surface px-2.5 py-2 text-sm text-warning-text">
          <p className="flex items-center gap-1.5 font-medium"><TriangleAlert size={14} className="shrink-0" aria-hidden />{t("이해하지 못해 규칙에 넣지 않은 말", "Not understood, so not in the rule")}</p>
          <ul className="mt-1 space-y-0.5 pl-5">{lost.map((words) => {
            const why = reasons.find(({ text }) => text === words);
            return (
              <li key={words} className="list-disc">
                {words}
                {why && <span className="block text-xs">{why.reason_ko}{why.instead_ko && ` ${t("이렇게는 됩니다", "This works")}: “${why.instead_ko}”`}</span>}
              </li>
            );
          })}</ul>
          <p className="mt-1 text-xs">{t("다르게 적어 보거나, 편집 화면에서 직접 더하세요.", "Say it differently, or add it yourself in the editor.")}</p>
        </div>
      )}
      {offerTitle && (
        <div data-testid="sentence-offers" className="mb-2">
          <h3 className="mb-1 text-xs text-muted-foreground">{t(offerTitle[0], offerTitle[1])}</h3>
          <ul className="space-y-1">{offered.map(({ prompt }) => (
            <li key={prompt}><button type="button" onClick={() => onSentence(prompt)}
              className="w-full rounded-md border border-border-strong px-2.5 py-1.5 text-left text-sm hover:bg-surface-elevated focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring">{prompt}</button></li>
          ))}</ul>
        </div>
      )}
      <dl className="divide-y divide-border rounded-md border border-border text-sm">
        {SECTIONS.map((section) => {
          const said = clauses.filter((clause) => clause.section === section);
          const assumed = assumptions.filter((item) => item.section === section);
          const absent = (section === "universe" || section === "entry") && missing.includes(section);
          return (
            <div key={section} className="grid grid-cols-[2.75rem_minmax(0,1fr)] gap-2 px-2.5 py-1.5" data-testid={`understood-${section}`}>
              <dt className="pt-px text-xs leading-5 text-muted-foreground">{sectionName(section, ko)}</dt>
              <dd className="min-w-0 space-y-1">
                {said.map(({ text, meaning_ko: meaning }, index) => (
                  <p key={index}><span className="font-medium">{meaning}</span><span className="block text-xs text-muted-foreground">“{text}”</span></p>
                ))}
                {assumed.map(({ text_ko: text }) => <p key={text} className="text-xs leading-5 text-muted-foreground">{text}</p>)}
                {absent && <p className="flex items-center gap-1.5 font-medium text-warning-text"><CircleAlert size={13} aria-hidden />{section === "universe" ? t("어느 종목인지 찾지 못했습니다", "No stock was found") : t("언제 살지 찾지 못했습니다", "No buying rule was found")}</p>}
                {!said.length && !assumed.length && !absent && <p className="text-xs leading-5 text-muted-foreground">{t("말하지 않음", "Not said")}</p>}
              </dd>
            </div>
          );
        })}
      </dl>
      <p className="mt-1.5 text-xs text-muted-foreground">{lost.length === 0 ? t("앱의 문장 규칙만으로 다 읽었습니다.", "The app's own sentence rules read all of it.") : t("앱의 문장 규칙으로 읽었습니다.", "Read by the app's own sentence rules.")}</p>
      {!answer.graph && (
        <p className="mt-2 text-sm">{t("이대로는 전략이 되지 않습니다. 빠진 것을 더 적거나 ", "This is not a strategy yet. Add what is missing, or ")}
          <button type="button" className="font-medium underline underline-offset-2" onClick={onBlank}>{t("빈 전략에서 직접 만드세요", "build it from a blank one")}</button>.</p>
      )}
    </section>
  );
}
