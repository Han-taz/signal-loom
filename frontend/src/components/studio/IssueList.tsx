"use client";

import { Alert } from "@/components/ui";
import { useI18n } from "@/design-system/i18n";
import { localized } from "@/lib/workflow-blocks";
import type { Issue } from "@/lib/workflow-validate";

interface IssueListProps {
  issues: readonly Issue[];
  onSelect: (nodeId: string) => void;
}

/** What to fix, worst first. Each entry leads to its block. */
export function IssueList({ issues, onSelect }: IssueListProps) {
  const { locale, messages: { studio } } = useI18n();
  if (!issues.length) return null;
  const errors = issues.filter(({ severity }) => severity === "error");
  const warnings = issues.filter(({ severity }) => severity === "warning");
  return (
    <Alert tone={errors.length ? "error" : "warning"} role="status" data-testid="workflow-issues">
      <p>{errors.length ? `${studio.blocks.fixTitle} (${errors.length})` : `${studio.blocks.noticeTitle} (${warnings.length})`}</p>
      <ul className="mt-1 max-h-40 space-y-1 overflow-y-auto font-normal">
        {[...errors, ...warnings].map(({ nodeId, text }, index) => (
          <li key={index}>
            {nodeId === null ? localized(text, locale === "ko") : (
              <button type="button" className="text-left underline-offset-2 hover:underline" onClick={() => onSelect(nodeId)}>
                <span className="font-mono text-xs">{nodeId}</span> · {localized(text, locale === "ko")}
              </button>
            )}
          </li>
        ))}
      </ul>
    </Alert>
  );
}
