"use client";

import { SECONDS_PER_SYMBOL, type useBackfill } from "@/components/validation/use-backfill";
import { Alert, Button } from "@/components/ui";
import { useCopy } from "@/design-system/i18n";
import type { SymbolId } from "@/lib/schemas";

interface HistoryLoaderProps {
  /** Symbols whose prices are missing. */
  symbols: readonly SymbolId[];
  /** Whether some of them are not traded: a rank is also compared with a market fund. */
  hasFund: boolean;
  backfill: ReturnType<typeof useBackfill>;
}

/** Offers the ten-year download with an estimate before it starts, then its progress. */
export function HistoryLoader({ symbols, hasFund, backfill: { view, start, cancel } }: HistoryLoaderProps) {
  const t = useCopy();
  const time = (seconds: number) => seconds < 90 ? t(`약 ${seconds}초`, `about ${seconds} seconds`) : t(`약 ${Math.ceil(seconds / 60)}분`, `about ${Math.ceil(seconds / 60)} minutes`);
  if (view.kind === "active") {
    const { job } = view;
    return (
      <div className="space-y-1.5" role="status">
        <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-sm">
          <span className="font-medium">{t("10년 시세를 불러오는 중", "Loading ten years of prices")}</span>
          {job && <span className="sl-tabular text-xs text-muted-foreground">{t("요청", "requests")} {job.done_requests}/{job.total_requests}{job.eta_seconds !== null && ` · ${time(job.eta_seconds)}`}</span>}
          {job && <Button size="sm" variant="outline" className="ml-auto" onClick={() => void cancel(job.job_id)}>{t("취소", "Cancel")}</Button>}
        </div>
        <progress className="sl-progress" max={job?.total_requests || 1} value={job ? job.done_requests : undefined} aria-label={t("시세 불러오기 진행률", "Download progress")} />
        <p className="text-xs text-muted-foreground">{job?.paused
          ? t("정규장 시간에는 멈춰 있다가 장이 끝나면 이어서 불러옵니다.", "Paused during market hours. It continues after the close.")
          : t("끝나면 검증을 이어서 시작합니다. 화면을 떠나도 계속됩니다.", "The test starts when this is done. It goes on if you leave.")}</p>
      </div>
    );
  }
  return (
    <div className="space-y-2">
      {symbols.length > 0 && (
        <p className="text-sm">
          {t(`10년 시세가 다 저장되지 않은 종목 ${symbols.length}개`, `${symbols.length} symbol(s) without ten years of stored prices`)}: <span className="sl-tabular">{symbols.map(({ ticker }) => ticker).join(", ")}</span>
        </p>
      )}
      {hasFund && <p className="text-xs text-muted-foreground">{t("전략에 없는 종목은 비교용 시장 ETF입니다. 후보 종목을 결과를 알고 골랐는지 확인할 때 쓰고, 사지는 않습니다.", "A symbol that is not in the strategy is a market fund. It shows whether the candidates were picked with hindsight, and is never bought.")}</p>}
      {view.kind === "failed" && <Alert role="alert" tone="error">{t("시세를 불러오지 못했습니다", "Could not load the prices")}: {view.message}</Alert>}
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
        <Button onClick={() => void start(symbols)} disabled={symbols.length === 0}>{t("10년 시세 불러오기", "Load ten years of prices")}</Button>
        <span className="text-xs text-muted-foreground">{time(symbols.length * SECONDS_PER_SYMBOL)}. {t("정규장 시간에는 멈춥니다.", "Paused during market hours.")}</span>
      </div>
    </div>
  );
}
