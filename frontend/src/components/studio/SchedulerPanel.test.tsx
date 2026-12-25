import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, it, vi } from "vitest";

import { SchedulerPanel } from "@/components/studio/SchedulerPanel";
import { I18nProvider } from "@/design-system/i18n";
import { ApiRequestError } from "@/lib/api";
import type { StrategySchedule } from "@/lib/workflow-schemas";

afterEach(cleanup);

const SCHEDULE: StrategySchedule = {
  schedule_id: "loop-1", workflow_id: "wf", name: "Loop", enabled: false, interval_seconds: 300,
  market_hours_only: true, execution_policy: "DRY_RUN", last_run_at_utc: null, last_status: null,
  last_error: null, created_at_utc: "2026-12-15T12:00:00Z", updated_at_utc: "2026-12-15T12:00:00Z",
};

function renderPanel(fail = false) {
  const act = vi.fn(async () => {
    if (fail) throw new ApiRequestError(503, "unavailable", "server busy");
  });
  render(
    <I18nProvider>
      <SchedulerPanel blocked={false} savedWorkflows={[]} schedules={[SCHEDULE]} onCreateSchedule={vi.fn()}
        onRunNow={vi.fn()} onToggleSchedule={act} onDeleteSchedule={act} />
    </I18nProvider>,
  );
  return act;
}

it("deletes a schedule only after a second, explicit click", async () => {
  const user = userEvent.setup();
  const remove = renderPanel();
  await user.click(screen.getByRole("button", { name: "삭제 loop-1" }));
  expect(remove).not.toHaveBeenCalled();
  await user.click(screen.getByRole("button", { name: "취소" }));
  await user.click(screen.getByRole("button", { name: "삭제 loop-1" }));
  expect(remove).not.toHaveBeenCalled();
  await user.click(screen.getByRole("button", { name: "삭제 확인" }));
  expect(remove).toHaveBeenCalledExactlyOnceWith("loop-1");
});

it("shows why enabling or deleting a schedule failed", async () => {
  const user = userEvent.setup();
  renderPanel(true);
  await user.click(screen.getByRole("button", { name: "켜기" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("server busy");
  await user.click(screen.getByRole("button", { name: "삭제 loop-1" }));
  expect(screen.queryByRole("alert")).toBeNull();
  await user.click(screen.getByRole("button", { name: "삭제 확인" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("server busy");
});
