"use client";

import Link from "next/link";
import { useCallback } from "react";

import { useTrading } from "@/components/frame/trading";
import { StrategyEditor } from "@/components/strategy/StrategyEditor";
import { Button, EmptyState, ErrorState, LoadingState } from "@/components/ui";
import { useCopy } from "@/design-system/i18n";
import { ApiRequestError } from "@/lib/api";
import { usePolledResource } from "@/lib/trading/resource";
import type { WorkflowGraph } from "@/lib/workflow-schemas";

interface StrategyDetailScreenProps {
  workflowId: string;
  /** From `?tab=`. Anything unknown opens the rule. */
  initialTab?: string;
}

/** Reads one saved strategy, then hands it to the editor. */
export function StrategyDetailScreen({ workflowId, initialTab }: StrategyDetailScreenProps) {
  const { client } = useTrading();
  const t = useCopy();
  const load = useCallback(async (signal: AbortSignal): Promise<{ graph: WorkflowGraph; revision: number } | null> => {
    try {
      // Revision first: if someone saves in between, our next save conflicts instead of overwriting.
      const { revision } = await client.getWorkflowDependencies(workflowId, signal);
      return { graph: await client.getWorkflow(workflowId, signal), revision: revision ?? 0 };
    } catch (error) {
      if (error instanceof ApiRequestError && error.status === 404) return null;
      throw error;
    }
  }, [client, workflowId]);
  const { resource, refresh } = usePolledResource(load, 0);

  if (resource.kind === "loading") return <LoadingState title={t("전략을 불러오는 중", "Loading the strategy")} />;
  if (resource.kind === "error") return <ErrorState title={t("전략을 읽지 못했습니다", "Could not load the strategy")} detail={resource.error} onRetry={() => void refresh()} />;
  if (!resource.data) {
    return <EmptyState title={t("이 전략은 없습니다", "This strategy does not exist")} detail={t("삭제했거나 주소가 잘못되었습니다.", "It was deleted or the address is wrong.")}
      action={<Button asChild size="sm" variant="outline"><Link href="/strategies">{t("전략 목록으로", "All strategies")}</Link></Button>} />;
  }
  return <StrategyEditor graph={resource.data.graph} revision={resource.data.revision} initialTab={initialTab} />;
}
