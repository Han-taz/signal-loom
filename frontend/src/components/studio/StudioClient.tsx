"use client";

import { Badge } from "@astryxdesign/core/Badge";
import { Button } from "@astryxdesign/core/Button";
import { Card } from "@astryxdesign/core/Card";
import { SegmentedControl, SegmentedControlItem } from "@astryxdesign/core/SegmentedControl";
import { TextInput } from "@astryxdesign/core/TextInput";
import { Tab, TabList } from "@astryxdesign/core/TabList";
import {
  addEdge,
  Background,
  Controls,
  MiniMap,
  ReactFlow,
  useEdgesState,
  useNodesState,
  type Connection,
  type NodeTypes,
} from "@xyflow/react";
import { ArrowRight, ListOrdered, Plus, Save, Trash2, Workflow } from "lucide-react";
import { useCallback, useEffect, useMemo, useState } from "react";

import { useTradingStatus, Workspace } from "@/components/Workspace";
import { BacktestPanel, FillsPanel } from "@/components/studio/BacktestPanel";
import { NodeInspector } from "@/components/studio/NodeInspector";
import { SchedulerPanel } from "@/components/studio/SchedulerPanel";
import { StrategyNodeCard, summarizeConfig } from "@/components/studio/StrategyNodeCard";
import { Alert, Label, Select } from "@/components/ui";
import { useI18n } from "@/design-system/i18n";
import { ApiRequestError, SignalLoomApiClient } from "@/lib/api";
import {
  createDefaultConfigForNodeType,
  flowToWorkflowGraph,
  NODE_CATEGORY_BY_TYPE,
  STRATEGY_PRESETS,
  workflowGraphToFlow,
  type StrategyFlowEdge,
  type StrategyFlowNode,
  resolveSamples,
} from "@/lib/workflow-graph";
import type {
  BacktestFillTiming,
  BacktestResult,
  ExecutionPolicy,
  NodeTypeDescriptor,
  ScheduleCreateRequest,
  StrategyRunSummary,
  StrategySchedule,
  WorkflowGraph,
} from "@/lib/workflow-schemas";

const NODE_TYPES: NodeTypes = {
  strategyNode: StrategyNodeCard,
};

interface StudioClientProps {
  apiClient?: SignalLoomApiClient;
}

export function StudioClient({ apiClient }: StudioClientProps) {
  const { locale, messages } = useI18n();
  const s = messages.studio;
  const copy = messages.workspace;

  const client = useMemo(
    () => apiClient ?? new SignalLoomApiClient(),
    [apiClient],
  );

  const initialPreset = STRATEGY_PRESETS[0]!;
  const initialFlow = useMemo(
    () => workflowGraphToFlow(initialPreset.graph),
    [initialPreset],
  );

  const [workflowId, setWorkflowId] = useState(initialPreset.graph.id);
  const [workflowName, setWorkflowName] = useState(initialPreset.graph.name);
  const [workflowDesc, setWorkflowDesc] = useState(
    initialPreset.graph.description,
  );
  const [executionPolicy, setExecutionPolicy] = useState<ExecutionPolicy>(
    initialPreset.graph.execution_policy,
  );
  const safety = useTradingStatus(client);
  const [mode, setMode] = useState("guided");
  const [panel, setPanel] = useState("results");
  const [inspect, setInspect] = useState(false);
  const [revision, setRevision] = useState(0);

  const [nodes, setNodes, onNodesChange] =
    useNodesState<StrategyFlowNode>(initialFlow.nodes);
  const [edges, setEdges, onEdgesChange] =
    useEdgesState<StrategyFlowEdge>(initialFlow.edges);
  const [selectedNodeId, setSelectedNodeId] = useState<string | null>(
    initialFlow.nodes[0]?.id ?? null,
  );

  const [nodeCatalog, setNodeCatalog] = useState<NodeTypeDescriptor[]>([]);
  const [savedWorkflows, setSavedWorkflows] = useState<WorkflowGraph[]>([]);
  const [schedules, setSchedules] = useState<StrategySchedule[]>([]);
  const [saving, setSaving] = useState(false);
  const [lastSave, setLastSave] = useState<{ key: string; id: string } | null>(null);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);

  // Backtest state
  const [initialCashKrw, setInitialCashKrw] = useState("10000000");
  const [initialCashUsd, setInitialCashUsd] = useState("10000");
  const [fillTiming, setFillTiming] = useState<BacktestFillTiming>("next_open");
  const [killSwitchSim, setKillSwitchSim] = useState(false);
  const [runningBacktest, setRunningBacktest] = useState(false);
  const [backtestError, setBacktestError] = useState<string | null>(null);
  const [run, setRun] = useState<{ key: string; result: BacktestResult } | null>(null);
  const samples = useMemo(() => resolveSamples(nodes), [nodes]);
  const meta = { id: workflowId, name: workflowName, description: workflowDesc, execution_policy: executionPolicy };
  const config = {
    initial_cash_krw: initialCashKrw.trim(), initial_cash_usd: initialCashUsd.trim(),
    fill_timing: fillTiming, kill_switch_active: killSwitchSim,
  };
  const graphKey = JSON.stringify({
    revision, meta,
    nodes: nodes.map(({ id, data, position }) => ({ id, data, position })),
    edges: edges.map(({ id, source, sourceHandle, target, targetHandle }) =>
      ({ id, source, sourceHandle, target, targetHandle })),
  });
  const runKey = graphKey + JSON.stringify(config);
  const stale = run !== null && run.key !== runKey;
  const result = stale ? null : run?.result ?? null;

  const refreshCatalogAndSaved = useCallback(async () => {
    try {
      const [catalog, saved, schedList] = await Promise.all([
        client.listWorkflowNodeTypes(),
        client.listWorkflows(),
        client.listSchedules(),
      ]);
      setNodeCatalog(catalog);
      setSavedWorkflows(saved);
      setSchedules(schedList);
    } catch (err) {
      setErrorMessage(
        err instanceof Error ? err.message : messages.errors.apiReachFailed,
      );
    }
  }, [client, messages.errors.apiReachFailed]);

  useEffect(() => {
    void refreshCatalogAndSaved();
  }, [refreshCatalogAndSaved]);

  const onConnect = useCallback(
    (connection: Connection) => {
      if (!connection.source || !connection.target) {
        return;
      }
      const edgeId = `e-${connection.source}-${connection.target}-${Date.now()}`;
      setEdges((eds) =>
        addEdge(
          {
            ...connection,
            id: edgeId,
            animated: true,
          },
          eds,
        ),
      );
    },
    [setEdges],
  );

  function applySavedWorkflow(graph: WorkflowGraph) {
    const flow = workflowGraphToFlow(graph);
    setWorkflowId(graph.id);
    setWorkflowName(graph.name);
    setWorkflowDesc(graph.description);
    setExecutionPolicy(graph.execution_policy);
    setNodes(flow.nodes);
    setEdges(flow.edges);
    setSelectedNodeId(flow.nodes[0]?.id ?? null);
    setRevision((previous) => previous + 1);
    setInspect(false);
    setBacktestError(null);
    setLastSave(null);
    setErrorMessage(null);
  }

  function handleAddNode(nodeType: string) {
    const baseName = nodeType.replace(/[^a-z0-9_]/gi, "_");
    let seq = nodes.length + 1;
    let candidateId = `${baseName}_${seq}`;
    const existingIds = new Set(nodes.map((n) => n.id));
    while (existingIds.has(candidateId)) {
      seq += 1;
      candidateId = `${baseName}_${seq}`;
    }

    const newNode: StrategyFlowNode = {
      id: candidateId,
      type: "strategyNode",
      position: {
        x: 120 + (nodes.length % 4) * 230,
        y: 80 + Math.floor(nodes.length / 4) * 140,
      },
      data: {
        nodeType,
        label: candidateId,
        category: NODE_CATEGORY_BY_TYPE[nodeType] ?? "data",
        config: createDefaultConfigForNodeType(nodeType),
      },
    };
    setNodes((prev) => [...prev, newNode]);
    setMode("canvas");
    setSelectedNodeId(candidateId);
    setInspect(true);
  }

  function handleUpdateNodeConfig(
    nodeId: string,
    nextConfig: Record<string, unknown>,
  ) {
    setNodes((prev) =>
      prev.map((n) =>
        n.id === nodeId
          ? {
              ...n,
              data: {
                ...n.data,
                config: nextConfig,
              },
            }
          : n,
      ),
    );
  }

  function handleDeleteNode(nodeId: string) {
    setNodes((prev) => prev.filter((n) => n.id !== nodeId));
    setEdges((prev) =>
      prev.filter((e) => e.source !== nodeId && e.target !== nodeId),
    );
    if (selectedNodeId === nodeId) {
      setSelectedNodeId(null);
    }
  }

  async function handleSaveWorkflow() {
    setSaving(true);
    setErrorMessage(null);
    setLastSave(null);
    try {
      const graph = flowToWorkflowGraph(meta, nodes, edges);
      const saved = await client.saveWorkflow(graph);
      setLastSave({ key: graphKey, id: saved.id });
      await refreshCatalogAndSaved();
    } catch (err) {
      if (err instanceof ApiRequestError) {
        const detail = Array.isArray(err.detail)
          ? err.detail.join("; ")
          : err.detail;
        setErrorMessage(
          detail ? `${err.code}: ${detail}` : `${err.code}: ${err.message}`,
        );
      } else {
        setErrorMessage(err instanceof Error ? err.message : s.saveFailed);
      }
    } finally {
      setSaving(false);
    }
  }

  async function handleDeleteSaved(id: string) {
    setErrorMessage(null);
    try {
      await client.deleteWorkflow(id);
      setLastSave(null);
      await refreshCatalogAndSaved();
    } catch (err) {
      setErrorMessage(
        err instanceof Error ? err.message : messages.errors.apiReachFailed,
      );
    }
  }

  async function handleRunBacktest() {
    if (!samples || runningBacktest) return;
    setRunningBacktest(true);
    setBacktestError(null);
    try {
      const workflow = flowToWorkflowGraph(meta, nodes, edges);
      const response = await client.runBacktest({ workflow, bars: samples.bars, config });
      setRun({ key: runKey, result: response });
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
    await client.saveSchedule(req);
    await refreshCatalogAndSaved();
  }

  async function handleToggleSchedule(scheduleId: string, enabled: boolean) {
    await client.toggleSchedule(scheduleId, enabled);
    await refreshCatalogAndSaved();
  }

  async function handleRunScheduleNow(
    scheduleId: string,
  ): Promise<StrategyRunSummary> {
    const summary = await client.runScheduleNow(scheduleId, true);
    await refreshCatalogAndSaved();
    return summary;
  }

  async function handleDeleteSchedule(scheduleId: string) {
    await client.deleteSchedule(scheduleId);
    await refreshCatalogAndSaved();
  }

  const selectedNode = useMemo(
    () => nodes.find((n) => n.id === selectedNodeId) ?? null,
    [nodes, selectedNodeId],
  );

  const selectedIndex = nodes.findIndex(({ id }) => id === selectedNodeId);
  const next = nodes[selectedIndex + 1];
  const inspector = (
    <NodeInspector key={`${revision}:${selectedNodeId}`} node={selectedNode}
      inputs={edges.filter((edge) => edge.target === selectedNodeId).map((edge) => edge.source)}
      onUpdateConfig={handleUpdateNodeConfig} onDeleteNode={handleDeleteNode} />
  );
  const selectedSaved = savedWorkflows.find(({ id }) => id === workflowId);
  const tabs = { results: copy.results, fills: copy.fills, schedules: copy.schedules };

  return (
    <Workspace page="/studio" safety={safety}>
      <header className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-2xl font-bold tracking-tight">{s.title}</h1>
          <p className="mt-1 text-sm text-muted-foreground">{s.subtitle}</p>
        </div>
        <Button variant="primary" icon={<Save size={16} />} label={saving ? s.savingWorkflow : s.saveWorkflow}
          isDisabled={saving} data-testid="save-workflow-btn" onClick={() => void handleSaveWorkflow()} />
      </header>
      {errorMessage && <Alert role="alert" tone="error">{errorMessage}</Alert>}
      {lastSave?.key === graphKey && <Alert role="status" aria-label={s.saveWorkflow} tone="success">
        {s.savedSuccess} ({lastSave.id})
      </Alert>}
      <div className="grid gap-4 sm:grid-cols-2">
        <div className="space-y-1.5">
          <Label htmlFor="preset">{s.presetsTitle}</Label>
          <Select id="preset" value="" onChange={({ target }) => {
            const preset = STRATEGY_PRESETS.find(({ key }) => key === target.value);
            if (preset) applySavedWorkflow(preset.graph);
          }}>
            <option value="" disabled>{s.loadSaved}</option>
            {STRATEGY_PRESETS.map((preset) => <option key={preset.key} value={preset.key}>
              {locale === "ko" ? preset.labelKo : preset.labelEn}
            </option>)}
          </Select>
        </div>
        <div className="space-y-1.5">
          <Label htmlFor="saved">{s.savedTitle}</Label>
          <div className="flex gap-2">
            <Select id="saved" disabled={!savedWorkflows.length} value="" onChange={({ target }) => {
              const saved = savedWorkflows.find(({ id }) => id === target.value);
              if (saved) applySavedWorkflow(saved);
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
      <Card padding={5}>
        <div className="space-y-5">
          <div className="grid gap-3 md:grid-cols-[2fr_1fr_1fr]">
            <TextInput id="wf-name" label={s.workflowNameLabel} value={workflowName} onChange={setWorkflowName} />
            <TextInput id="wf-id" label={s.workflowIdLabel} value={workflowId} onChange={setWorkflowId} />
            <label className="grid gap-1.5 text-xs">{s.executionPolicyLabel}
              <Select id="wf-policy" value={executionPolicy} onChange={({ target }) => setExecutionPolicy(target.value as ExecutionPolicy)}>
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
            <div data-testid="sample-source" className="max-w-full">
              <Badge variant={samples ? "info" : "warning"} label={samples
                ? `${copy.sample} · ${samples.symbols.join(" + ")} · ${samples.currency}` : copy.noSample} />
            </div>
            <details className="max-w-full text-sm">
              <summary className="py-2 font-semibold">{copy.add}</summary>
              <div className="flex max-w-lg flex-wrap gap-1.5 py-2">
                {nodeCatalog.map((item) => <Button key={item.type} size="sm" icon={<Plus size={14} />}
                  label={`${s.categories[item.category]} · ${item.type}`} onClick={() => handleAddNode(item.type)} />)}
                {!nodeCatalog.length && copy.unavailable}
              </div>
            </details>
          </div>
          {mode === "guided" ? (
            <div className="sl-editor">
              <ol className="sl-builder-steps space-y-1">
                {nodes.map(({ id, data }, index) => (
                  <li key={id}>
                    <button type="button" aria-pressed={id === selectedNodeId} onClick={() => setSelectedNodeId(id)}
                      className="flex w-full items-center gap-3 rounded-lg px-3 py-2 text-left text-sm hover:bg-surface-elevated aria-pressed:bg-surface-muted">
                      <span className="sl-tabular text-xs text-muted-foreground">{String(index + 1).padStart(2, "0")}</span>
                      <span className="min-w-0 flex-1">
                        <span className="block truncate font-medium">{s.categories[data.category]} · {id}</span>
                        <span className="block truncate text-xs text-muted-foreground">{summarizeConfig(data.config, messages)}</span>
                      </span>
                      {id === selectedNodeId && <ArrowRight size={16} />}
                    </button>
                  </li>
                ))}
              </ol>
              <div className="min-w-0 space-y-5">
                {inspector}
                {next && <Button size="sm" label={copy.next} endContent={<ArrowRight size={15} />} onClick={() => setSelectedNodeId(next.id)} />}
              </div>
            </div>
          ) : (
            <>
              <div data-testid="strategy-flow-canvas" className="sl-flow-surface w-full overflow-hidden rounded-lg bg-canvas">
                <ReactFlow key={revision} nodes={nodes} edges={edges} nodeTypes={NODE_TYPES}
                  onNodesChange={onNodesChange} onEdgesChange={onEdgesChange} onConnect={onConnect}
                  onNodeClick={(_, node) => { setSelectedNodeId(node.id); setInspect(true); }}
                  fitView fitViewOptions={{ padding: 0.08, maxZoom: 1.15 }}>
                  <Background gap={18} size={1} />
                  <Controls />
                  <MiniMap pannable zoomable />
                </ReactFlow>
              </div>
              <details open={inspect} onToggle={(event) => setInspect(event.currentTarget.open)}>
                <summary className="mb-3 text-sm font-semibold">{copy.edit} · {selectedNodeId}</summary>
                {inspector}
              </details>
            </>
          )}
        </div>
      </Card>
      <div className="flex flex-wrap items-center justify-between gap-3">
        <TabList role="tablist" value={panel} onChange={setPanel} hasDivider>
          {Object.entries(tabs).map(([key, label]) => (
            <Tab key={key} id={`tab-${key}`} value={key} label={label} panelId={`panel-${key}`} />
          ))}
        </TabList>
      </div>
      {stale && panel !== "schedules" && <Alert data-testid="stale-result" tone="warning">{copy.stale}</Alert>}
      <div role="tabpanel" id="panel-results" aria-labelledby="tab-results" hidden={panel !== "results"}>
        <BacktestPanel currency={samples?.currency ?? "KRW"} available={!!samples}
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
    </Workspace>
  );
}
