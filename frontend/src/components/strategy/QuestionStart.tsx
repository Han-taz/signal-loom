"use client";

import { useEffect, useMemo, useState, type ReactNode } from "react";

import { SymbolSearch } from "@/components/frame/SymbolSearch";
import { useTrading } from "@/components/frame/trading";
import type { Candidate } from "@/components/strategy/NewStrategyScreen";
import { rememberSymbolName, useSymbolNames } from "@/components/strategy/use-symbol-names";
import { Input, Select } from "@/components/ui";
import { useCopy, useI18n } from "@/design-system/i18n";
import { compareDecimal, percent, shiftDecimal } from "@/lib/format";
import { graphFromAnswers, PACES, STRATEGY_TECHNIQUES, type RecipeAnswers } from "@/lib/recipes";
import { symbolText } from "@/lib/rule-text";
import { DecimalStringSchema } from "@/lib/schemas";
import { PRESET_CATEGORIES } from "@/lib/strategy-library";
import { symbolCode } from "@/lib/symbols";
import { ExecutionPolicySchema, type LlmModelsResponse } from "@/lib/workflow-schemas";

const OFF = "::off";
/** Above this the default risk limits refuse the order. */
const USUAL_LIMIT = "0.20";

/** Four questions with an answer already filled in. Every change shows at once in the picture. */
export function QuestionStart({ initial, onCandidate }: { initial: RecipeAnswers; onCandidate: (candidate: Candidate | null) => void }) {
  const t = useCopy();
  const { locale, messages: { autopilot } } = useI18n();
  const ko = locale === "ko";
  const { client } = useTrading();
  const [answers, setAnswers] = useState(initial);
  const [share, setShare] = useState(() => shiftDecimal(initial.fraction, 2));
  const [models, setModels] = useState<LlmModelsResponse | null>(null);
  const names = useSymbolNames([answers.symbol]);
  const name = symbolText(answers.symbol, names, ko);
  const change = (changes: Partial<RecipeAnswers>) => setAnswers((before) => ({ ...before, ...changes }));

  useEffect(() => {
    // Without a list the server's default model can still be chosen.
    client.listLlmModels(false).then(setModels, () => undefined);
  }, [client]);

  const parsed = DecimalStringSchema.safeParse(share.trim()).data;
  const fraction = parsed && compareDecimal(parsed, "0") > 0 && compareDecimal(parsed, "100") <= 0 ? shiftDecimal(parsed, -2) : null;
  const graph = useMemo(() => fraction === null ? null : graphFromAnswers({ ...answers, name, fraction }), [answers, fraction, name]);
  useEffect(() => onCandidate(graph && { graph }), [graph, onCandidate]);

  const technique = STRATEGY_TECHNIQUES.find(({ key }) => key === answers.technique)!;
  const paces = { slow: t("신중하게, 큰 흐름만", "Slow, bigger moves"), standard: t("보통", "Standard"), fast: t("빠르게 반응", "Quick to react") };
  const permissions = { DRY_RUN: t("신호만 보여 주고 주문하지 않습니다", "Shows signals and places no order"), APPROVAL_REQUIRED: t("주문마다 내가 승인합니다", "I approve every order"), AUTO: t("모의 계좌에 바로 주문합니다", "Orders on the paper account at once") };

  const question = (number: number, title: string, children: ReactNode) => (
    <section aria-labelledby={`question-${number}`} className="space-y-2 border-b border-border p-3">
      <h2 id={`question-${number}`} className="text-sm font-semibold"><span className="sl-tabular mr-1.5 text-muted-foreground">{number}</span>{title}</h2>
      {children}
    </section>
  );

  return (
    <div>
      {question(1, t("어떤 종목인가요?", "Which stock?"), <>
        <p className="text-sm" data-testid="question-symbol">{name !== answers.symbol.ticker && name} <span className="text-xs text-muted-foreground">{symbolCode(answers.symbol, t("ko", "en") === "ko" ? "ko" : "en")}</span></p>
        <SymbolSearch label={t("종목 바꾸기", "Change the stock")} placeholder={t("다른 종목 찾기", "Find another stock")}
          onSelect={(symbol, found) => { if (found !== symbol.ticker) rememberSymbolName(symbol, { ko: found, en: found }); change({ symbol }); }} />
      </>)}
      {question(2, t("언제 사고 팔까요?", "When to buy and sell?"), <>
        <Select data-testid="question-technique" aria-label={t("기법", "Technique")} value={answers.technique} onChange={({ target }) => { const next = STRATEGY_TECHNIQUES.find(({ key }) => key === target.value); if (next) change({ technique: next.key }); }}>
          {PRESET_CATEGORIES.map((category) => {
            const items = STRATEGY_TECHNIQUES.filter((item) => item.category === category.key);
            return items.length > 0 && <optgroup key={category.key} label={category[locale]}>{items.map((item) => <option key={item.key} value={item.key}>{ko ? item.labelKo : item.labelEn}</option>)}</optgroup>;
          })}
        </Select>
        <p className="text-xs leading-relaxed text-muted-foreground">{ko ? technique.hintKo : technique.hintEn}</p>
        {technique.supportsPace && (
          <Select aria-label={t("반응 속도", "Pace")} value={answers.pace} onChange={({ target }) => { const next = PACES.find(({ key }) => key === target.value); if (next) change({ pace: next.key }); }}>
            {PACES.map(({ key, pair, single }) => <option key={key} value={key}>{paces[key]} ({(answers.technique === "sma_cross" ? pair : single).map((days) => t(`${days}일`, `${days} days`)).join(t("과 ", " and "))})</option>)}
          </Select>
        )}
      </>)}
      {question(3, t("얼마까지, 누가 주문하나요?", "How much, and who orders?"), <>
        <div className="flex items-center gap-2 text-sm">
          <label htmlFor="question-share">{t("계좌의", "Up to")}</label>
          <span className="relative w-20"><Input id="question-share" data-testid="question-share" inputMode="decimal" className="sl-tabular pr-6" value={share} aria-invalid={fraction === null} onChange={({ target }) => setShare(target.value)} />
            <span aria-hidden className="pointer-events-none absolute top-1/2 right-2.5 -translate-y-1/2 text-xs text-muted-foreground">%</span></span>
          <span>{t("까지", "of the account")}</span>
        </div>
        {fraction === null ? <p role="alert" className="text-xs text-warning-text">{t("0보다 크고 100 이하인 숫자를 적으세요.", "Enter a number above 0, up to 100.")}</p>
          : compareDecimal(fraction, USUAL_LIMIT) > 0 && <p className="text-xs text-warning-text">{t(`기본 위험 한도는 한 종목 ${percent(USUAL_LIMIT)}입니다. 넘는 주문은 거절될 수 있습니다.`, `The default risk limit is ${percent(USUAL_LIMIT)} per stock. Larger orders may be refused.`)}</p>}
        <Select aria-label={t("주문 권한", "Order permission")} value={answers.policy} onChange={({ target }) => change({ policy: ExecutionPolicySchema.parse(target.value) })}>
          {ExecutionPolicySchema.options.map((policy) => <option key={policy} value={policy}>{autopilot.policies[policy]}</option>)}
        </Select>
        <p className="text-xs text-muted-foreground">{permissions[answers.policy]}</p>
      </>)}
      {question(4, t("AI에게 한 번 더 물어볼까요?", "Ask an AI for a second opinion?"), <>
        <Select data-testid="question-model" aria-label={t("AI 모델", "AI model")} value={answers.aiModel ?? OFF} onChange={({ target }) => change({ aiModel: target.value === OFF ? null : target.value })}>
          <option value={OFF}>{t("묻지 않음", "No")}</option>
          <option value="">{t("서버 기본 모델", "The server's default model")}{models?.default_model ? ` (${models.default_model})` : ""}</option>
          {models?.models.map((model) => <option key={model} value={model} data-original>{model}</option>)}
        </Select>
        <p className="text-xs leading-relaxed text-muted-foreground">{t("AI는 매수를 막을 수만 있고 새로 사게 할 수는 없습니다. 과거 검증에는 AI 답이 들어가지 않습니다.", "The AI can only stop a buy, never start one. Tests on past prices run without it.")}</p>
      </>)}
    </div>
  );
}
