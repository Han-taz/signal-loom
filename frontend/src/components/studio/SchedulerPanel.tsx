"use client";

import { Button as Action } from "@astryxdesign/core/Button";
import { Card } from "@astryxdesign/core/Card";
import { CheckboxInput } from "@astryxdesign/core/CheckboxInput";
import { Clock, Play, Trash2 } from "lucide-react";
import { useState, type FormEvent } from "react";

import {
  Alert,
  Badge,
  Button,
  CardDescription,
  CardHeader,
  CardTitle,
  Input,
  Label,
  Select,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui";
import { useI18n } from "@/design-system/i18n";
import { ApiRequestError } from "@/lib/api";
import type {
  ExecutionPolicy,
  ScheduleCreateRequest,
  StrategyRunSummary,
  StrategySchedule,
  WorkflowGraph,
} from "@/lib/workflow-schemas";

interface SchedulerPanelProps {
  blocked: boolean;
  savedWorkflows: readonly WorkflowGraph[];
  schedules: readonly StrategySchedule[];
  onCreateSchedule: (req: ScheduleCreateRequest) => Promise<void>;
  onToggleSchedule: (scheduleId: string, enabled: boolean) => Promise<void>;
  onRunNow: (scheduleId: string) => Promise<StrategyRunSummary>;
  onDeleteSchedule: (scheduleId: string) => Promise<void>;
}

export function SchedulerPanel({
  blocked,
  savedWorkflows,
  schedules,
  onCreateSchedule,
  onToggleSchedule,
  onRunNow,
  onDeleteSchedule,
}: SchedulerPanelProps) {
  const { messages, locale } = useI18n();
  const ko = locale === "ko";
  const sc = messages.studio.scheduler;

  const [scheduleId, setScheduleId] = useState("paper-loop-1");
  const [customName, setName] = useState<string | null>(null);
  const name = customName ?? messages.workspace.sampleSchedule;
  const [workflowId, setWorkflowId] = useState("");
  const [intervalSec, setIntervalSec] = useState("300");
  const [policy, setPolicy] = useState<ExecutionPolicy>("DRY_RUN");
  const [marketHoursOnly, setMarketHoursOnly] = useState(true);
  const [creating, setCreating] = useState(false);
  const [runningId, setRunningId] = useState<string | null>(null);
  const [confirmingDeleteId, setConfirmingDeleteId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [lastRunMsg, setLastRunMsg] = useState<string | null>(null);

  const effectiveWorkflowId = workflowId || savedWorkflows[0]?.id || "";

  function showFailure(err: unknown) {
    setError(
      err instanceof ApiRequestError
        ? `${err.code}: ${err.message}`
        : err instanceof Error
          ? err.message
          : messages.errors.apiReachFailed,
    );
  }

  async function handleChange(change: () => Promise<void>) {
    setConfirmingDeleteId(null);
    setError(null);
    try {
      await change();
    } catch (err) {
      showFailure(err);
    }
  }

  async function handleSubmit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    setError(null);
    setLastRunMsg(null);
    if (!effectiveWorkflowId) {
      setError(sc.saveWorkflowFirstHint);
      return;
    }

    const parsedInterval = Number.parseInt(intervalSec, 10);
    setCreating(true);
    try {
      await onCreateSchedule({
        schedule_id: scheduleId.trim(),
        workflow_id: effectiveWorkflowId,
        name: name.trim(),
        enabled: false,
        interval_seconds: Number.isFinite(parsedInterval) ? parsedInterval : 300,
        market_hours_only: marketHoursOnly,
        execution_policy: policy,
      });
    } catch (err) {
      showFailure(err);
    } finally {
      setCreating(false);
    }
  }

  async function handleRunNow(id: string) {
    setRunningId(id);
    setError(null);
    setLastRunMsg(null);
    try {
      const summary = await onRunNow(id);
      setLastRunMsg(
        `${sc.runSummaryPrefix} [${summary.status}] — intents:${summary.intents_emitted}, submitted:${summary.orders_submitted}, rejected:${summary.orders_rejected}`,
      );
    } catch (err) {
      showFailure(err);
    } finally {
      setRunningId(null);
    }
  }

  return (
    <Card>
      <CardHeader>
        <div className="flex items-center gap-2">
          <Clock className="h-4 w-4 text-accent" />
          <CardTitle>{sc.title}</CardTitle>
        </div>
        <CardDescription>{sc.desc}</CardDescription>
      </CardHeader>

      <form
        onSubmit={handleSubmit}
        className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-6"
      >
        <div className="space-y-1">
          <Label htmlFor="sched-id">{sc.scheduleId}</Label>
          <Input
            id="sched-id"
            value={scheduleId}
            onChange={(e) => setScheduleId(e.target.value)}
            className="font-mono text-xs"
          />
        </div>

        <div className="space-y-1">
          <Label htmlFor="sched-name">{sc.scheduleName}</Label>
          <Input
            id="sched-name"
            value={name}
            onChange={(e) => setName(e.target.value)}
          />
        </div>

        <div className="space-y-1">
          <Label htmlFor="sched-wf">{sc.workflowId}</Label>
          <Select
            id="sched-wf"
            value={effectiveWorkflowId}
            onChange={(e) => setWorkflowId(e.target.value)}
          >
            {savedWorkflows.length === 0 ? (
              <option value="">—</option>
            ) : (
              savedWorkflows.map((wf) => (
                <option key={wf.id} value={wf.id}>
                  {wf.name} ({wf.id})
                </option>
              ))
            )}
          </Select>
        </div>

        <div className="space-y-1">
          <Label htmlFor="sched-interval">{sc.intervalSeconds}</Label>
          <Input
            id="sched-interval"
            value={intervalSec}
            onChange={(e) => setIntervalSec(e.target.value)}
            className="sl-tabular font-mono"
          />
        </div>

        <div className="space-y-1">
          <Label htmlFor="sched-policy">{sc.policy}</Label>
          <Select
            id="sched-policy"
            value={policy}
            onChange={(e) => setPolicy(e.target.value as ExecutionPolicy)}
          >
            <option value="DRY_RUN">{messages.workspace.policyDry}</option>
            <option value="APPROVAL_REQUIRED">{messages.workspace.policyApproval}</option>
            <option value="AUTO">{messages.workspace.policyAuto}</option>
          </Select>
        </div>

        <div className="flex flex-col justify-end gap-2">
          <CheckboxInput size="sm" value={marketHoursOnly} label={sc.marketHoursOnly} onChange={setMarketHoursOnly} />
          <Action type="submit" variant="primary" size="sm" isDisabled={creating}
            label={creating ? sc.creatingAction : sc.createAction} data-testid="create-schedule-btn" />
        </div>
      </form>

      {error ? (
        <Alert role="alert" tone="error" className="mt-3">
          {error}
        </Alert>
      ) : null}

      {lastRunMsg ? (
        <Alert role="status" data-testid="schedule-run-status" tone="success" className="mt-3">
          {lastRunMsg}
        </Alert>
      ) : null}

      <div className="mt-4">
        {schedules.length > 0 ? (
          <Table className="text-xs">
            <TableHeader>
              <TableRow>
                <TableHead>{sc.scheduleName}</TableHead>
                <TableHead>{sc.workflowId}</TableHead>
                <TableHead>{sc.policy}</TableHead>
                <TableHead>{sc.intervalSeconds}</TableHead>
                <TableHead>{sc.lastStatus}</TableHead>
                <TableHead className="pr-0 text-right">
                  {messages.orderLog.action}
                </TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {schedules.map((item) => (
                <TableRow key={item.schedule_id}>
                  <TableCell>
                    <div className="flex items-center gap-2">
                      <Badge tone={item.enabled ? "success" : "neutral"}>
                        {item.enabled ? sc.enabledBadge : sc.pausedBadge}
                      </Badge>
                      <span className="font-semibold text-foreground">
                        {item.name}
                      </span>
                    </div>
                  </TableCell>
                  <TableCell className="font-mono text-muted-foreground">
                    {item.workflow_id}
                  </TableCell>
                  <TableCell>
                    <Badge
                      tone={
                        item.execution_policy === "AUTO"
                          ? "paper"
                          : item.execution_policy === "APPROVAL_REQUIRED"
                            ? "backtest"
                            : "neutral"
                      }
                    >
                      {item.execution_policy === "AUTO" ? messages.workspace.policyAuto
                        : item.execution_policy === "DRY_RUN" ? messages.workspace.policyDry : messages.workspace.policyApproval}
                    </Badge>
                  </TableCell>
                  <TableCell className="sl-tabular font-mono">
                    {item.interval_seconds}s
                  </TableCell>
                  <TableCell className="font-mono text-muted-foreground">
                    {item.last_status ?? "—"}
                  </TableCell>
                  <TableCell className="pr-0 text-right">
                    <div className="inline-flex items-center gap-1.5">
                      <Button
                        type="button"
                        variant="outline"
                        size="sm"
                        disabled={!item.enabled && blocked && item.execution_policy !== "DRY_RUN"}
                        onClick={() =>
                          void handleChange(() => onToggleSchedule(item.schedule_id, !item.enabled))
                        }
                      >
                        {item.enabled ? sc.pauseBtn : sc.enableBtn}
                      </Button>
                      <Button
                        type="button"
                        variant="secondary"
                        size="sm"
                        disabled={runningId === item.schedule_id || (blocked && item.execution_policy !== "DRY_RUN")}
                        data-testid={`run-schedule-${item.schedule_id}`}
                        onClick={() => void handleRunNow(item.schedule_id)}
                      >
                        <Play className="h-3 w-3" />
                        <span>
                          {runningId === item.schedule_id
                            ? sc.runningBtn
                            : sc.runNowBtn}
                        </span>
                      </Button>
                      {confirmingDeleteId === item.schedule_id ? (
                        <>
                          <Button type="button" variant="danger" size="sm"
                            onClick={() => void handleChange(() => onDeleteSchedule(item.schedule_id))}>
                            {ko ? "삭제 확인" : "Confirm delete"}
                          </Button>
                          <Button type="button" variant="ghost" size="sm" onClick={() => setConfirmingDeleteId(null)}>
                            {ko ? "취소" : "Cancel"}
                          </Button>
                        </>
                      ) : (
                        <Button
                          type="button"
                          variant="ghost"
                          size="sm"
                          aria-label={`${sc.deleteBtn} ${item.schedule_id}`}
                          onClick={() => {
                            setError(null);
                            setConfirmingDeleteId(item.schedule_id);
                          }}
                        >
                          <Trash2 className="h-3.5 w-3.5 text-danger-text" />
                        </Button>
                      )}
                    </div>
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        ) : (
          <p className="text-sm text-muted-foreground">{sc.empty}</p>
        )}
      </div>
    </Card>
  );
}
