"use client";

import { useState, type FormEvent } from "react";

import { Button, Select } from "@/components/ui";
import { useCopy, useI18n } from "@/design-system/i18n";
import { ExecutionPolicySchema, type ScheduleCreateRequest } from "@/lib/workflow-schemas";

export type ScheduleChoice = Pick<ScheduleCreateRequest, "interval_seconds" | "market_hours_only" | "execution_policy">;

interface ScheduleFormProps {
  initial: ScheduleChoice;
  busy: boolean;
  submitLabel: string;
  onSubmit: (choice: ScheduleChoice) => void;
}

/** How often it checks, when, and what it may do. */
export function ScheduleForm({ initial, busy, submitLabel, onSubmit }: ScheduleFormProps) {
  const t = useCopy();
  const { messages } = useI18n();
  const [interval, setInterval] = useState(initial.interval_seconds);
  const [hoursOnly, setHoursOnly] = useState(initial.market_hours_only);
  const [policy, setPolicy] = useState(initial.execution_policy);
  const choices: [number, string][] = [[60, t("1분", "1 minute")], [300, t("5분", "5 minutes")], [900, t("15분", "15 minutes")], [1800, t("30분", "30 minutes")], [3600, t("1시간", "1 hour")], [86400, t("하루", "1 day")]];
  if (!choices.some(([seconds]) => seconds === interval)) choices.unshift([interval, t(`${interval}초`, `${interval} seconds`)]);
  function submit(event: FormEvent) {
    event.preventDefault();
    onSubmit({ interval_seconds: interval, market_hours_only: hoursOnly, execution_policy: policy });
  }
  return (
    <form onSubmit={submit} className="space-y-2 rounded-md bg-surface-elevated p-3">
      <div className="flex flex-wrap items-end gap-3">
      <label className="flex flex-col gap-1 text-xs text-muted-foreground">{t("확인 주기", "Check every")}
        <Select className="w-32" value={interval} onChange={({ target }) => setInterval(Number(target.value))}>{choices.map(([seconds, label]) => <option key={seconds} value={seconds}>{label}</option>)}</Select>
      </label>
      <label className="flex flex-col gap-1 text-xs text-muted-foreground">{t("시간", "Hours")}
        <Select className="w-40" value={hoursOnly ? "regular" : "always"} onChange={({ target }) => setHoursOnly(target.value === "regular")}>
          <option value="regular">{t("정규장에만", "Market hours only")}</option><option value="always">{t("장외에도 확인", "Outside hours too")}</option>
        </Select>
      </label>
      <label className="flex flex-col gap-1 text-xs text-muted-foreground">{t("일정의 주문 권한", "Permission of the schedule")}
        <Select className="w-44" value={policy} onChange={({ target }) => setPolicy(ExecutionPolicySchema.parse(target.value))}>
          {ExecutionPolicySchema.options.map((option) => <option key={option} value={option}>{messages.autopilot.policies[option]}</option>)}
        </Select>
      </label>
      <Button type="submit" disabled={busy}>{submitLabel}</Button>
      </div>
      <p className="text-xs text-muted-foreground">{t("일봉 규칙도 장중에 여러 번 확인합니다. 오늘 일봉은 아직 끝나지 않아 현재가로 계산하고, 손절도 확인할 때만 볼 수 있기 때문입니다. 주기가 길수록 손절이 늦어집니다.",
        "A rule on daily prices is still checked during the day. Today's bar is not finished, so it uses the current price, and stops are only seen at a check. A longer interval means later stops.")}</p>
    </form>
  );
}
