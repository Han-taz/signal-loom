"use client";

import { Button } from "@astryxdesign/core/Button";

import type { SaveProblem } from "@/components/strategy/use-workflow-document";
import {
  Alert,
  AlertDialog,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui";
import { useI18n } from "@/design-system/i18n";
import { localized } from "@/lib/workflow-blocks";

interface UnsavedChangesDialogProps {
  open: boolean;
  saving: boolean;
  onSave: () => void;
  /** True goes ahead and drops the changes; false stays. */
  onSettle: (proceed: boolean) => void;
}

export function UnsavedChangesDialog({ open, saving, onSave, onSettle }: UnsavedChangesDialogProps) {
  const ko = useI18n().locale === "ko";
  return (
    <AlertDialog open={open} onOpenChange={(next) => { if (!next && !saving) onSettle(false); }}>
      <AlertDialogContent data-testid="unsaved-dialog">
        <AlertDialogHeader>
          <AlertDialogTitle>{ko ? "저장하지 않은 변경이 있어요" : "You have unsaved changes"}</AlertDialogTitle>
          <AlertDialogDescription>
            {ko ? "다른 전략을 열기 전에 지금 전략을 저장할까요?" : "Save this strategy before opening another?"}
          </AlertDialogDescription>
        </AlertDialogHeader>
        <AlertDialogFooter className="flex-wrap">
          <Button variant="ghost" label={ko ? "취소" : "Cancel"} isDisabled={saving} onClick={() => onSettle(false)} />
          <Button label={ko ? "저장하지 않고 열기" : "Open without saving"} isDisabled={saving}
            data-testid="unsaved-discard" onClick={() => onSettle(true)} />
          <Button variant="primary" label={ko ? "저장하고 열기" : "Save and open"} isDisabled={saving}
            data-testid="unsaved-save" onClick={onSave} />
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  );
}

interface SaveProblemAlertProps {
  problem: SaveProblem;
  /** What the owner calls the strategy. */
  name: string;
  busy: boolean;
  onSelect: (nodeId: string) => void;
  onOpenTheirs: () => void;
  onSaveCopy: () => void;
  onOverwrite: () => void;
}

export function SaveProblemAlert({ problem, name, busy, onSelect, onOpenTheirs, onSaveCopy, onOverwrite }: SaveProblemAlertProps) {
  const ko = useI18n().locale === "ko";
  switch (problem.kind) {
    case "conflict":
      return (
        <Alert role="alert" tone="warning" data-testid="save-conflict">
          <p>{problem.known
            ? (ko ? `다른 곳에서 ‘${name}’ 전략을 먼저 저장했어요. 내 변경은 아직 저장되지 않았어요.`
              : `“${name}” was saved somewhere else first. Your changes are not saved yet.`)
            : (ko ? `주소(ID)가 같은 전략이 이미 저장돼 있어요. 내 변경은 아직 저장되지 않았어요.`
              : `A strategy with the same address (ID) is already saved. Your changes are not saved yet.`)}</p>
          <div className="mt-2 flex flex-wrap gap-2">
            <Button size="sm" variant="primary" isDisabled={busy} label={ko ? "내 버전을 새 전략으로 저장" : "Save mine as a new strategy"} onClick={onSaveCopy} />
            <Button size="sm" isDisabled={busy} label={ko ? "저장된 버전 열기" : "Open the saved version"} onClick={onOpenTheirs} />
            <Button size="sm" isDisabled={busy} label={ko ? "내 버전으로 덮어쓰기" : "Replace it with mine"} onClick={onOverwrite} />
          </div>
        </Alert>
      );
    case "rejected":
      return (
        <Alert role="alert" tone="error">
          <p>{ko ? "서버가 저장을 거부했어요." : "The server did not accept this strategy."}</p>
          <ul className="mt-1 space-y-1 font-normal">
            {problem.issues.map(({ nodeId, text }, index) => (
              <li key={index}>{nodeId === null ? localized(text, ko) : (
                <button type="button" className="text-left underline-offset-2 hover:underline" onClick={() => onSelect(nodeId)}>
                  {localized(text, ko)}
                </button>
              )}</li>
            ))}
          </ul>
        </Alert>
      );
    case "failed":
      return (
        <Alert role="alert" tone="error">
          {problem.code && `${problem.code}: `}
          {problem.reasons.map((reason, index) => <span key={index} className="block">{reason}</span>)}
        </Alert>
      );
  }
}
