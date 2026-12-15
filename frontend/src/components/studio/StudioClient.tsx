"use client";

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
import { Plus, Save, Trash2 } from "lucide-react";
import Link from "next/link";
import { useCallback, useEffect, useMemo, useState } from "react";

import { BacktestPanel } from "@/components/studio/BacktestPanel";
import { NodeInspector } from "@/components/studio/NodeInspector";
import { SchedulerPanel } from "@/components/studio/SchedulerPanel";
import { StrategyNodeCard } from "@/components/studio/StrategyNodeCard";
import {
  Alert,
  Badge,
  Button,
  Card,
  CardHeader,
  CardTitle,
  Input,
  Label,
  Select,
  ThemeControls,
} from "@/components/ui";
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
  type StrategyPreset,
} from "@/lib/workflow-graph";
import type {
  BacktestFillTiming,
  BacktestResult,
  ExecutionPolicy,
  NodeTypeDescriptor,
  OHLCVBar,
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
  const [activeCurrency, setActiveCurrency] = useState<"KRW" | "USD">(
    initialPreset.currency,
  );
  const [activeBars, setActiveBars] = useState<OHLCVBar[]>(
    initialPreset.sampleBars,
  );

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
  const [statusMessage, setStatusMessage] = useState<string | null>(null);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);

  // Backtest state
  const [initialCashKrw, setInitialCashKrw] = useState("10000000");
  const [initialCashUsd, setInitialCashUsd] = useState("10000");
  const [fillTiming, setFillTiming] = useState<BacktestFillTiming>("next_open");
  const [killSwitchSim, setKillSwitchSim] = useState(false);
  const [runningBacktest, setRunningBacktest] = useState(false);
  const [backtestError, setBacktestError] = useState<string | null>(null);
  const [backtestResult, setBacktestResult] = useState<BacktestResult | null>(
    null,
  );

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

  function applyPreset(preset: StrategyPreset) {
    const flow = workflowGraphToFlow(preset.graph);
    setWorkflowId(preset.graph.id);
    setWorkflowName(preset.graph.name);
    setWorkflowDesc(preset.graph.description);
    setExecutionPolicy(preset.graph.execution_policy);
    setActiveCurrency(preset.currency);
    setActiveBars(preset.sampleBars);
    setNodes(flow.nodes);
    setEdges(flow.edges);
    setSelectedNodeId(flow.nodes[0]?.id ?? null);
    setBacktestResult(null);
    setBacktestError(null);
    setStatusMessage(null);
    setErrorMessage(null);
  }

  function applySavedWorkflow(graph: WorkflowGraph) {
    const flow = workflowGraphToFlow(graph);
    setWorkflowId(graph.id);
    setWorkflowName(graph.name);
    setWorkflowDesc(graph.description);
    setExecutionPolicy(graph.execution_policy);
    setNodes(flow.nodes);
    setEdges(flow.edges);
    setSelectedNodeId(flow.nodes[0]?.id ?? null);
    setBacktestResult(null);
    setBacktestError(null);
    setStatusMessage(null);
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
    setSelectedNodeId(candidateId);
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
    setStatusMessage(null);
    try {
      const graph = flowToWorkflowGraph(
        {
          id: workflowId,
          name: workflowName,
          description: workflowDesc,
          execution_policy: executionPolicy,
        },
        nodes,
        edges,
      );
      const saved = await client.saveWorkflow(graph);
      setStatusMessage(`${s.savedSuccess} (${saved.id})`);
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
      await refreshCatalogAndSaved();
    } catch (err) {
      setErrorMessage(
        err instanceof Error ? err.message : messages.errors.apiReachFailed,
      );
    }
  }

  async function handleRunBacktest() {
    setRunningBacktest(true);
    setBacktestError(null);
    try {
      const graph = flowToWorkflowGraph(
        {
          id: workflowId,
          name: workflowName,
          description: workflowDesc,
          execution_policy: executionPolicy,
        },
        nodes,
        edges,
      );
      const res = await client.runBacktest({
        workflow: graph,
        bars: activeBars,
        config: {
          initial_cash_krw: initialCashKrw.trim(),
          initial_cash_usd: initialCashUsd.trim(),
          fill_timing: fillTiming,
          kill_switch_active: killSwitchSim,
        },
      });
      setBacktestResult(res);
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

  return (
    <div className="mx-auto max-w-[1440px] space-y-5 px-4 py-6 sm:px-6">
      <header className="flex flex-wrap items-center justify-between gap-4 border-b border-border pb-4">
        <div>
          <div className="flex items-center gap-3">
            <h1 className="text-xl font-bold tracking-tight text-foreground">
              {s.title}
            </h1>
            <Badge tone="backtest">Phase 2B</Badge>
          </div>
          <p className="mt-1 text-xs text-muted-foreground">{s.subtitle}</p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <Button variant="outline" size="sm" asChild>
            <Link href="/">{s.backToDashboard}</Link>
          </Button>
          <Button variant="ghost" size="sm" asChild>
            <Link href="/design-system">{messages.header.designSystemLink}</Link>
          </Button>
          <ThemeControls />
        </div>
      </header>

      {errorMessage ? (
        <Alert role="alert" tone="error">
          {errorMessage}
        </Alert>
      ) : null}

      {statusMessage ? (
        <Alert role="status" tone="success">
          {statusMessage}
        </Alert>
      ) : null}

      <div className="grid grid-cols-1 gap-4 xl:grid-cols-[270px_minmax(0,1fr)_310px]">
        {/* Left column: Presets, Saved Workflows, Node Palette */}
        <div className="space-y-4">
          <Card>
            <CardHeader>
              <CardTitle>{s.presetsTitle}</CardTitle>
            </CardHeader>
            <div className="space-y-2">
              {STRATEGY_PRESETS.map((preset) => (
                <button
                  key={preset.key}
                  type="button"
                  onClick={() => applyPreset(preset)}
                  className="w-full rounded-md border border-border bg-canvas px-3 py-2 text-left transition-colors hover:border-accent hover:bg-surface-elevated"
                >
                  <p className="text-xs font-semibold text-foreground">
                    {locale === "ko" ? preset.labelKo : preset.labelEn}
                  </p>
                  <p className="mt-0.5 text-[11px] text-muted-foreground">
                    {locale === "ko" ? preset.summaryKo : preset.summaryEn}
                  </p>
                </button>
              ))}
            </div>
          </Card>

          <Card>
            <CardHeader>
              <CardTitle>{s.nodePaletteTitle}</CardTitle>
            </CardHeader>
            <p className="mb-2 text-[11px] text-muted-foreground">
              {s.addNodeHint}
            </p>
            <div className="space-y-1.5">
              {nodeCatalog.map((item) => (
                <Button
                  key={item.type}
                  type="button"
                  variant="outline"
                  size="sm"
                  className="w-full justify-between"
                  onClick={() => handleAddNode(item.type)}
                >
                  <span className="inline-flex items-center gap-1.5 truncate">
                    <Plus className="h-3.5 w-3.5 shrink-0" />
                    <span className="truncate font-mono text-xs">
                      {item.type}
                    </span>
                  </span>
                  <Badge tone="neutral">
                    {s.categories[item.category]}
                  </Badge>
                </Button>
              ))}
            </div>
          </Card>

          <Card>
            <CardHeader>
              <CardTitle>{s.savedTitle}</CardTitle>
            </CardHeader>
            {savedWorkflows.length > 0 ? (
              <div className="space-y-2">
                {savedWorkflows.map((wf) => (
                  <div
                    key={wf.id}
                    className="flex items-center justify-between gap-2 rounded-md border border-border bg-canvas px-2.5 py-2"
                  >
                    <button
                      type="button"
                      onClick={() => applySavedWorkflow(wf)}
                      className="min-w-0 flex-1 text-left"
                    >
                      <p className="truncate text-xs font-semibold text-foreground">
                        {wf.name}
                      </p>
                      <p className="truncate font-mono text-[11px] text-muted-foreground">
                        {wf.id}
                      </p>
                    </button>
                    <Button
                      type="button"
                      variant="ghost"
                      size="sm"
                      aria-label={`${s.deleteSaved} ${wf.id}`}
                      onClick={() => void handleDeleteSaved(wf.id)}
                    >
                      <Trash2 className="h-3.5 w-3.5 text-danger-text" />
                    </Button>
                  </div>
                ))}
              </div>
            ) : (
              <p className="text-xs text-muted-foreground">{s.savedEmpty}</p>
            )}
          </Card>
        </div>

        {/* Center column: Workflow Metadata + React Flow DAG Canvas */}
        <div className="space-y-4">
          <Card>
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-4">
              <div className="space-y-1">
                <Label htmlFor="wf-id">{s.workflowIdLabel}</Label>
                <Input
                  id="wf-id"
                  value={workflowId}
                  onChange={(e) => setWorkflowId(e.target.value)}
                  className="font-mono text-xs"
                />
              </div>

              <div className="space-y-1 sm:col-span-2">
                <Label htmlFor="wf-name">{s.workflowNameLabel}</Label>
                <Input
                  id="wf-name"
                  value={workflowName}
                  onChange={(e) => setWorkflowName(e.target.value)}
                />
              </div>

              <div className="space-y-1">
                <Label htmlFor="wf-policy">{s.executionPolicyLabel}</Label>
                <Select
                  id="wf-policy"
                  value={executionPolicy}
                  onChange={(e) =>
                    setExecutionPolicy(e.target.value as ExecutionPolicy)
                  }
                >
                  <option value="AUTO">AUTO</option>
                  <option value="APPROVAL_REQUIRED">APPROVAL_REQUIRED</option>
                  <option value="DRY_RUN">DRY_RUN</option>
                </Select>
              </div>
            </div>

            <div className="mt-3 flex flex-wrap items-center justify-end gap-2">
              <Button
                type="button"
                variant="outline"
                size="sm"
                disabled={saving}
                data-testid="save-workflow-btn"
                onClick={() => void handleSaveWorkflow()}
              >
                <Save className="h-3.5 w-3.5" />
                <span>{saving ? s.savingWorkflow : s.saveWorkflow}</span>
              </Button>
            </div>
          </Card>

          <div
            className="sl-flow-surface h-[440px] w-full overflow-hidden rounded-lg border border-border bg-canvas"
            data-testid="strategy-flow-canvas"
          >
            <ReactFlow
              nodes={nodes}
              edges={edges}
              nodeTypes={NODE_TYPES}
              onNodesChange={onNodesChange}
              onEdgesChange={onEdgesChange}
              onConnect={onConnect}
              onNodeClick={(_event, clickedNode) =>
                setSelectedNodeId(clickedNode.id)
              }
              fitView
            >
              <Background gap={18} size={1} />
              <Controls />
              <MiniMap />
            </ReactFlow>
          </div>
        </div>

        {/* Right column: Selected Node Config Inspector */}
        <div>
          <NodeInspector
            node={selectedNode}
            onUpdateConfig={handleUpdateNodeConfig}
            onDeleteNode={handleDeleteNode}
          />
        </div>
      </div>

      {/* Bottom full-width Backtest Runner & Equity Curve Report */}
      <BacktestPanel
        currency={activeCurrency}
        initialCashKrw={initialCashKrw}
        initialCashUsd={initialCashUsd}
        fillTiming={fillTiming}
        killSwitchSim={killSwitchSim}
        running={runningBacktest}
        error={backtestError}
        result={backtestResult}
        onChangeInitialCashKrw={setInitialCashKrw}
        onChangeInitialCashUsd={setInitialCashUsd}
        onChangeFillTiming={setFillTiming}
        onChangeKillSwitchSim={setKillSwitchSim}
        onRunBacktest={() => void handleRunBacktest()}
      />

      {/* Recurring Market-Aware Auto-Trading Scheduler */}
      <SchedulerPanel
        savedWorkflows={savedWorkflows}
        schedules={schedules}
        onCreateSchedule={handleCreateSchedule}
        onToggleSchedule={handleToggleSchedule}
        onRunNow={handleRunScheduleNow}
        onDeleteSchedule={handleDeleteSchedule}
      />
    </div>
  );
}
