"use client";

import { Trash2 } from "lucide-react";
import { useEffect, useState } from "react";

import {
  Alert,
  Badge,
  Button,
  Card,
  CardHeader,
  CardTitle,
  Label,
} from "@/components/ui";
import { useI18n } from "@/design-system/i18n";
import type { StrategyFlowNode } from "@/lib/workflow-graph";

interface NodeInspectorProps {
  node: StrategyFlowNode | null;
  onUpdateConfig: (nodeId: string, nextConfig: Record<string, unknown>) => void;
  onDeleteNode: (nodeId: string) => void;
}

export function NodeInspector({
  node,
  onUpdateConfig,
  onDeleteNode,
}: NodeInspectorProps) {
  const { messages } = useI18n();
  const s = messages.studio;

  const [jsonText, setJsonText] = useState("");
  const [parseError, setParseError] = useState<string | null>(null);

  useEffect(() => {
    if (node) {
      setJsonText(JSON.stringify(node.data.config, null, 2));
      setParseError(null);
    }
  }, [node]);

  if (node === null) {
    return (
      <Card>
        <CardHeader>
          <CardTitle>{s.inspectorTitle}</CardTitle>
        </CardHeader>
        <p className="text-sm text-muted-foreground">{s.inspectorEmpty}</p>
      </Card>
    );
  }

  const currentNode = node;

  function handleApply() {
    setParseError(null);
    try {
      const parsed: unknown = JSON.parse(jsonText);
      if (
        typeof parsed !== "object" ||
        parsed === null ||
        Array.isArray(parsed)
      ) {
        setParseError(s.invalidJson);
        return;
      }
      onUpdateConfig(currentNode.id, parsed as Record<string, unknown>);
    } catch {
      setParseError(s.invalidJson);
    }
  }

  return (
    <Card>
      <CardHeader className="flex flex-row items-center justify-between gap-2">
        <CardTitle>{s.inspectorTitle}</CardTitle>
        <Button
          type="button"
          variant="danger"
          size="sm"
          onClick={() => onDeleteNode(currentNode.id)}
        >
          <Trash2 className="h-3.5 w-3.5" />
          <span>{s.deleteNode}</span>
        </Button>
      </CardHeader>

      <div className="space-y-3">
        <div className="flex items-center justify-between rounded-md border border-border bg-canvas px-3 py-2 text-xs">
          <span className="text-muted-foreground">{s.nodeIdLabel}</span>
          <span className="font-mono font-semibold text-foreground">
            {currentNode.id}
          </span>
        </div>

        <div className="flex items-center justify-between rounded-md border border-border bg-canvas px-3 py-2 text-xs">
          <span className="text-muted-foreground">{s.nodeTypeLabel}</span>
          <Badge tone="backtest">{currentNode.data.nodeType}</Badge>
        </div>

        <div className="space-y-1.5">
          <Label htmlFor="node-config-json">{s.configJsonLabel}</Label>
          <textarea
            id="node-config-json"
            value={jsonText}
            onChange={(e) => setJsonText(e.target.value)}
            rows={10}
            spellCheck={false}
            className="w-full rounded-md border border-border-strong bg-canvas px-3 py-2 font-mono text-xs text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
          />
        </div>

        {parseError ? (
          <Alert role="alert" tone="error">
            {parseError}
          </Alert>
        ) : null}

        <Button
          type="button"
          variant="primary"
          size="sm"
          className="w-full"
          onClick={handleApply}
        >
          {s.applyJson}
        </Button>
      </div>
    </Card>
  );
}
