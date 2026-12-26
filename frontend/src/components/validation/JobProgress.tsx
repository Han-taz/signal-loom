"use client";

import { useState } from "react";

import type { JobView } from "@/components/validation/use-quant-job";
import { Alert, Button } from "@/components/ui";
import { useCopy } from "@/design-system/i18n";
import { describeFailure } from "@/lib/plain-error";

interface JobProgressProps {
  view: JobView;
  /** What is running, such as "검증". */
  name: string;
  onCancel: (jobId: string) => Promise<void>;
}

/** Progress of a server job with a cancel button, or why the last one ended without a result. */
export function JobProgress({ view, name, onCancel }: JobProgressProps) {
  const t = useCopy();
  const [cancelling, setCancelling] = useState(false);
  const [error, setError] = useState<string | null>(null);

  if (view.kind === "ended") {
    const { state, error: reason } = view.job;
    return state === "cancelled" ? <p role="status" className="text-xs text-muted-foreground">{t(`${name} 작업을 취소했습니다.`, `${name} was cancelled.`)}</p> : (
      <Alert role="alert" tone="error">
        {state === "interrupted" ? t(`서버가 다시 시작되어 ${name} 작업이 끊겼습니다. 다시 실행하세요.`, `The server restarted and stopped the ${name} run. Run it again.`)
          : t(`${name} 작업이 실패했습니다`, `The ${name} run failed`)}{state === "failed" && reason ? `: ${reason}` : ""}
      </Alert>
    );
  }
  if (view.kind !== "active" && view.kind !== "starting") return null;

  const job = view.kind === "active" ? view.job : null;
  const percent = job && job.total > 0 ? Math.round((job.done / job.total) * 100) : 0;
  const waiting = job?.state !== "running";
  async function cancel(jobId: string) {
    setCancelling(true);
    setError(null);
    try {
      await onCancel(jobId);
    } catch (failure) {
      setError(describeFailure(failure));
    } finally {
      setCancelling(false);
    }
  }
  return (
    <div className="space-y-1.5" role="status">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-sm">
        <span className="font-medium">{waiting ? t(`${name} 순서를 기다리는 중`, `${name} is waiting its turn`) : t(`${name} 중`, `${name} is running`)}</span>
        {job && <span className="sl-tabular text-xs text-muted-foreground">{job.done}/{job.total}
          {job.eta_seconds !== null && job.eta_seconds > 0 && ` · ${t(`약 ${job.eta_seconds}초 남음`, `about ${job.eta_seconds}s left`)}`}</span>}
        <span className="text-xs text-muted-foreground">{t("화면을 떠나도 계속됩니다.", "It goes on if you leave this screen.")}</span>
        {job && <Button size="sm" variant="outline" className="ml-auto" disabled={cancelling} onClick={() => void cancel(job.job_id)}>{cancelling ? t("취소하는 중", "Cancelling") : t("취소", "Cancel")}</Button>}
      </div>
      <progress className="sl-progress" max={100} value={waiting ? undefined : percent} aria-label={t(`${name} 진행률`, `${name} progress`)} />
      {view.kind === "active" && view.lost && <p className="text-xs text-warning-text">{t("진행 상황을 읽지 못했습니다. 다시 확인하고 있습니다.", "Could not read the progress. Trying again.")} ({view.lost})</p>}
      {error && <Alert role="alert" tone="error">{t("취소하지 못했습니다", "Could not cancel")}: {error}</Alert>}
    </div>
  );
}
