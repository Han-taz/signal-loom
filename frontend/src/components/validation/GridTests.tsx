"use client";

import { useCallback, useState, type FormEvent } from "react";

import { useTrading } from "@/components/frame/trading";
import { JobProgress } from "@/components/validation/JobProgress";
import { ParameterMap, useSettingName } from "@/components/validation/ParameterMap";
import { TrustItem } from "@/components/validation/TrustTests";
import { useQuantJob } from "@/components/validation/use-quant-job";
import { WalkForwardChart } from "@/components/validation/WalkForwardChart";
import { Alert, Button, Input, Select } from "@/components/ui";
import { useCopy } from "@/design-system/i18n";
import { listTunable, type AxisRequest, type QuantCheck, type TunableParameter } from "@/lib/quant";
import { checkTitle, failureText, fieldValue } from "@/lib/quant-text";
import { shiftDecimal } from "@/lib/format";
import { and, object } from "@/lib/rule-text";
import { DecimalStringSchema } from "@/lib/schemas";
import { resourceData, usePolledResource } from "@/lib/trading/resource";
import type { WorkflowGraph } from "@/lib/workflow-schemas";

interface GridTestsProps {
  workflowId: string;
  /** The saved rule. A map of unsaved edits would not belong to the verdict. */
  graph: WorkflowGraph;
  sensitivity: QuantCheck | undefined;
  /** Last day of prices behind the verdict. */
  lastDay: string;
  mapJobId: string | null;
  walkJobId: string | null;
  /** Reads the verdict again, because a finished map completes it. */
  onMapped: () => void;
}

const isPercent = (field: string) => /_pct$|drift_threshold/.test(field);

/** The two tests that run many versions of the rule. They wait for a press, and can be cancelled. */
export function GridTests({ workflowId, graph, sensitivity, lastDay, mapJobId, walkJobId, onMapped }: GridTestsProps) {
  const { client } = useTrading();
  const t = useCopy();
  const load = useCallback((signal: AbortSignal) => listTunable(client, graph, signal), [client, graph]);
  const { resource, refresh } = usePolledResource(load, 0);
  const parameters = resourceData(resource);
  const map = useQuantJob(client, mapJobId, onMapped);
  const walk = useQuantJob(client, walkJobId);
  const [error, setError] = useState<{ kind: "map" | "walk"; message: string } | null>(null);

  async function run(kind: "map" | "walk", request: GridRequest) {
    setError(null);
    try {
      if (kind === "map") await map.start({ kind: "parameter_plane", workflow_id: workflowId, settings: {}, axes: request.axes });
      else await walk.start({ kind: "walk_forward", workflow_id: workflowId, settings: {}, axes: request.axes, train_years: request.trainYears, test_years: request.testYears });
    } catch (failure) {
      setError({ kind, message: failureText(failure, t) });
    }
  }

  const plane = map.view.kind === "done" && map.view.job.result?.kind === "parameter_plane" ? map.view.job.result : null;
  const walked = walk.view.kind === "done" && walk.view.job.result?.kind === "walk_forward" ? walk.view.job.result : null;
  const older = (day: string) => day !== lastDay && <p className="text-xs text-warning-text">{t(`${day}까지의 시세로 만든 결과입니다. 판정은 ${lastDay}까지 보았으니 다시 실행하세요.`, `This used prices up to ${day}. The verdict goes to ${lastDay}, so run it again.`)}</p>;
  const none = parameters?.length === 0;
  const nothing = <p className="text-sm text-muted-foreground">{t("바꿔 볼 숫자 값이 없는 규칙입니다.", "This rule has no number to vary.")}</p>;
  const unread = resource.kind === "error" && <Alert role="alert" tone="error">{t("바꿀 수 있는 값을 읽지 못했습니다", "Could not read the settings")}: {resource.error} <button type="button" className="underline" onClick={() => void refresh()}>{t("다시 시도", "Retry")}</button></Alert>;
  return (
    <>
      <TrustItem id="map" title={checkTitle("sensitivity", t)} status={sensitivity?.status} question={t("값을 조금 바꿔도 여전히 벌까?", "Does it still work when the settings change a little?")}
        method={t("규칙의 숫자를 바꿔 가며 처음부터 다시 거래시킵니다. 이웃한 값들의 가운데 샤프가 지금 값의 70% 이상이면 통과입니다. 지금 값 하나만 튀어나와 있으면 과거에 맞춰진 값입니다.", "It trades again from the start with other numbers in the rule. It passes when the middle Sharpe ratio of the neighbours is at least 70% of this one. A lone peak is a setting fitted to the past.")}>
        {none ? nothing : <>
          {unread}
          <JobProgress view={map.view} name={t("값 민감도 지도", "Sensitivity map")} onCancel={map.cancel} />
          {plane && <ParameterMap plane={plane} graph={graph} />}
          {plane && older(plane.assumptions.last_day)}
          {error?.kind === "map" && <Alert role="alert" tone="error">{error.message}</Alert>}
          {parameters && <GridForm parameters={parameters} graph={graph} kind="map" busy={map.view.kind === "active" || map.view.kind === "starting"} again={plane !== null} onRun={(request) => void run("map", request)} />}
        </>}
      </TrustItem>
      <TrustItem id="walk" title={t("구간을 옮겨 가며 시험", "Rolling test")} status={walked && walked.test.verdict !== "unknown" ? walked.test.verdict : walked ? "unknown" : "not_run"}
        question={t("그때그때 과거만 보고 값을 골랐어도 다음 해에 벌었을까?", "Would settings chosen on the past alone have worked the year after?")}
        method={t("앞의 몇 해로 가장 좋은 값을 고르고, 바로 다음 해를 그 값으로 거래합니다. 이것을 한 해씩 옮겨 되풀이합니다. 판정에는 들어가지 않습니다.", "It picks the best settings on a few years and trades the next year with them, then moves on and repeats. It is not part of the verdict.")}>
        {none ? nothing : <>
          <JobProgress view={walk.view} name={t("구간별 시험", "Rolling test")} onCancel={walk.cancel} />
          {walked && <WalkForwardChart result={walked} graph={graph} />}
          {walked && older(walked.assumptions.last_day)}
          {error?.kind === "walk" && <Alert role="alert" tone="error">{error.message}</Alert>}
          {parameters && <GridForm parameters={parameters} graph={graph} kind="walk" busy={walk.view.kind === "active" || walk.view.kind === "starting"} again={walked !== null} onRun={(request) => void run("walk", request)} />}
        </>}
      </TrustItem>
    </>
  );
}

interface GridRequest { axes: AxisRequest[]; trainYears: number; testYears: number }
const keyOf = ({ node_id, field }: TunableParameter) => `${node_id}.${field}`;

function GridForm({ parameters, graph, kind, busy, again, onRun }: {
  parameters: readonly TunableParameter[]; graph: WorkflowGraph; kind: "map" | "walk"; busy: boolean; again: boolean; onRun: (request: GridRequest) => void;
}) {
  const t = useCopy();
  const asText = (parameter: TunableParameter | undefined) => parameter?.suggested.map((raw) => fieldValue(parameter.field, raw).replace("%", "")).join(", ") ?? "";
  const nameOf = useSettingName(graph);
  const [first, second] = parameters.slice(0, 2).map(nameOf);
  const varied = first === undefined ? "" : second === undefined ? t(`${first}${object(first)} 20%, 40%씩 바꿉니다.`, `${first} changes by 20% and 40%.`)
    : t(`${first}${and(first)} ${second}${object(second)} 20%, 40%씩 바꿉니다.`, `${first} and ${second} change by 20% and 40%.`);
  const [open, setOpen] = useState(false);
  const [picked, setPicked] = useState<{ key: string; values: string }[]>(() => parameters.slice(0, 2).map((parameter) => ({ key: keyOf(parameter), values: asText(parameter) })));
  const [trainYears, setTrainYears] = useState(3);
  const [testYears, setTestYears] = useState(1);
  const [error, setError] = useState<string | null>(null);

  function submit(event: FormEvent) {
    event.preventDefault();
    if (!open) return onRun({ axes: [], trainYears, testYears });
    const axes: AxisRequest[] = [];
    for (const { key, values } of picked) {
      const parameter = parameters.find((item) => keyOf(item) === key);
      if (!parameter) continue;
      const numbers = [...new Set(values.split(",").map((part) => part.trim()).filter(Boolean))];
      if (numbers.length < 2 || numbers.length > 15 || numbers.some((raw) => !DecimalStringSchema.safeParse(raw).success)) {
        return setError(t("값은 쉼표로 나눠 2개에서 15개까지 숫자로 적으세요.", "Write 2 to 15 numbers separated by commas."));
      }
      axes.push({ node_id: parameter.node_id, field: parameter.field, values: isPercent(parameter.field) ? numbers.map((raw) => shiftDecimal(raw, -2)) : numbers });
    }
    if (axes.length === 2 && axes[0]?.node_id === axes[1]?.node_id && axes[0]?.field === axes[1]?.field) return setError(t("서로 다른 두 값을 고르세요.", "Choose two different settings."));
    setError(null);
    onRun({ axes, trainYears, testYears });
  }
  const pick = (index: number, key: string) => setPicked((current) => {
    const next = [...current];
    if (!key) next.splice(index, 1);
    else next[index] = { key, values: asText(parameters.find((item) => keyOf(item) === key)) };
    return next;
  });
  return (
    <form onSubmit={submit} className="space-y-2">
      {open && (
        <div className="space-y-2 rounded-md bg-surface-elevated p-2">
          {[0, 1].map((index) => (index === 0 || (picked.length > 0 && parameters.length > 1)) && (
            <div key={index} className="grid grid-cols-2 gap-2">
              <label className="space-y-1 text-xs text-muted-foreground">{index === 0 ? t("바꿀 값", "Setting") : t("함께 바꿀 값", "Second setting")}
                <Select value={picked[index]?.key ?? ""} onChange={({ target }) => pick(index, target.value)}>
                  {index === 1 && <option value="">{t("없음", "None")}</option>}
                  {parameters.map((parameter) => <option key={keyOf(parameter)} value={keyOf(parameter)}>{nameOf(parameter)}</option>)}
                </Select>
              </label>
              {picked[index] && <label className="space-y-1 text-xs text-muted-foreground">{t("시험할 값", "Values")}{isPercent(picked[index].key) ? " (%)" : ""}
                <Input value={picked[index].values} onChange={({ target }) => setPicked((current) => current.map((item, at) => at === index ? { ...item, values: target.value } : item))} />
              </label>}
            </div>
          ))}
          {kind === "walk" && (
            <div className="grid grid-cols-2 gap-2">
              <label className="space-y-1 text-xs text-muted-foreground">{t("값을 고르는 기간", "Years to choose on")}
                <Select value={trainYears} onChange={({ target }) => setTrainYears(Number(target.value))}>{[1, 2, 3, 4, 5, 6, 7].map((years) => <option key={years} value={years}>{t(`${years}년`, `${years}y`)}</option>)}</Select>
              </label>
              <label className="space-y-1 text-xs text-muted-foreground">{t("시험하는 기간", "Years to test")}
                <Select value={testYears} onChange={({ target }) => setTestYears(Number(target.value))}>{[1, 2, 3].map((years) => <option key={years} value={years}>{t(`${years}년`, `${years}y`)}</option>)}</Select>
              </label>
            </div>
          )}
          {error && <Alert role="alert" tone="error">{error}</Alert>}
        </div>
      )}
      <div className="flex flex-wrap items-center gap-2">
        <Button type="submit" size="sm" variant="outline" disabled={busy}>{again ? t("다시 실행", "Run again") : kind === "map" ? t("지도 만들기", "Make the map") : t("시험 시작", "Start the test")}</Button>
        <Button type="button" size="sm" variant="ghost" aria-expanded={open} onClick={() => setOpen((current) => !current)}>{open ? t("자동으로 고르기", "Choose automatically") : t("값 직접 고르기", "Choose the values")}</Button>
        {!open && !again && <span className="text-xs text-muted-foreground">{varied}</span>}
      </div>
    </form>
  );
}
