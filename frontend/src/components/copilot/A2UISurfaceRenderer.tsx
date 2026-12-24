"use client";

import { Badge } from "@astryxdesign/core/Badge";
import { Button } from "@astryxdesign/core/Button";
import { Card } from "@astryxdesign/core/Card";
import { Heading } from "@astryxdesign/core/Heading";
import { HStack } from "@astryxdesign/core/HStack";
import { Text } from "@astryxdesign/core/Text";
import { VStack } from "@astryxdesign/core/VStack";
import { AlertTriangle, Check, FileDiff, ShieldAlert, ShoppingCart, Trash2, X } from "lucide-react";

import { Alert, Input, Label, Select } from "@/components/ui";
import { useI18n } from "@/design-system/i18n";
import { resolvePropValue, setFormPointer } from "@/lib/a2ui-pointer";
import type { A2UIComponentNode, A2UISurfaceState } from "@/lib/a2ui-schemas";

/** Strictly allow-listed `signalloom.v1` component catalog; unknown components are safely ignored. */
const ALLOWLIST = new Set([
  "Card",
  "Text",
  "MetricRow",
  "ChoiceGroup",
  "TextInput",
  "DecimalInput",
  "AllocationSlider",
  "DiagnosticsCard",
  "WorkflowDiffCard",
  "OrderDraftCard",
  "ConfirmDangerCard",
  "ActionBar",
]);

interface A2UISurfaceRendererProps {
  surface: A2UISurfaceState;
  busy?: boolean;
  stale?: boolean;
  onUpdateDataModel: (surfaceId: string, nextModel: Record<string, unknown>) => void;
  onDispatchAction: (
    surfaceId: string,
    componentId: string,
    actionName: string,
    context: Record<string, unknown>,
  ) => void;
  onFillOrderDraft?: () => void;
}

function asString(val: unknown, fallback = ""): string {
  if (typeof val === "string") return val;
  if (typeof val === "number" || typeof val === "boolean") return String(val);
  return fallback;
}

function asStringList(val: unknown): string[] {
  if (!Array.isArray(val)) return [];
  return val.filter((item): item is string => typeof item === "string");
}

interface RequestOutcome {
  text: string;
  done: boolean;
  detail: string;
}

function asRequestOutcomes(val: unknown): RequestOutcome[] {
  if (!Array.isArray(val)) return [];
  return val.flatMap((item: unknown) => {
    if (typeof item !== "object" || item === null) return [];
    const { text, done, detail } = item as { text?: unknown; done?: unknown; detail?: unknown };
    return typeof text === "string" ? [{ text, done: done === true, detail: asString(detail) }] : [];
  });
}

function extractPointer(raw: unknown): string | null {
  if (
    typeof raw === "object" &&
    raw !== null &&
    !Array.isArray(raw) &&
    "@path" in raw &&
    typeof (raw as { "@path": unknown })["@path"] === "string"
  ) {
    return (raw as { "@path": string })["@path"];
  }
  return null;
}

export function A2UISurfaceRenderer({
  surface,
  busy = false,
  stale = false,
  onUpdateDataModel,
  onDispatchAction,
  onFillOrderDraft,
}: A2UISurfaceRendererProps) {
  const { locale } = useI18n();
  const ko = locale === "ko";
  const root = surface.components.root;
  if (!root || !ALLOWLIST.has(root.component)) return null;

  const model = surface.dataModel;

  function renderNode(node: A2UIComponentNode, visited: Set<string>): React.ReactNode {
    if (!ALLOWLIST.has(node.component) || visited.has(node.id)) return null;
    const nextVisited = new Set(visited);
    nextVisited.add(node.id);
    const props = node.props;

    if (node.component === "Card") {
      const title = asString(resolvePropValue(model, props.title));
      return (
        <Card key={node.id} padding={4} data-testid={`a2ui-surface-${surface.surfaceId}`}>
          <VStack gap={3}>
            {title && <Heading level={4}>{title}</Heading>}
            {node.children.map((cid) => {
              const child = surface.components[cid];
              return child ? renderNode(child, nextVisited) : null;
            })}
          </VStack>
        </Card>
      );
    }

    if (node.component === "Text") {
      const text = asString(resolvePropValue(model, props.text));
      if (!text) return null;
      const isSecondary = props.tone === "secondary";
      return (
        <Text key={node.id} size="sm" color={isSecondary ? "secondary" : "primary"}>
          {text}
        </Text>
      );
    }

    if (node.component === "MetricRow") {
      const label = asString(resolvePropValue(model, props.label));
      const value = asString(resolvePropValue(model, props.value));
      return (
        <HStack
          key={node.id}
          justify="between"
          align="center"
          gap={2}
          className="rounded-md border border-border bg-canvas px-2.5 py-1.5"
        >
          <Text size="sm" color="secondary">{label}</Text>
          <span className="sl-tabular text-sm font-semibold text-foreground">{value}</span>
        </HStack>
      );
    }

    if (node.component === "DecimalInput" || node.component === "TextInput") {
      const label = asString(resolvePropValue(model, props.label));
      const ptr = extractPointer(props.value);
      const val = asString(resolvePropValue(model, props.value));
      return (
        <div key={node.id} className="space-y-1">
          <Label htmlFor={`${surface.surfaceId}-${node.id}`}>{label}</Label>
          <Input
            id={`${surface.surfaceId}-${node.id}`}
            data-testid={`a2ui-input-${node.id}`}
            value={val}
            disabled={busy || stale}
            onChange={(e) => {
              if (!ptr) return;
              onUpdateDataModel(surface.surfaceId, setFormPointer(model, ptr, e.target.value));
            }}
          />
        </div>
      );
    }

    if (node.component === "AllocationSlider") {
      const label = asString(resolvePropValue(model, props.label));
      const ptr = extractPointer(props.value);
      const rawFrac = asString(resolvePropValue(model, props.value), "0.15");
      const parsedNum = Number(rawFrac);
      const pct = Number.isFinite(parsedNum)
        ? Math.max(1, Math.min(100, Math.round(parsedNum * 100)))
        : 15;
      return (
        <div key={node.id} className="space-y-1.5">
          <HStack justify="between" align="center">
            <Label htmlFor={`${surface.surfaceId}-${node.id}`}>{label}</Label>
            <Badge variant="info" label={`${pct}%`} />
          </HStack>
          <input
            id={`${surface.surfaceId}-${node.id}`}
            type="range"
            min={1}
            max={100}
            step={1}
            value={pct}
            disabled={busy || stale}
            data-testid={`a2ui-slider-${node.id}`}
            className="w-full accent-accent"
            onChange={(e) => {
              if (!ptr) return;
              const nextPct = Math.max(1, Math.min(100, Number(e.target.value) || 1));
              const nextFraction = nextPct === 100 ? "1.00" : `0.${String(nextPct).padStart(2, "0")}`;
              onUpdateDataModel(surface.surfaceId, setFormPointer(model, ptr, nextFraction));
            }}
          />
        </div>
      );
    }

    if (node.component === "ChoiceGroup") {
      const label = asString(resolvePropValue(model, props.label));
      const ptr = extractPointer(props.value);
      const val = asString(resolvePropValue(model, props.value));
      const rawOptions = Array.isArray(props.options) ? props.options : [];
      return (
        <div key={node.id} className="space-y-1">
          <Label htmlFor={`${surface.surfaceId}-${node.id}`}>{label}</Label>
          <Select
            id={`${surface.surfaceId}-${node.id}`}
            data-testid={`a2ui-select-${node.id}`}
            value={val}
            disabled={busy || stale}
            onChange={(e) => {
              if (!ptr) return;
              onUpdateDataModel(surface.surfaceId, setFormPointer(model, ptr, e.target.value));
            }}
          >
            {rawOptions.map((opt) => {
              if (typeof opt !== "object" || opt === null) return null;
              const o = opt as { value?: string; label?: string };
              if (!o.value) return null;
              return (
                <option key={o.value} value={o.value}>
                  {o.label ?? o.value}
                </option>
              );
            })}
          </Select>
        </div>
      );
    }

    if (node.component === "ActionBar") {
      const primaryLabel = asString(resolvePropValue(model, props.primaryLabel), ko ? "적용" : "Apply");
      const actionName = asString(props.actionName);
      const rawBindings =
        typeof props.contextBindings === "object" && props.contextBindings !== null
          ? (props.contextBindings as Record<string, unknown>)
          : {};
      return (
        <HStack key={node.id} gap={2} wrap="wrap" align="center">
          <Button
            type="button"
            size="sm"
            variant="primary"
            icon={<Check size={14} />}
            isDisabled={busy || stale || !actionName}
            data-testid={`a2ui-action-${actionName}`}
            label={primaryLabel}
            onClick={() => {
              const resolvedCtx: Record<string, unknown> = {};
              for (const [k, v] of Object.entries(rawBindings)) {
                resolvedCtx[k] = resolvePropValue(model, v);
              }
              onDispatchAction(surface.surfaceId, node.id, actionName, resolvedCtx);
            }}
          />
        </HStack>
      );
    }

    if (node.component === "WorkflowDiffCard") {
      const title = asString(resolvePropValue(model, props.title));
      const wfName = asString(resolvePropValue(model, props.workflowName));
      const changes = asStringList(resolvePropValue(model, props.changes));
      const requests = asRequestOutcomes(resolvePropValue(model, props.requests));
      const hasActiveSchedule = Boolean(resolvePropValue(model, props.hasActiveSchedule));
      const proposalId = asString(resolvePropValue(model, props.proposalId));
      const proposalSignature = asString(resolvePropValue(model, props.proposalSignature));
      const applyLabel = asString(resolvePropValue(model, props.applyLabel), ko ? "캔버스에 적용" : "Apply");
      const discardLabel = asString(resolvePropValue(model, props.discardLabel), ko ? "취소" : "Discard");

      return (
        <Card key={node.id} padding={4} data-testid="a2ui-workflow-diff-card">
          <VStack gap={3}>
            <HStack justify="between" align="center" gap={2} wrap="wrap">
              <HStack gap={2} align="center">
                <FileDiff size={16} className="text-accent" />
                <Heading level={4}>{title}</Heading>
              </HStack>
              {stale && (
                <Badge
                  variant="warning"
                  label={ko ? "이전 규칙 기준 (만료)" : "Stale draft"}
                />
              )}
            </HStack>
            {wfName && <Text size="sm" color="secondary">{wfName}</Text>}

            {requests.length > 0 && (
              <div data-testid="a2ui-request-outcomes" className="space-y-1.5">
                <Text size="sm" color="secondary">
                  {asString(
                    resolvePropValue(model, props.requestsTitle),
                    ko ? "요청별 처리 결과" : "Result per request",
                  )}
                </Text>
                <ul className="space-y-1.5 text-sm text-foreground">
                  {requests.map((request, idx) => (
                    <li key={idx} className="flex items-start gap-2">
                      <Badge
                        variant={request.done ? "info" : "warning"}
                        label={request.done ? (ko ? "완료" : "Done") : ko ? "안 됨" : "Not done"}
                      />
                      <span>
                        {request.text}
                        {request.detail && (
                          <span className="text-muted-foreground">{` · ${request.detail}`}</span>
                        )}
                      </span>
                    </li>
                  ))}
                </ul>
                <Text size="sm" color="secondary">{ko ? "실제 변경 내용" : "Actual changes"}</Text>
              </div>
            )}

            <ul className="space-y-1 rounded-md border border-dashed border-border-strong bg-canvas p-2.5 text-xs font-mono text-foreground">
              {changes.map((line, idx) => (
                <li key={idx}>{line}</li>
              ))}
            </ul>

            {hasActiveSchedule && (
              <Alert tone="warning">
                {ko
                  ? "실행 중인 스케줄이 연결된 전략입니다. 캔버스에 적용한 뒤 [새 전략으로 저장]하는 것을 권장해요."
                  : "An active schedule depends on this workflow. Consider saving as a new draft after applying."}
              </Alert>
            )}

            <HStack gap={2} wrap="wrap">
              <Button
                type="button"
                size="sm"
                variant="primary"
                icon={<Check size={14} />}
                isDisabled={busy || stale}
                data-testid="a2ui-apply-proposal-btn"
                label={applyLabel}
                onClick={() =>
                  onDispatchAction(surface.surfaceId, node.id, "apply_proposal", {
                    proposalId,
                    proposalSignature,
                  })
                }
              />
              <Button
                type="button"
                size="sm"
                variant="secondary"
                icon={<X size={14} />}
                isDisabled={busy}
                data-testid="a2ui-discard-proposal-btn"
                label={discardLabel}
                onClick={() =>
                  onDispatchAction(surface.surfaceId, node.id, "discard_proposal", {
                    proposalId,
                  })
                }
              />
            </HStack>
          </VStack>
        </Card>
      );
    }

    if (node.component === "ConfirmDangerCard") {
      const title = asString(resolvePropValue(model, props.title));
      const targetName = asString(resolvePropValue(model, props.targetName));
      const targetId = asString(resolvePropValue(model, props.targetId));
      const warning = asString(resolvePropValue(model, props.warning));
      const blocked = Boolean(resolvePropValue(model, props.blocked));
      const proposalId = asString(resolvePropValue(model, props.proposalId));
      const proposalSignature = asString(resolvePropValue(model, props.proposalSignature));
      const confirmLabel = asString(resolvePropValue(model, props.confirmLabel), ko ? "영구 삭제 확인" : "Confirm delete");
      const cancelLabel = asString(resolvePropValue(model, props.cancelLabel), ko ? "취소" : "Cancel");

      return (
        <Card key={node.id} padding={4} data-testid="a2ui-confirm-danger-card">
          <VStack gap={3}>
            <HStack gap={2} align="center">
              <ShieldAlert size={16} className="text-danger-text" />
              <Heading level={4}>{title}</Heading>
            </HStack>
            <Text size="sm">{`${targetName} (${targetId})`}</Text>
            <Alert tone={blocked ? "error" : "warning"}>{warning}</Alert>
            <HStack gap={2} wrap="wrap">
              <Button
                type="button"
                size="sm"
                variant="primary"
                icon={<Trash2 size={14} />}
                isDisabled={busy || blocked}
                data-testid="a2ui-confirm-delete-btn"
                label={confirmLabel}
                onClick={() =>
                  onDispatchAction(surface.surfaceId, node.id, "confirm_delete_workflow", {
                    proposalId,
                    proposalSignature,
                  })
                }
              />
              <Button
                type="button"
                size="sm"
                variant="secondary"
                icon={<X size={14} />}
                isDisabled={busy}
                label={cancelLabel}
                onClick={() =>
                  onDispatchAction(surface.surfaceId, node.id, "discard_proposal", {
                    proposalId,
                  })
                }
              />
            </HStack>
          </VStack>
        </Card>
      );
    }

    if (node.component === "OrderDraftCard") {
      const title = asString(resolvePropValue(model, props.title));
      const symbolLabel = asString(resolvePropValue(model, props.symbolLabel));
      const side = asString(resolvePropValue(model, props.side));
      const quantity = asString(resolvePropValue(model, props.quantity));
      const limitPrice = asString(resolvePropValue(model, props.limitPrice));
      const estimatedTotal = asString(resolvePropValue(model, props.estimatedTotal));
      const fillLabel = asString(resolvePropValue(model, props.fillLabel), ko ? "주문 폼에 채우기" : "Fill order form");

      return (
        <Card key={node.id} padding={4} data-testid="a2ui-order-draft-card">
          <VStack gap={2}>
            <HStack gap={2} align="center">
              <ShoppingCart size={16} className="text-accent" />
              <Heading level={4}>{title}</Heading>
            </HStack>
            <HStack justify="between" className="text-sm">
              <Text size="sm" color="secondary">{ko ? "종목" : "Stock"}</Text>
              <span className="font-semibold text-foreground">{symbolLabel}</span>
            </HStack>
            <HStack justify="between" className="text-sm">
              <Text size="sm" color="secondary">{ko ? "구분 · 수량" : "Side · Qty"}</Text>
              <span className="sl-tabular font-semibold text-foreground">
                {`${side === "sell" ? (ko ? "매도" : "SELL") : ko ? "매수" : "BUY"} · ${quantity}${ko ? "주" : " sh"}`}
              </span>
            </HStack>
            <HStack justify="between" className="text-sm">
              <Text size="sm" color="secondary">{ko ? "지정가 / 예상금액" : "Limit / Est."}</Text>
              <span className="sl-tabular font-semibold text-foreground">
                {`${limitPrice} · ${estimatedTotal}`}
              </span>
            </HStack>
            <Button
              type="button"
              size="sm"
              variant="primary"
              icon={<ShoppingCart size={14} />}
              isDisabled={busy || !onFillOrderDraft}
              data-testid="a2ui-fill-order-btn"
              label={fillLabel}
              onClick={() => onFillOrderDraft?.()}
            />
          </VStack>
        </Card>
      );
    }

    if (node.component === "DiagnosticsCard") {
      const title = asString(resolvePropValue(model, props.title));
      const severity = asString(props.severity, "info");
      const reasons = asStringList(resolvePropValue(model, props.reasons));
      const tone = severity === "error" ? "error" : severity === "warning" ? "warning" : "info";
      return (
        <Card key={node.id} padding={4} data-testid="a2ui-diagnostics-card">
          <VStack gap={2}>
            <HStack gap={2} align="center">
              <AlertTriangle size={15} className="text-warning-text" />
              <Heading level={4}>{title}</Heading>
            </HStack>
            <Alert tone={tone}>
              <ul className="list-disc space-y-1 pl-4 text-xs">
                {reasons.map((r, i) => (
                  <li key={i}>{r}</li>
                ))}
              </ul>
            </Alert>
          </VStack>
        </Card>
      );
    }

    return null;
  }

  return <>{renderNode(root, new Set())}</>;
}
