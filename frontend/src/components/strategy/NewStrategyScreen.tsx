"use client";

import { ArrowRight, ChevronLeft } from "lucide-react";
import Link from "next/link";
import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";

import { TabStrip } from "@/components/frame/TabStrip";
import { useTrading } from "@/components/frame/trading";
import { useWorkbench } from "@/components/frame/workbench";
import { BlankStart } from "@/components/strategy/BlankStart";
import { LibraryStart } from "@/components/strategy/LibraryStart";
import { QuestionStart } from "@/components/strategy/QuestionStart";
import { RulePicture } from "@/components/strategy/RulePicture";
import { SentenceStart } from "@/components/strategy/SentenceStart";
import { StrategyEditor } from "@/components/strategy/StrategyEditor";
import { Alert, Button } from "@/components/ui";
import { useCopy } from "@/design-system/i18n";
import { blankGraph } from "@/lib/rule-actions";
import { answersFromQuery, type StudioQuery } from "@/lib/recipes";
import type { SymbolId } from "@/lib/schemas";
import { dropDraft, NEW_DRAFT, readDraft, type StrategyDraft } from "@/lib/strategy-drafts";
import { takeStrategyDraft, useStrategyDraft } from "@/lib/strategy-editor-bridge";
import { STRATEGY_PRESETS } from "@/lib/workflow-graph";
import type { WorkflowGraph } from "@/lib/workflow-schemas";

const WAYS = ["sentence", "library", "blank", "questions"] as const;
type Way = (typeof WAYS)[number];

/** A strategy somebody can look at before it is opened, and what the button says about it. */
export interface Candidate { readonly graph: WorkflowGraph; readonly action?: string }

/** An ID that no saved strategy uses, so the first save never meets a conflict. */
export function freeId(wanted: string, taken: ReadonlySet<string>): string {
  if (!taken.has(wanted)) return wanted;
  const base = wanted.slice(0, 58);
  let count = 2;
  while (taken.has(`${base}-${count}`)) count += 1;
  return `${base}-${count}`;
}

/** A name that no saved strategy has: "이름", then "이름 2". */
export function freeName(wanted: string, taken: ReadonlySet<string>): string {
  let name = wanted;
  for (let count = 2; taken.has(name); count += 1) name = `${wanted} ${count}`;
  return name;
}

/** Four ways to a new strategy. Each shows the rule as a graph and as sentences before anything is made. */
export function NewStrategyScreen({ query }: { query: StudioQuery }) {
  const t = useCopy();
  const { client } = useTrading();
  const { setDockHeld, phone } = useWorkbench();
  const [link] = useState(() => answersFromQuery(query));
  const [way, setWay] = useState<Way>(link.given ? "questions" : "sentence");
  const [candidates, setCandidates] = useState<Partial<Record<Way, Candidate | null>>>({});
  const [taken, setTaken] = useState<ReadonlySet<string>>(new Set());
  const [names, setNames] = useState<ReadonlySet<string>>(new Set());
  const [opened, setOpened] = useState<WorkflowGraph | null>(null);
  const [left, setLeft] = useState<StrategyDraft | null>(null);
  const handed = useStrategyDraft();

  useEffect(() => {
    setLeft(readDraft(NEW_DRAFT));
    const controller = new AbortController();
    // Without the list a taken ID is caught when saving, and the editor explains it.
    client.listWorkflows(controller.signal).then((saved) => {
      setTaken(new Set(saved.map(({ id }) => id)));
      setNames(new Set(saved.map(({ name }) => name)));
    }, () => undefined);
    return () => controller.abort();
  }, [client]);
  useEffect(() => {
    if (opened) return;
    setDockHeld(true);
    return () => setDockHeld(false);
  }, [opened, setDockHeld]);

  // Another screen handed over a whole strategy. An open editor takes it by itself, as one undo step.
  const isOpen = useRef(false);
  isOpen.current = opened !== null;
  useEffect(() => {
    if (!handed || isOpen.current) return;
    const graph = takeStrategyDraft();
    if (graph) setOpened(graph);
  }, [handed]);

  const create = useCallback((graph: WorkflowGraph) => {
    setOpened({ ...graph, id: freeId(graph.id, taken), name: freeName(graph.name, names) });
  }, [taken, names]);
  const offer = useCallback((from: Way, candidate: Candidate | null) => {
    setCandidates((before) => ({ ...before, [from]: candidate }));
  }, []);
  const offerSentence = useCallback((candidate: Candidate | null) => offer("sentence", candidate), [offer]);
  const offerLibrary = useCallback((candidate: Candidate | null) => offer("library", candidate), [offer]);
  const offerQuestions = useCallback((candidate: Candidate | null) => offer("questions", candidate), [offer]);

  if (opened) return <StrategyEditor graph={opened} revision={0} takesHandover />;

  function startBlank(symbol: SymbolId, name: string) {
    const slug = symbol.ticker.toLowerCase().replace(/[^a-z0-9]+/g, "-") || "stock";
    create(blankGraph(symbol, t(`${name} 새 전략`, `${name} strategy`), `${symbol.exchange.toLowerCase()}-${slug}`));
  }

  const candidate = candidates[way] ?? null;
  const hints: Record<Way, string> = {
    sentence: t("왼쪽에 문장을 적으면 여기에 그래프와 문장으로 보입니다.", "Write a sentence and its graph appears here."),
    library: t("왼쪽에서 전략을 고르면 여기에 그래프와 문장으로 보입니다.", "Pick a strategy to see it here."),
    blank: t("종목을 고르면 편집 화면이 열립니다. 조건은 그래프나 문장 어느 쪽에서든 더할 수 있습니다.", "Choose a stock to open the editor. Add conditions from the graph or the sentences."),
    questions: "",
  };
  const bodies: Record<Way, ReactNode> = {
    sentence: <SentenceStart onCandidate={offerSentence} onBlank={() => setWay("blank")} />,
    library: <LibraryStart onCandidate={offerLibrary} onOpen={create} />,
    blank: <BlankStart onStart={startBlank} />,
    questions: <QuestionStart initial={link.answers} onCandidate={offerQuestions} />,
  };

  return (
    <div className="flex h-full min-h-0 flex-col max-[759px]:h-auto">
      <header className="shrink-0 border-b border-border bg-surface">
        <div className="flex min-h-11 items-center gap-2 px-2">
          <Link href="/strategies" aria-label={t("전략 목록", "All strategies")} className="grid size-7 shrink-0 place-items-center rounded-md text-muted-foreground hover:bg-surface-elevated"><ChevronLeft size={17} aria-hidden /></Link>
          <h1 className="text-base font-semibold">{t("새 전략", "New strategy")}</h1>
          <p className="truncate text-xs text-muted-foreground max-[759px]:hidden">{t("저장하기 전에는 아무것도 만들어지지 않습니다", "Nothing is made until you save")}</p>
        </div>
        <div className="h-9 px-1 max-[759px]:h-11">
          <TabStrip idPrefix="new-strategy" label={t("시작하는 방법", "Ways to start")} active={way} onSelect={setWay} tabs={[
            { id: "sentence", label: t("문장으로", "By sentence") }, { id: "library", label: t("모음에서", "Library"), count: STRATEGY_PRESETS.length },
            { id: "blank", label: t("빈 전략", "Blank") }, { id: "questions", label: t("질문 네 개", "Four questions") },
          ]} />
        </div>
      </header>
      {left && (
        <div role="status" data-testid="draft-left" className="flex shrink-0 flex-wrap items-center gap-2 border-b border-border bg-surface-elevated px-3 py-1.5 text-xs">
          <span className="min-w-0 truncate">{t(`저장하지 않은 새 전략 ‘${left.graph.name}’이 남아 있습니다 (${new Date(left.at).toLocaleString("ko-KR", { dateStyle: "short", timeStyle: "short" })})`,
            `“${left.graph.name}” was never saved (${new Date(left.at).toLocaleString("en-US", { dateStyle: "short", timeStyle: "short" })})`)}</span>
          <Button size="sm" variant="outline" onClick={() => setOpened(left.graph)}>{t("이어서 쓰기", "Continue")}</Button>
          <Button size="sm" variant="ghost" onClick={() => { dropDraft(NEW_DRAFT); setLeft(null); }}>{t("버리기", "Discard")}</Button>
        </div>
      )}
      {link.rejected && way === "questions" && (
        <Alert role="status" tone="warning" data-testid="studio-link-rejected" className="m-2 shrink-0 text-xs">
          {t("링크의 종목이나 기법을 알 수 없어 기본값을 넣었습니다. 종목과 기법을 확인하세요.", "This link has an unknown stock or technique, so the defaults are shown. Check both.")}
        </Alert>
      )}
      <div className="grid min-h-0 flex-1 grid-cols-[minmax(20rem,26rem)_minmax(0,1fr)] max-[759px]:block">
        {WAYS.map((id) => (
          <div key={id} role="tabpanel" id={`new-strategy-panel-${id}`} aria-labelledby={`new-strategy-tab-${id}`} hidden={way !== id}
            className="min-h-0 overflow-y-auto border-r border-border bg-surface max-[759px]:max-h-[70dvh] max-[759px]:border-r-0 max-[759px]:border-b">{bodies[id]}</div>
        ))}
        <section aria-label={t("미리 보기", "Preview")} data-testid="new-strategy-preview" className="flex min-h-0 min-w-0 flex-col max-[759px]:h-[36rem]">
          {candidate ? (
            <RulePicture graph={candidate.graph} initialFace={phone ? "outline" : "graph"} action={
              <Button className="shrink-0" data-testid="create-strategy" onClick={() => create(candidate.graph)}>{candidate.action ?? t("이 규칙으로 편집 시작", "Edit this strategy")}<ArrowRight size={15} aria-hidden /></Button>
            } />
          ) : <p className="m-auto max-w-sm p-6 text-center text-sm text-muted-foreground">{hints[way]}</p>}
        </section>
      </div>
    </div>
  );
}
