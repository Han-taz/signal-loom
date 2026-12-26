"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";

import { useTrading } from "@/components/frame/trading";
import {
  Alert, AlertDialog, AlertDialogContent, AlertDialogDescription, AlertDialogFooter, AlertDialogHeader, AlertDialogTitle, Button,
} from "@/components/ui";
import { useCopy } from "@/design-system/i18n";
import { ApiRequestError } from "@/lib/api";
import { describeFailure } from "@/lib/plain-error";
import { listScheduleDependencies, type ScheduleDependency } from "@/lib/strategy-list-api";

interface Target { id: string; name: string }

type Phase =
  | { kind: "checking" }
  /** Without knowing its schedules, nothing is deleted. */
  | { kind: "unreadable"; error: string }
  | { kind: "ready"; schedules: ScheduleDependency[]; note?: "changed" | "refused"; error?: string }
  /** The strategy is gone but some of its paused schedules are not. */
  | { kind: "leftover"; schedules: ScheduleDependency[]; error: string };

const message = (failure: unknown) => describeFailure(failure);
const isMissing = (failure: unknown) => failure instanceof ApiRequestError && failure.status === 404;
const fingerprint = (schedules: readonly ScheduleDependency[]) =>
  schedules.map(({ schedule_id, enabled }) => `${schedule_id}:${enabled}`).sort().join();

/**
 * Deletes a strategy and the paused schedules that only run it. An enabled schedule blocks it: the
 * owner pauses it first, so nothing that is trading disappears as a side effect.
 */
export function StrategyDeleteDialog({ target, onClose, onDeleted }: {
  target: Target;
  onClose: () => void;
  onDeleted: (target: Target) => void;
}) {
  const { client } = useTrading();
  const t = useCopy();
  const [phase, setPhase] = useState<Phase>({ kind: "checking" });
  const [pending, setPending] = useState(false);

  const check = useCallback(async (signal?: AbortSignal) => {
    setPhase({ kind: "checking" });
    try {
      const schedules = await listScheduleDependencies(client, target.id, signal);
      if (!signal?.aborted) setPhase({ kind: "ready", schedules });
    } catch (failure) {
      if (!signal?.aborted) setPhase({ kind: "unreadable", error: message(failure) });
    }
  }, [client, target.id]);

  useEffect(() => {
    const controller = new AbortController();
    void check(controller.signal);
    return () => controller.abort();
  }, [check]);

  /** Safe to repeat: a schedule that is already gone counts as removed. */
  async function removeSchedules(schedules: ScheduleDependency[]) {
    const left: ScheduleDependency[] = [];
    let error = "";
    for (const schedule of schedules) {
      try {
        await client.deleteSchedule(schedule.schedule_id);
      } catch (failure) {
        if (isMissing(failure)) continue;
        left.push(schedule);
        error = message(failure);
      }
    }
    if (left.length > 0) return setPhase({ kind: "leftover", schedules: left, error });
    onClose();
  }

  async function remove(shown: ScheduleDependency[]) {
    setPending(true);
    try {
      // A schedule may have been added or enabled since the dialog opened.
      const now = await listScheduleDependencies(client, target.id);
      if (fingerprint(now) !== fingerprint(shown)) return setPhase({ kind: "ready", schedules: now, note: "changed" });
      try {
        await client.deleteWorkflow(target.id);
      } catch (failure) {
        if (failure instanceof ApiRequestError && failure.code === "workflow_dependency_conflict") {
          return setPhase({ kind: "ready", schedules: await listScheduleDependencies(client, target.id), note: "refused" });
        }
        if (!isMissing(failure)) throw failure;
      }
      onDeleted(target);
      await removeSchedules(now);
    } catch (failure) {
      setPhase({ kind: "ready", schedules: shown, error: message(failure) });
    } finally {
      setPending(false);
    }
  }

  async function retryLeftover(schedules: ScheduleDependency[]) {
    setPending(true);
    await removeSchedules(schedules);
    setPending(false);
  }

  const enabled = phase.kind === "ready" ? phase.schedules.filter((schedule) => schedule.enabled) : [];
  const names = (schedules: readonly ScheduleDependency[]) => (
    <ul className="mt-1 list-disc pl-5 text-foreground">{schedules.map((schedule) => <li key={schedule.schedule_id}>{schedule.name}</li>)}</ul>
  );

  return (
    <AlertDialog open onOpenChange={(open) => { if (!open && !pending) onClose(); }}>
      <AlertDialogContent>
        <AlertDialogHeader>
          <AlertDialogTitle>
            {phase.kind === "leftover" ? t("일정이 남았습니다", "A schedule is left") : t(`‘${target.name}’ 전략 삭제`, `Delete “${target.name}”`)}
          </AlertDialogTitle>
          <AlertDialogDescription asChild>
            <div className="space-y-2" aria-live="polite">
              {phase.kind === "checking" && <p>{t("이 전략의 일정을 확인하는 중입니다.", "Checking this strategy’s schedules.")}</p>}
              {phase.kind === "unreadable" && (
                <p className="text-warning-text">{t("일정을 확인하지 못해 삭제하지 않습니다.", "Its schedules could not be read, so nothing is deleted.")} {phase.error}</p>
              )}
              {phase.kind === "leftover" && (
                <>
                  <p>{t("전략은 삭제했지만 멈춘 일정을 지우지 못했습니다.", "The strategy is deleted, but these paused schedules could not be removed.")} {phase.error}</p>
                  {names(phase.schedules)}
                </>
              )}
              {phase.kind === "ready" && phase.note === "changed" && (
                <Alert tone="warning">{t("그사이 일정이 바뀌었습니다. 다시 확인해 주세요. 아직 아무것도 지우지 않았습니다.", "The schedules changed in the meantime. Check again. Nothing was deleted.")}</Alert>
              )}
              {phase.kind === "ready" && phase.note === "refused" && (
                <Alert tone="warning">{t("서버가 삭제를 거절했습니다. 켜진 일정이 이 전략을 쓰고 있습니다. 아직 아무것도 지우지 않았습니다.", "The server refused: an enabled schedule uses this strategy. Nothing was deleted.")}</Alert>
              )}
              {phase.kind === "ready" && phase.error && (
                <Alert role="alert" tone="error">{t("삭제하지 못했습니다.", "Could not delete.")} {phase.error}</Alert>
              )}
              {phase.kind === "ready" && enabled.length > 0 && (
                <>
                  <p className="font-medium text-warning-text">{t("켜진 일정이 있어 삭제할 수 없습니다. 먼저 운용 탭에서 일정을 멈추세요.", "An enabled schedule runs this strategy. Pause it on the Run tab first.")}</p>
                  {names(enabled)}
                </>
              )}
              {phase.kind === "ready" && enabled.length === 0 && (
                <>
                  {phase.schedules.length > 0 ? (
                    <div>
                      <p>{t("멈춰 있는 이 일정도 함께 삭제합니다.", "These paused schedules are deleted with it.")}</p>
                      {names(phase.schedules)}
                    </div>
                  ) : <p>{t("이 전략의 일정은 없습니다.", "It has no schedule.")}</p>}
                  <p>{t("사 둔 종목은 팔지 않고, 주문·체결·판단 기록은 남습니다. 모의 경주에 나가 있으면 그 참가는 승급할 수 없게 됩니다. 되돌릴 수 없습니다.", "Holdings are not sold, and orders, fills and decisions are kept. A race entry of this strategy can no longer be promoted. This cannot be undone.")}</p>
                </>
              )}
            </div>
          </AlertDialogDescription>
        </AlertDialogHeader>
        <AlertDialogFooter>
          <Button variant="outline" disabled={pending} onClick={onClose}>{phase.kind === "leftover" ? t("닫기", "Close") : t("취소", "Cancel")}</Button>
          {phase.kind === "unreadable" && <Button onClick={() => void check()}>{t("다시 확인", "Check again")}</Button>}
          {phase.kind === "leftover" && (
            <Button disabled={pending} onClick={() => void retryLeftover(phase.schedules)}>{t("일정 다시 지우기", "Remove the schedule again")}</Button>
          )}
          {phase.kind === "ready" && enabled.length > 0 && (
            <Button asChild><Link href={`/strategies/${encodeURIComponent(target.id)}?tab=run`}>{t("운용 탭 열기", "Open the Run tab")}</Link></Button>
          )}
          {phase.kind === "ready" && enabled.length === 0 && (
            <Button variant="danger" disabled={pending} onClick={() => void remove(phase.schedules)}>
              {pending ? t("삭제 중", "Deleting") : t("삭제", "Delete")}
            </Button>
          )}
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  );
}
