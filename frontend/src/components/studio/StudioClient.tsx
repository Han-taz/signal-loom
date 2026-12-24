"use client";

import { Badge } from "@astryxdesign/core/Badge";
import { Button } from "@astryxdesign/core/Button";
import { Card } from "@astryxdesign/core/Card";
import { Grid } from "@astryxdesign/core/Grid";
import { Heading } from "@astryxdesign/core/Heading";
import { HStack } from "@astryxdesign/core/HStack";
import { SegmentedControl, SegmentedControlItem } from "@astryxdesign/core/SegmentedControl";
import { TextInput } from "@astryxdesign/core/TextInput";
import { Tab, TabList } from "@astryxdesign/core/TabList";
import { Text } from "@astryxdesign/core/Text";
import { VStack } from "@astryxdesign/core/VStack";
import { ArrowRight, CircleAlert, History, LayoutGrid, Library, ListOrdered, Plus, Redo2, RotateCcw, Save, Sparkles, Trash2, Undo2, Workflow } from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import {
  COPILOT_APPLY_GRAPH_EVENT,
  COPILOT_WORKFLOW_DELETED_EVENT,
  publishCopilotContext,
} from "@/components/copilot/copilot-events";
import { CopilotPanel } from "@/components/copilot/CopilotPanel";
import { AutopilotActions } from "@/components/AutopilotActions";
import { useTradingStatus, Workspace } from "@/components/Workspace";
import { AI_PROVIDERS_CHANGED_EVENT } from "@/components/settings/AIProvidersPanel";
import { BacktestPanel, FillsPanel } from "@/components/studio/BacktestPanel";
import { BacktestStory } from "@/components/studio/BacktestStory";
import { BlockPalette } from "@/components/studio/BlockPalette";
import { IssueList } from "@/components/studio/IssueList";
import { NodeInspector } from "@/components/studio/NodeInspector";
import { PresetPicker } from "@/components/studio/PresetPicker";
import { RecipeQuestions, RulePreview } from "@/components/studio/RecipeQuestions";
import { RobustnessCard } from "@/components/studio/RobustnessCard";
import { SchedulerPanel } from "@/components/studio/SchedulerPanel";
import { StrategyDnaBar } from "@/components/studio/StrategyDnaBar";
import { summarizeConfig } from "@/components/studio/StrategyNodeCard";
import { SaveProblemAlert, UnsavedChangesDialog } from "@/components/studio/StudioPrompts";
import { useLeaveWarning, useWorkflowDocument } from "@/components/studio/use-workflow-document";
import { useEditorShortcuts, useWorkflowEditor } from "@/components/studio/use-workflow-editor";
import { WorkflowCanvas } from "@/components/studio/WorkflowCanvas";
import { Alert, Label, Select } from "@/components/ui";
import { useI18n } from "@/design-system/i18n";
import { ApiRequestError, SignalLoomApiClient } from "@/lib/api";
import { decimalSign, formatMoney } from "@/lib/format";
import { stockName, translateStrategy, type PlainRules } from "@/lib/plain-strategy";
import {
  buildTechniqueGraph,
  currentPace,
  detectTechnique,
  PACES,
  recipeForSymbol,
  recipeFromQuery,
  withAiGuard,
  type StrategyTechniqueKey,
  type StudioQuery,
} from "@/lib/recipes";
import { DecimalStringSchema } from "@/lib/schemas";
import { refineStrategyDna, verifyStrategyDna } from "@/lib/strategy-dna-api";
import type {
  RobustnessReport,
  StrategyDnaCompileResponse,
  StrategyDnaDiffItem,
  StrategySpec,
} from "@/lib/strategy-dna-schemas";
import { blocksAfter, buildBlockCatalog, localized, type LocalizedText } from "@/lib/workflow-blocks";
import {
  autoLayout,
  contentKey,
  docFromGraph,
  duplicateNode,
  flowOrder,
  insertBlock,
  MAX_NODES,
  portStates,
  removalProblem,
  removeNodes,
  setSources,
  suggestSource,
  updateConfig,
  type EditorDoc,
} from "@/lib/workflow-editor";
import {
  flowToWorkflowGraph,
  matchingPreset,
  replayDays,
  resolveGraphSymbols,
  resolveSamples,
  usesStarterSamples,
  workflowGraphToFlow,
} from "@/lib/workflow-graph";
import { ExecutionPolicySchema } from "@/lib/workflow-schemas";
import type {
  BacktestFillTiming,
  BacktestResult,
  LlmModelsResponse,
  NodeTypeDescriptor,
  OHLCVBar,
  ScheduleCreateRequest,
  StrategyRunSummary,
  StrategySchedule,
  SymbolSearchItem,
  WorkflowGraph,
} from "@/lib/workflow-schemas";
import { validateDoc } from "@/lib/workflow-validate";

interface StudioClientProps {
  apiClient?: SignalLoomApiClient;
  initialQuery?: StudioQuery;
}

export function StudioClient({ apiClient, initialQuery }: StudioClientProps) {
  const { locale, messages } = useI18n();
  const ko = locale === "ko";
  const s = messages.studio;
  const copy = messages.workspace;

  const client = useMemo(
    () => apiClient ?? new SignalLoomApiClient(),
    [apiClient],
  );

  const { graph: initialGraph, rejected: queryRejected } = useMemo(() => recipeFromQuery(initialQuery ?? {}), [initialQuery]);
  const initialBarSource = useMemo(
    () => usesStarterSamples(workflowGraphToFlow(initialGraph).nodes) ? "sample" as const : "kis" as const,
    [initialGraph],
  );
  const editor = useWorkflowEditor(initialGraph);
  const { doc, view, selectedId: selectedNodeId, edit, selectNode, undo, redo } = editor;
  const { meta, nodes } = doc;
  const { execution_policy: executionPolicy } = meta;
  const safety = useTradingStatus(client);
  const [easy, setEasy] = useState(true);
  const [activating, setActivating] = useState(false);
  const [activation, setActivation] = useState<{ key: string; schedule: StrategySchedule } | null>(null);
  const [activationError, setActivationError] = useState<{ key: string; saved: boolean } | null>(null);
  const attempt = useRef<{ key: string; id: string } | null>(null);
  const activationRequest = useRef<AbortController | null>(null);
  useEffect(() => () => activationRequest.current?.abort(), []);
  const [mode, setMode] = useState("guided");
  const [splitCopilot, setSplitCopilot] = useState(false);
  /** The open palette; `after` is the block its pick will follow. */
  const [palette, setPalette] = useState<{ after: string | null } | null>(null);
  const [browsing, setBrowsing] = useState(false);
  const [panel, setPanel] = useState("results");
  const [inspect, setInspect] = useState(false);
  const [dnaSpec, setDnaSpec] = useState<StrategySpec | null>(null);
  const [dnaDiff, setDnaDiff] = useState<readonly StrategyDnaDiffItem[]>([]);
  const [dnaSource, setDnaSource] = useState<"llm" | "rule_fallback" | null>(null);
  const [dnaSummaryKo, setDnaSummaryKo] = useState("");
  const [dnaWarnings, setDnaWarnings] = useState<readonly string[]>([]);
  const [robustnessReport, setRobustnessReport] = useState<RobustnessReport | null>(null);
  const [verifyingDna, setVerifyingDna] = useState(false);

  const [nodeCatalog, setNodeCatalog] = useState<NodeTypeDescriptor[]>([]);
  const [llmModels, setLlmModels] = useState<LlmModelsResponse | null>(null);
  const [selectedStockLabel, setSelectedStockLabel] = useState<string | null>(null);
  const [savedWorkflows, setSavedWorkflows] = useState<WorkflowGraph[]>([]);
  const [schedules, setSchedules] = useState<StrategySchedule[]>([]);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const [saveBlocked, setSaveBlocked] = useState(false);
  /** Shown only while the refused block is still selected in the same strategy version. */
  const [removalRefusal, setRemovalRefusal] = useState<{ key: string; nodeId: string; text: LocalizedText } | null>(null);

  // Backtest state
  const [barSource, setBarSource] = useState<"sample" | "kis">(initialBarSource);
  const [initialCashKrw, setInitialCashKrw] = useState("10000000");
  const [initialCashUsd, setInitialCashUsd] = useState("10000");
  const [fillTiming, setFillTiming] = useState<BacktestFillTiming>("next_open");
  const [killSwitchSim, setKillSwitchSim] = useState(false);
  const [runningBacktest, setRunningBacktest] = useState(false);
  const [backtestError, setBacktestError] = useState<string | null>(null);
  const [run, setRun] = useState<{
    key: string;
    result: BacktestResult;
    bars: OHLCVBar[];
    source: "sample" | "broker" | "cache";
  } | null>(null);
  const samples = useMemo(() => resolveSamples(nodes), [nodes]);
  const graphSymbols = useMemo(() => resolveGraphSymbols(nodes), [nodes]);
  const kisDays = replayDays(nodes);
  const config = {
    initial_cash_krw: initialCashKrw.trim(), initial_cash_usd: initialCashUsd.trim(),
    fill_timing: fillTiming, kill_switch_active: killSwitchSim,
  };
  const graphKey = `${view}:${contentKey(doc)}`;
  const catalog = useMemo(() => buildBlockCatalog(nodeCatalog), [nodeCatalog]);
  const offered = useMemo(() => [...catalog.values()].filter(({ type }) =>
    !nodeCatalog.length || nodeCatalog.some((item) => item.type === type)), [catalog, nodeCatalog]);
  const issues = useMemo(() => validateDoc(doc, catalog), [doc, catalog]);
  const errors = issues.filter(({ severity }) => severity === "error");
  const runKey = graphKey + JSON.stringify({ ...config, barSource });
  const stale = run !== null && run.key !== runKey;
  const result = stale ? null : run?.result ?? null;
  const resultBars = stale ? null : run?.bars ?? null;
  const resultSource = stale ? null : run?.source ?? null;
  const canBacktest = barSource === "kis" ? !!graphSymbols : !!samples;
  const currency = (barSource === "kis" ? graphSymbols?.currency : samples?.currency) ?? graphSymbols?.currency ?? "KRW";
  const cashInput = currency === "KRW" ? config.initial_cash_krw : config.initial_cash_usd;
  const cash = DecimalStringSchema.safeParse(cashInput).success && decimalSign(cashInput) > 0 ? cashInput : null;
  let graph: WorkflowGraph | null = null;
  try {
    graph = flowToWorkflowGraph(meta, nodes, doc.edges);
  } catch {
    graph = null;
  }
  const rules = translateStrategy(graph, locale);
  const supported = !!graphSymbols && !!rules.symbol && rules.supported && (currency === "KRW" || rules.orderKind === "limit");
  const confirmed = activation?.key === graphKey ? activation.schedule : null;
  const catalogRequest = useRef<AbortController | null>(null);
  const llmModelsRequest = useRef<AbortController | null>(null);

  const refreshLlmModels = useCallback(async (refresh = false) => {
    llmModelsRequest.current?.abort();
    const controller = new AbortController();
    llmModelsRequest.current = controller;
    try {
      const response = await client.listLlmModels(refresh, controller.signal);
      if (controller.signal.aborted) return;
      setLlmModels(response);
    } catch {
      // Fail-soft: model picker still allows server default or manual entry.
    }
  }, [client]);

  const refreshCatalogAndSaved = useCallback(async () => {
    catalogRequest.current?.abort();
    const controller = new AbortController();
    catalogRequest.current = controller;
    const { signal } = controller;
    try {
      const [catalog, saved, schedList] = await Promise.all([
        client.listWorkflowNodeTypes(signal),
        client.listWorkflows(signal),
        client.listSchedules(signal),
      ]);
      if (signal.aborted) return;
      setNodeCatalog(catalog);
      setSavedWorkflows(saved);
      setSchedules(schedList);
    } catch (err) {
      if (signal.aborted) return;
      setErrorMessage(
        err instanceof Error ? err.message : messages.errors.apiReachFailed,
      );
    }
  }, [client, messages.errors.apiReachFailed]);

  const file = useWorkflowDocument(client, editor, refreshCatalogAndSaved);
  const { forget } = file;
  useLeaveWarning(file.dirty, ko
    ? "저장하지 않은 변경이 있어요. 이 화면을 떠날까요?"
    : "You have unsaved changes. Leave this page?");

  const matchPriceSource = useCallback((next: WorkflowGraph) => {
    if (!usesStarterSamples(workflowGraphToFlow(next).nodes)) setBarSource("kis");
  }, []);

  const { replace } = editor;
  /** Swaps in a whole strategy as one undoable edit. */
  const applyGraph = useCallback((next: WorkflowGraph) => {
    replace(next);
    setBacktestError(null);
    setErrorMessage(null);
  }, [replace]);

  const applyCopilotGraph = useCallback((next: WorkflowGraph) => {
    applyGraph(next);
    matchPriceSource(next);
  }, [applyGraph, matchPriceSource]);

  const handleWorkflowDeleted = useCallback((id: string) => {
    forget(id);
    void refreshCatalogAndSaved();
  }, [forget, refreshCatalogAndSaved]);

  useEffect(() => {
    publishCopilotContext({
      page: "/studio",
      activeWorkflow: graph,
      activeWorkflowKey: graphKey,
      selectedNodeId,
    });
  }, [graph, graphKey, selectedNodeId]);

  useEffect(() => {
    function onApply(e: Event) {
      const detail = (e as CustomEvent<WorkflowGraph>).detail;
      if (detail) applyCopilotGraph(detail);
    }
    function onDeleted(e: Event) {
      handleWorkflowDeleted((e as CustomEvent<string>).detail);
    }
    window.addEventListener(COPILOT_APPLY_GRAPH_EVENT, onApply);
    window.addEventListener(COPILOT_WORKFLOW_DELETED_EVENT, onDeleted);
    return () => {
      window.removeEventListener(COPILOT_APPLY_GRAPH_EVENT, onApply);
      window.removeEventListener(COPILOT_WORKFLOW_DELETED_EVENT, onDeleted);
    };
  }, [applyCopilotGraph, handleWorkflowDeleted]);

  useEffect(() => {
    void refreshCatalogAndSaved();
    void refreshLlmModels(false);
    const onProvidersChanged = () => {
      void refreshLlmModels(true);
    };
    window.addEventListener(AI_PROVIDERS_CHANGED_EVENT, onProvidersChanged);
    return () => {
      window.removeEventListener(AI_PROVIDERS_CHANGED_EVENT, onProvidersChanged);
      catalogRequest.current?.abort();
      llmModelsRequest.current?.abort();
    };
  }, [refreshCatalogAndSaved, refreshLlmModels]);

  function handleDnaCompiled(resp: StrategyDnaCompileResponse) {
    if (resp.spec) setDnaSpec(resp.spec);
    setDnaDiff(resp.diff);
    setDnaSource(resp.source === "llm" || resp.source === "rule_fallback" ? resp.source : null);
    setDnaSummaryKo(resp.summary_ko);
    setDnaWarnings(resp.warnings);
    if (resp.graph) {
      applyGraph(resp.graph);
    }
    if (resp.spec) {
      setVerifyingDna(true);
      void verifyStrategyDna({ spec: resp.spec })
        .then((report) => setRobustnessReport(report))
        .catch(() => setRobustnessReport(null))
        .finally(() => setVerifyingDna(false));
    }
  }

  async function handleQuickRefine(instruction: string) {
    if (!dnaSpec) return;
    setVerifyingDna(true);
    try {
      const refined = await refineStrategyDna({ current_spec: dnaSpec, instruction });
      handleDnaCompiled(refined);
    } catch {
      setVerifyingDna(false);
    }
  }

  function addBlock(type: string, after: string | null) {
    const request = after ? { after } : suggestSource(doc, catalog, type, selectedNodeId);
    const added = insertBlock(doc, catalog, { type, ...request });
    edit(() => added.doc, { select: added.id });
    setPalette(null);
    setInspect(true);
  }

  const duplicate = useCallback((id: string | null) => {
    if (!id || doc.nodes.length >= MAX_NODES) return;
    const copy = duplicateNode(doc, catalog, id);
    if (copy) edit(() => copy.doc, { select: copy.id });
  }, [doc, catalog, edit]);
  const duplicateSelected = useCallback(() => duplicate(selectedNodeId), [duplicate, selectedNodeId]);
  const shortcutsOn = !easy && !palette && !browsing && !file.waiting;
  useEditorShortcuts(shortcutsOn, { undo, redo, duplicate: duplicateSelected });

  function deleteNode(id: string) {
    const text = removalProblem(doc, catalog, [id]);
    setRemovalRefusal(text && { key: graphKey, nodeId: id, text });
    if (!text) edit((current) => removeNodes(current, catalog, [id]));
  }

  const canAddAfter = useCallback(
    (type: string) => nodes.length < MAX_NODES && blocksAfter(offered, type).length > 0,
    [nodes.length, offered],
  );
  const addAfter = useCallback((id: string) => setPalette({ after: id }), []);

  function withPace(target: EditorDoc, key: string, windows: PlainRules["windows"]): EditorDoc {
    const pace = PACES.find((item) => item.key === key);
    if (!pace || !windows) return target;
    const left = updateConfig(target, windows.left, { period: windows.right ? pace.pair[0] : pace.single[0] });
    return windows.right ? updateConfig(left, windows.right, { period: pace.pair[1] }) : left;
  }

  function changePace(key: string) {
    edit((current) => withPace(current, key, rules.windows));
  }

  function changeSymbol(item: SymbolSearchItem) {
    const activeAiModel = rules.aiEnabled ? (rules.aiModel ?? "") : null;
    const displayName = ko ? item.name_ko : item.name_en;
    const currentTech = detectTechnique(rules);
    const keepNonDefaultTech = currentTech && currentTech !== "sma_cross" && currentTech !== "momentum";
    const preset = keepNonDefaultTech
      ? buildTechniqueGraph(currentTech, item.symbol, executionPolicy, rules.fraction ?? "0.10", activeAiModel, displayName)
      : recipeForSymbol(item.symbol, executionPolicy, rules.fraction ?? "0.10", activeAiModel, displayName);
    setSelectedStockLabel(displayName);
    const paced = keepNonDefaultTech ? docFromGraph(preset)
      : withPace(docFromGraph(preset), currentPace(rules) ?? "standard", translateStrategy(preset, locale).windows);
    applyGraph(flowToWorkflowGraph(paced.meta, paced.nodes, paced.edges));
    matchPriceSource(preset);
  }

  function changeTechnique(technique: StrategyTechniqueKey) {
    if (!rules.symbol) return;
    const activeAiModel = rules.aiEnabled ? (rules.aiModel ?? "") : null;
    const nextGraph = buildTechniqueGraph(
      technique,
      rules.symbol,
      executionPolicy,
      rules.fraction ?? "0.10",
      activeAiModel,
      selectedStockLabel ?? undefined,
    );
    applyGraph(nextGraph);
    matchPriceSource(nextGraph);
  }

  function changeAiModel(model: string | null) {
    if (graph) applyGraph(withAiGuard(graph, model));
  }

  function resetEasyRules() {
    setSelectedStockLabel(null);
    setActivation(null);
    setActivationError(null);
    setBarSource(initialBarSource);
    applyGraph(initialGraph);
  }

  function changeAllocation(fraction: string) {
    const sizer = nodes.find(({ data }) => data.nodeType === "position_sizer");
    if (sizer) edit((current) => updateConfig(current, sizer.id, { equity_fraction: fraction }), { tag: "allocation" });
  }

  async function activate() {
    if (!graph || !rules.symbol || !supported || !safety.paperReady || activationRequest.current || confirmed) return;
    const controller = new AbortController();
    activationRequest.current = controller;
    const { signal } = controller;
    setActivating(true);
    setActivationError(null);
    const name = `${selectedStockLabel || stockName(rules.symbol, locale)} · ${messages.autopilot.policies[executionPolicy]}`;
    const prefix = rules.symbol.ticker === "005930"
      ? "samsung"
      : rules.symbol.ticker.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "") || "stock";
    let saved = false;
    try {
      if (attempt.current?.key !== graphKey) {
        attempt.current = { key: graphKey, id: `${prefix}-${crypto.randomUUID().slice(0, 12)}` };
      }
      const { id } = attempt.current;
      const stored = await client.saveWorkflow({ ...graph, id, name, description: rules.summary }, signal);
      if (signal.aborted) return;
      if (stored.id !== id || stored.execution_policy !== executionPolicy) throw new Error(s.saveFailed);
      saved = true;
      if (!(await safety.verifyPaper())) throw new Error(messages.autopilot.paperOnly);
      if (signal.aborted) return;
      const schedule = await client.saveSchedule({ schedule_id: `watch-${id}`, workflow_id: id, name, enabled: true,
        interval_seconds: 300, market_hours_only: true, execution_policy: executionPolicy }, signal);
      if (signal.aborted) return;
      if (!schedule.enabled || !schedule.market_hours_only || schedule.workflow_id !== id || schedule.schedule_id !== `watch-${id}`
        || schedule.execution_policy !== executionPolicy || schedule.interval_seconds !== 300) throw new Error(copy.unavailable);
      setActivation({ key: graphKey, schedule });
      file.markClean();
      await refreshCatalogAndSaved();
    } catch {
      if (signal.aborted) return;
      setActivationError({ key: graphKey, saved });
    } finally {
      activationRequest.current = null;
      setActivating(false);
    }
  }

  function handleUpdateNodeConfig(nodeId: string, nextConfig: Record<string, unknown>) {
    const previous = nodes.find(({ id }) => id === nodeId)?.data.config ?? {};
    const keys = [...new Set([...Object.keys(previous), ...Object.keys(nextConfig)])]
      .filter((key) => previous[key] !== nextConfig[key]);
    const changes = Object.fromEntries(keys.map((key) => [key, nextConfig[key]]));
    edit((current) => updateConfig(current, nodeId, changes), { tag: `${nodeId}:${keys.join()}` });
  }

  function handleSetSources(nodeId: string, port: string, sources: string[], settings: Record<string, unknown> = {}) {
    edit((current) => updateConfig(setSources(current, catalog, nodeId, port, sources), nodeId, settings));
  }

  function changeMeta(changes: Partial<EditorDoc["meta"]>) {
    edit((current) => ({ ...current, meta: { ...current.meta, ...changes } }), { tag: Object.keys(changes).join() });
  }

  async function handleSaveWorkflow(): Promise<boolean> {
    setErrorMessage(null);
    if (errors.length) {
      setSaveBlocked(true);
      if (errors[0]?.nodeId) selectNode(errors[0].nodeId);
      return false;
    }
    setSaveBlocked(false);
    return file.save();
  }

  async function openSaved(id: string) {
    setErrorMessage(null);
    const opened = await file.openSaved(id);
    if (opened) matchPriceSource(opened);
  }

  async function handleDeleteSaved(id: string) {
    setErrorMessage(null);
    try {
      await client.deleteWorkflow(id);
      forget(id);
      await refreshCatalogAndSaved();
    } catch (err) {
      setErrorMessage(
        err instanceof Error ? err.message : messages.errors.apiReachFailed,
      );
    }
  }

  async function handleRunBacktest() {
    if (!canBacktest || runningBacktest) return;
    if (errors[0]) {
      setBacktestError(localized(errors[0].text, ko));
      if (errors[0].nodeId) selectNode(errors[0].nodeId);
      return;
    }
    setRunningBacktest(true);
    setBacktestError(null);
    try {
      const workflow = flowToWorkflowGraph(meta, nodes, doc.edges);
      let barsToRun: OHLCVBar[];
      let resolvedSource: "sample" | "broker" | "cache" = "sample";

      if (barSource === "kis") {
        if (!graphSymbols) return;
        const responses = await Promise.all(
          graphSymbols.symbols.map((sym) =>
            client.getMarketBars(sym.exchange, sym.ticker, kisDays),
          ),
        );
        barsToRun = responses.flatMap((res) => res.bars);
        if (!barsToRun.length) {
          throw new Error(
            ko
              ? "KIS에서 과거 일봉 데이터를 불러오지 못했어요."
              : "No historical daily bars returned from KIS.",
          );
        }
        resolvedSource = responses.some((res) => res.source === "broker") ? "broker" : "cache";
      } else {
        if (!samples) return;
        barsToRun = samples.bars;
      }

      const response = await client.runBacktest({ workflow, bars: barsToRun, config });
      setRun({ key: runKey, result: response, bars: barsToRun, source: resolvedSource });
    } catch (err) {
      if (err instanceof ApiRequestError) {
        const detail = Array.isArray(err.detail)
          ? err.detail.join("; ")
          : err.detail;
        setBacktestError(
          detail ? `${err.code}: ${detail}` : `${err.code}: ${err.message}`,
        );
      } else {
        setBacktestError(
          err instanceof Error ? err.message : messages.errors.apiReachFailed,
        );
      }
    } finally {
      setRunningBacktest(false);
    }
  }

  async function handleCreateSchedule(req: ScheduleCreateRequest) {
    if (req.enabled && req.execution_policy === "AUTO") {
      if (!safety.paperReady || !(await safety.verifyPaper())) {
        throw new Error(messages.autopilot.paperOnly);
      }
    }
    await client.saveSchedule(req);
    await refreshCatalogAndSaved();
  }

  async function handleToggleSchedule(scheduleId: string, enabled: boolean) {
    if (enabled) {
      if (!safety.paperReady || !(await safety.verifyPaper())) {
        throw new Error(messages.autopilot.paperOnly);
      }
    }
    await client.toggleSchedule(scheduleId, enabled);
    await refreshCatalogAndSaved();
  }

  async function handleRunScheduleNow(
    scheduleId: string,
  ): Promise<StrategyRunSummary> {
    if (!safety.paperReady || !(await safety.verifyPaper())) {
      throw new Error(messages.autopilot.paperOnly);
    }
    // Enforce regular market hours guard by default (no silent force_market_hours bypass, P1-19)
    const summary = await client.runScheduleNow(scheduleId, false);
    await refreshCatalogAndSaved();
    return summary;
  }

  async function handleDeleteSchedule(scheduleId: string) {
    await client.deleteSchedule(scheduleId);
    setActivation((previous) => previous?.schedule.schedule_id === scheduleId ? null : previous);
    await refreshCatalogAndSaved();
  }

  const selectedNode = useMemo(
    () => nodes.find((n) => n.id === selectedNodeId) ?? null,
    [nodes, selectedNodeId],
  );

  const shipped = !rules.supported && graph ? matchingPreset(graph) : undefined;
  const expertSummary = shipped ? (ko ? shipped.summaryKo : shipped.summaryEn) : rules.summary;

  const steps = useMemo(() => flowOrder(doc), [doc]);
  const next = steps[steps.findIndex(({ id }) => id === selectedNodeId) + 1];
  const inspector = (
    <NodeInspector key={`${view}:${selectedNodeId}`} client={client} node={selectedNode} catalog={catalog}
      ports={selectedNodeId ? portStates(doc, catalog, selectedNodeId) : []}
      issues={issues.filter(({ nodeId }) => nodeId !== null && nodeId === selectedNodeId)}
      llmModels={llmModels}
      onRefreshModels={() => void refreshLlmModels(true)}
      onUpdateConfig={handleUpdateNodeConfig} onSetSources={handleSetSources} onDuplicateNode={duplicate}
      onDeleteNode={deleteNode} />
  );
  const issueList = <IssueList issues={issues} onSelect={(id) => { selectNode(id); setInspect(true); }} />;
  const selectedSaved = savedWorkflows.find(({ id }) => id === meta.id);
  const tabs = { results: copy.results, fills: copy.fills, schedules: copy.schedules };

  if (easy) {
    const principal = cash ? formatMoney(cash, currency) : "—";
    const example = ko ? principal.replace("10,000,000 KRW", "1,000만원").replace(" KRW", "원") : principal;
    return (
      <Workspace page="/studio" safety={safety}>
        <HStack wrap="wrap" justify="between" align="center" gap={3}>
          <VStack gap={2}>
            <HStack align="center" gap={2} wrap="wrap">
              <Heading level={1}>{messages.header.studioLink}</Heading>
              <Badge label={ko ? "주린이 모드" : "Easy mode"} />
            </HStack>
            <Text color="secondary">{ko ? "세 가지만 골라보세요. 규칙을 바꾸는 동안에는 주문하지 않아요." : "Make three choices. Editing rules never places an order."}</Text>
          </VStack>
          <HStack gap={2} wrap="wrap">
            <Button
              variant="ghost"
              data-testid="reset-easy-rules"
              icon={<RotateCcw size={15} />}
              isDisabled={activating}
              label={ko ? "규칙 초기화" : "Reset rules"}
              onClick={resetEasyRules}
            />
            <Button data-testid="expert-mode" icon={<Workflow size={16} />} isDisabled={activating}
              label={ko ? "전문가 모드" : "Expert mode"} onClick={() => setEasy(false)} />
          </HStack>
        </HStack>
        {queryRejected && view === 0 && (
          <Alert role="status" tone="warning" data-testid="studio-link-rejected">
            {ko
              ? "링크의 종목이나 투자 기법을 알 수 없어 기본 규칙을 열었어요. 종목과 기법을 확인해 주세요."
              : "This link has an unknown stock or technique, so default rules are shown. Check both before you continue."}
          </Alert>
        )}
        <StrategyDnaBar
          activeSpec={dnaSpec}
          latestDiff={dnaDiff}
          compileSource={dnaSource}
          summaryKo={dnaSummaryKo}
          warnings={dnaWarnings}
          onCompiled={handleDnaCompiled}
        />
        {robustnessReport && (
          <RobustnessCard
            report={robustnessReport}
            busy={verifyingDna}
            onApplyRefinement={(instruction) => void handleQuickRefine(instruction)}
          />
        )}
        <Grid columns={{ minWidth: 475, max: 2 }} gap={5}>
          <fieldset disabled={activating} className="min-w-0">
            <RecipeQuestions client={client} rules={rules} policy={executionPolicy} llmModels={llmModels}
              selectedStockLabel={selectedStockLabel}
              onSymbol={changeSymbol} onTechnique={changeTechnique}
              onPace={changePace} onAllocation={changeAllocation} onPolicy={(policy) => changeMeta({ execution_policy: policy })}
              onAiModel={changeAiModel} />
          </fieldset>
          <VStack gap={4}>
            <RulePreview rules={rules} currency={currency} cash={cash} policy={executionPolicy}
              llmDefaultModel={llmModels?.default_model} />
            <Card padding={5}>
              <VStack gap={3}>
                <Heading level={3}>{ko ? `${example}으로 과거에 돌렸다면?` : `What if I started with ${example}?`}</Heading>
                <div data-testid="backtest-source">
                  <SegmentedControl
                    label={ko ? "백테스트 가격 데이터" : "Backtest price data"}
                    value={barSource}
                    onChange={(nextSource) => {
                      setBacktestError(null);
                      setBarSource(nextSource === "kis" ? "kis" : "sample");
                    }}
                  >
                    <SegmentedControlItem value="sample" label={ko ? "샘플 시세" : "Sample prices"} />
                    <SegmentedControlItem value="kis" label={ko ? `실제 KIS 일봉 (${kisDays}일)` : `Real KIS daily (${kisDays}d)`} />
                  </SegmentedControl>
                </div>
                <Text color="secondary" size="sm">
                  {barSource === "kis"
                    ? (ko
                        ? `한국투자증권 실제 최근 ${kisDays}거래일 일봉(수정주가)으로 계산해요. 과거 결과가 미래 수익을 보장하지는 않아요.`
                        : `Runs on real KIS adjusted daily bars (last ${kisDays} trading days). Past results do not guarantee future returns.`)
                    : (!samples
                        ? copy.noSample
                        : ko
                          ? "연습용 가격으로 계산해요. 실제 시세나 미래 수익이 아니에요."
                          : "Uses sample prices, not actual quotes or a forecast.")}
                </Text>
                {killSwitchSim && <Text>{ko ? "주문 차단을 가정한 연습이에요." : "The simulation blocks orders."}</Text>}
                <fieldset disabled={!graph || !canBacktest || !cash || runningBacktest}>
                  <Button width="100%" variant="primary" size="lg" icon={<History size={18} />} data-testid="run-backtest-btn"
                    label={runningBacktest
                      ? (ko ? "계산 중…" : "Calculating…")
                      : barSource === "kis"
                        ? (ko ? "실제 KIS 차트로 결과 보기" : "Run on real KIS bars")
                        : (ko ? "과거 결과 보기" : "Try on sample prices")}
                    isDisabled={!graph || !canBacktest || !cash || runningBacktest} onClick={() => void handleRunBacktest()} />
                </fieldset>
                {backtestError && <Alert tone="error" role="alert">{ko ? `계산하지 못했어요 (${backtestError})` : `Test failed (${backtestError})`}</Alert>}
                {stale && <Text color="secondary">{ko ? "규칙이나 데이터 기준이 바뀌었어요. 다시 계산해 주세요." : "Rules or data source changed. Please rerun the test."}</Text>}
              </VStack>
            </Card>
          </VStack>
        </Grid>
        {result && cash && resultBars && (
          <VStack gap={2}>
            {resultSource && resultSource !== "sample" && resultBars.length > 0 && (
              <HStack gap={2} align="center" wrap="wrap" data-testid="backtest-real-badge">
                <Badge
                  variant="info"
                  label={ko
                    ? `실제 KIS 일봉 · ${result.bar_count}거래일 (${resultBars[0]!.timestamp_utc.slice(0, 10)} ~ ${resultBars.at(-1)!.timestamp_utc.slice(0, 10)})`
                    : `Real KIS daily · ${result.bar_count} bars (${resultBars[0]!.timestamp_utc.slice(0, 10)} ~ ${resultBars.at(-1)!.timestamp_utc.slice(0, 10)})`}
                />
              </HStack>
            )}
            <BacktestStory
              result={result}
              cash={cash}
              currency={currency}
              rules={rules}
              timing={fillTiming}
              bars={resultBars}
              isRealData={resultSource !== null && resultSource !== "sample"}
            />
          </VStack>
        )}
        <Card padding={5}>
          <VStack gap={3}>
            <Heading level={3}>{confirmed ? (ko ? "모의투자 일정을 등록했어요" : "Paper schedule registered") : (ko ? "이 규칙으로 연습할까요?" : "Practice with these rules?")}</Heading>
            <Text color="secondary">{ko ? "정규장에 5분마다 확인해요." : "Checks every five minutes during regular market hours."} · {messages.autopilot.policies[executionPolicy]}</Text>
            {confirmed ? (
              <AutopilotActions
                schedule={confirmed}
                client={client}
                safety={safety}
                refresh={refreshCatalogAndSaved}
                onDeleted={() => setActivation(null)}
              />
            ) : <>
              {activation && <Text>{ko ? "이전 일정은 계속 실행돼요. 새 일정은 별도로 추가돼요." : "The previous schedule stays active. This adds a separate schedule."}</Text>}
              {!safety.paperReady && <Text>{messages.autopilot.paperOnly}</Text>}
              {!supported && <Text>{ko ? "간편 시작은 단일 종목 규칙만 지원해요. 미국 주식은 지정가가 필요해요." : "Quick start requires one stock and a limit order for US shares."}</Text>}
              <fieldset disabled={!supported || !safety.paperReady || activating}>
                <Button data-testid="start-autopilot" size="lg" isDisabled={!supported || !safety.paperReady || activating}
                  label={activating ? (ko ? "등록 중…" : "Registering…") : (ko ? "모의투자로 자동매매 시작하기" : "Start paper autopilot")}
                  onClick={() => void activate()} />
              </fieldset>
              {activationError?.key === graphKey && <Alert role="alert" tone="error">{activationError.saved
                ? (ko ? "규칙은 저장했지만 자동매매 시작을 확인하지 못했어요. 홈에서 상태를 확인해 주세요."
                  : "Rules saved, but activation is unconfirmed. Check Home before retrying.")
                : (ko ? "규칙을 저장하지 못했어요." : "Could not save the rules.")}</Alert>}
            </>}
          </VStack>
        </Card>
      </Workspace>
    );
  }

  return (
    <Workspace page="/studio" safety={safety}>
      <header className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-2xl font-bold tracking-tight">{s.title}</h1>
          <p className="mt-1 text-sm text-muted-foreground">{s.subtitle}</p>
        </div>
        <HStack wrap="wrap" gap={2}>
          <Button
            variant={splitCopilot ? "primary" : "secondary"}
            icon={<Sparkles size={15} />}
            label={ko ? "AI 분할 편집" : "Split AI Copilot"}
            data-testid="toggle-split-copilot"
            onClick={() => setSplitCopilot((prev) => !prev)}
          />
          <Button isIconOnly variant="ghost" icon={<Undo2 size={16} />} label={s.blocks.undo} tooltip={`${s.blocks.undo} (Ctrl/⌘ Z)`}
            data-testid="studio-undo-btn" isDisabled={!editor.canUndo} onClick={undo} />
          <Button isIconOnly variant="ghost" icon={<Redo2 size={16} />} label={s.blocks.redo} tooltip={`${s.blocks.redo} (Ctrl/⌘ Shift Z)`}
            data-testid="studio-redo-btn" isDisabled={!editor.canRedo} onClick={redo} />
          {file.dirty && <Badge variant="warning" data-testid="unsaved-badge" label={ko ? "저장 안 됨" : "Unsaved"} />}
          <Button label={ko ? "주린이 모드" : "Easy mode"} data-testid="easy-mode" onClick={() => setEasy(true)} />
          <Button variant="primary" icon={<Save size={16} />} label={file.saving ? s.savingWorkflow : s.saveWorkflow}
            isDisabled={file.saving} data-testid="save-workflow-btn" onClick={() => void handleSaveWorkflow()} />
        </HStack>
      </header>
      <Text data-testid="expert-summary" aria-live="polite" color="secondary">{expertSummary}</Text>
      {errorMessage && <Alert role="alert" tone="error">{errorMessage}</Alert>}
      {removalRefusal?.key === graphKey && removalRefusal.nodeId === selectedNodeId && (
        <Alert role="alert" tone="warning" data-testid="removal-refused">{localized(removalRefusal.text, ko)}</Alert>
      )}
      {file.problem && <SaveProblemAlert problem={file.problem} busy={file.saving} onSelect={selectNode}
        onOpenTheirs={() => void openSaved(meta.id.trim())}
        onSaveCopy={() => void file.saveCopy(savedWorkflows.map(({ id }) => id), ko ? "(사본)" : "(copy)")}
        onOverwrite={() => void file.overwrite()} />}
      {saveBlocked && errors.length > 0 && <Alert role="alert" tone="error">
        {ko ? `고칠 점이 ${errors.length}개 있어 저장하지 않았어요. 아래 목록을 확인하세요.`
          : `Not saved: ${errors.length} thing${errors.length > 1 ? "s" : ""} to fix. See the list below.`}
      </Alert>}
      {file.saved && <Alert role="status" aria-label={s.saveWorkflow} tone="success">
        {s.savedSuccess} ({file.saved})
      </Alert>}
      <div className="grid gap-4 sm:grid-cols-2">
        <div className="space-y-1.5">
          <p className="text-xs font-medium text-muted-foreground">{s.presetsTitle}</p>
          <Button id="preset" className="w-full" icon={<Library size={16} />} label={s.presetsBrowse} onClick={() => setBrowsing(true)} />
          {browsing && <PresetPicker onClose={() => setBrowsing(false)} onPick={(preset) => {
            setBrowsing(false);
            file.guard(() => file.openGraph(preset.graph));
          }} />}
        </div>
        <div className="space-y-1.5">
          <Label htmlFor="saved">{s.savedTitle}</Label>
          <div className="flex gap-2">
            <Select id="saved" disabled={!savedWorkflows.length} value="" onChange={({ target }) => {
              const id = target.value;
              file.guard(() => void openSaved(id));
            }}>
              <option value="" disabled>{savedWorkflows.length ? s.loadSaved : s.savedEmpty}</option>
              {savedWorkflows.map(({ id, name }) => <option key={id} value={id}>{name} · {id}</option>)}
            </Select>
            {selectedSaved && <Button isIconOnly variant="ghost" icon={<Trash2 size={16} />}
              label={`${s.deleteSaved} ${selectedSaved.id}`} onClick={() => {
                if (window.confirm(`${s.deleteSaved}: ${selectedSaved.name} (${selectedSaved.id})?`)) {
                  void handleDeleteSaved(selectedSaved.id);
                }
              }} />}
          </div>
        </div>
      </div>
      <div className={splitCopilot ? "grid grid-cols-1 gap-4 xl:grid-cols-[minmax(0,1fr)_390px]" : ""}>
      <Card padding={5}>
        <div className="space-y-5">
          <div className="grid gap-3 md:grid-cols-[2fr_1fr_1fr]">
            <TextInput id="wf-name" label={s.workflowNameLabel} value={meta.name} onChange={(name) => changeMeta({ name })} />
            <TextInput id="wf-id" label={s.workflowIdLabel} value={meta.id} onChange={(id) => changeMeta({ id })} />
            <label className="grid gap-1.5 text-xs">{s.executionPolicyLabel}
              <Select id="wf-policy" value={executionPolicy} onChange={({ target }) => changeMeta({ execution_policy: ExecutionPolicySchema.parse(target.value) })}>
                <option value="DRY_RUN">{copy.policyDry}</option>
                <option value="APPROVAL_REQUIRED">{copy.policyApproval}</option>
                <option value="AUTO">{copy.policyAuto}</option>
              </Select>
            </label>
          </div>
          <div className="flex flex-wrap items-start justify-between gap-3">
            <SegmentedControl value={mode} onChange={setMode} label={copy.view}>
              <SegmentedControlItem icon={<ListOrdered size={16} />} value="guided" label={copy.builder} />
              <SegmentedControlItem icon={<Workflow size={16} />} value="canvas" label={copy.canvas} />
            </SegmentedControl>
            <HStack wrap="wrap" gap={2} align="center">
              <div data-testid="backtest-source">
                <SegmentedControl
                  label={ko ? "백테스트 가격 데이터" : "Backtest price data"}
                  value={barSource}
                  onChange={(nextSource) => {
                    setBacktestError(null);
                    setBarSource(nextSource === "kis" ? "kis" : "sample");
                  }}
                >
                  <SegmentedControlItem value="sample" label={ko ? "샘플 시세" : "Sample"} />
                  <SegmentedControlItem value="kis" label={ko ? `실제 KIS 일봉 (${kisDays}일)` : `Real KIS (${kisDays}d)`} />
                </SegmentedControl>
              </div>
              <div data-testid="sample-source" className="max-w-full">
                {barSource === "kis" ? (
                  <Badge variant={graphSymbols ? "info" : "warning"} label={graphSymbols
                    ? `${ko ? "실제 KIS 일봉" : "Real KIS daily"} · ${graphSymbols.keys.join(" + ")} · ${graphSymbols.currency}`
                    : copy.noSample} />
                ) : (
                  <Badge variant={samples ? "info" : "warning"} label={samples
                    ? `${copy.sample} · ${samples.symbols.join(" + ")} · ${samples.currency}` : copy.noSample} />
                )}
              </div>
            </HStack>
            <HStack wrap="wrap" gap={2}>
              <Button size="sm" variant="primary" icon={<Plus size={15} />} label={s.blocks.add} data-testid="open-palette"
                isDisabled={nodes.length >= MAX_NODES} onClick={() => setPalette({ after: null })} />
              <Button size="sm" icon={<LayoutGrid size={15} />} label={s.blocks.layout} data-testid="auto-layout"
                onClick={() => edit(autoLayout, { refit: true })} />
            </HStack>
          </div>
          {mode === "guided" ? (
            <div className="sl-editor">
              <ol className="sl-builder-steps space-y-1">
                {steps.map(({ id, data }, index) => (
                  <li key={id}>
                    <button type="button" aria-pressed={id === selectedNodeId} onClick={() => selectNode(id)}
                      className="flex w-full items-center gap-3 rounded-lg px-3 py-2 text-left text-sm hover:bg-surface-elevated aria-pressed:bg-surface-muted">
                      <span className="sl-tabular text-xs text-muted-foreground">{String(index + 1).padStart(2, "0")}</span>
                      <span className="min-w-0 flex-1">
                        <span className="block truncate font-medium">{s.categories[data.category]} · {id}</span>
                        <span className="block truncate text-xs text-muted-foreground">{summarizeConfig(data.config, messages)}</span>
                      </span>
                      {issues.some((issue) => issue.nodeId === id) && <CircleAlert size={15} aria-label={ko ? "확인 필요" : "Needs attention"}
                        className={errors.some((issue) => issue.nodeId === id) ? "text-danger-text" : "text-warning-text"} />}
                      {id === selectedNodeId && <ArrowRight size={16} />}
                    </button>
                  </li>
                ))}
              </ol>
              <div className="min-w-0 space-y-5">
                {inspector}
                <HStack wrap="wrap" gap={2}>
                  {selectedNode && canAddAfter(selectedNode.data.nodeType) && <Button size="sm" icon={<Plus size={15} />}
                    label={s.blocks.addAfter} data-testid="add-after-selected" onClick={() => addAfter(selectedNode.id)} />}
                  {next && <Button size="sm" label={copy.next} endContent={<ArrowRight size={15} />} onClick={() => selectNode(next.id)} />}
                </HStack>
                {issueList}
              </div>
            </div>
          ) : (
            <>
              <WorkflowCanvas editor={editor} catalog={catalog} issues={issues} onNodeOpen={() => setInspect(true)}
                onAddAfter={addAfter} canAddAfter={canAddAfter} />
              {issueList}
              <details open={inspect} onToggle={(event) => setInspect(event.currentTarget.open)}>
                <summary className="mb-3 text-sm font-semibold">{copy.edit} · {selectedNodeId}</summary>
                {inspector}
              </details>
            </>
          )}
        </div>
      </Card>
      {splitCopilot && (
        <div className="h-[720px] max-sm:order-first max-sm:h-[80dvh] xl:sticky xl:top-20" data-testid="studio-split-copilot">
          <CopilotPanel
            client={client}
            title={ko ? "전략 함께 만들기 (전문가 A2UI)" : "Co-create Workflow (A2UI)"}
            context={{
              page: "/studio",
              activeWorkflow: graph,
              activeWorkflowKey: graphKey,
              selectedNodeId,
            }}
            onClose={() => setSplitCopilot(false)}
            onApplyGraphDirect={applyCopilotGraph}
            onWorkflowDeletedDirect={handleWorkflowDeleted}
          />
        </div>
      )}
      </div>
      <div className="flex flex-wrap items-center justify-between gap-3">
        <TabList role="tablist" value={panel} onChange={setPanel} hasDivider>
          {Object.entries(tabs).map(([key, label]) => (
            <Tab key={key} id={`tab-${key}`} value={key} label={label} panelId={`panel-${key}`} />
          ))}
        </TabList>
      </div>
      {stale && panel !== "schedules" && <Alert data-testid="stale-result" tone="warning">{copy.stale}</Alert>}
      <div role="tabpanel" id="panel-results" aria-labelledby="tab-results" hidden={panel !== "results"}>
        <BacktestPanel currency={currency} available={canBacktest}
          initialCashKrw={initialCashKrw} initialCashUsd={initialCashUsd} fillTiming={fillTiming}
          killSwitchSim={killSwitchSim} running={runningBacktest} error={backtestError} result={result}
          onChangeInitialCashKrw={setInitialCashKrw} onChangeInitialCashUsd={setInitialCashUsd}
          onChangeFillTiming={setFillTiming} onChangeKillSwitchSim={setKillSwitchSim}
          onRunBacktest={() => void handleRunBacktest()} />
      </div>
      <div role="tabpanel" id="panel-fills" aria-labelledby="tab-fills" hidden={panel !== "fills"}>
        {result ? <FillsPanel result={result} /> : <p className="text-sm text-muted-foreground">{s.backtestEmpty}</p>}
      </div>
      <div role="tabpanel" id="panel-schedules" aria-labelledby="tab-schedules" hidden={panel !== "schedules"}>
        <SchedulerPanel blocked={safety.blocked} savedWorkflows={savedWorkflows} schedules={schedules}
          onCreateSchedule={handleCreateSchedule} onToggleSchedule={handleToggleSchedule}
          onRunNow={handleRunScheduleNow} onDeleteSchedule={handleDeleteSchedule} />
      </div>
      {palette && <BlockPalette after={palette.after}
        blocks={palette.after ? blocksAfter(offered, nodes.find(({ id }) => id === palette.after)?.data.nodeType ?? "") : offered}
        onPick={(type) => addBlock(type, palette.after)} onClose={() => setPalette(null)} />}
      <UnsavedChangesDialog open={file.waiting} saving={file.saving} onSettle={file.settle}
        onSave={() => void handleSaveWorkflow().then((stored) => file.settle(stored))} />
    </Workspace>
  );
}
