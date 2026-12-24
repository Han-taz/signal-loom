import { act, renderHook } from "@testing-library/react";
import { NodeChangeset } from "@xyflow/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

import { useWorkflowEditor } from "@/components/studio/use-workflow-editor";
import { updateConfig } from "@/lib/workflow-editor";
import { STRATEGY_PRESETS, type StrategyFlowNode } from "@/lib/workflow-graph";

const graph = STRATEGY_PRESETS[0]!.graph;

beforeEach(() => void vi.useFakeTimers());
afterEach(() => void vi.useRealTimers());

function setup() {
  const { result } = renderHook(() => useWorkflowEditor(graph));
  const period = () => result.current.doc.nodes.find(({ id }) => id === "fast_sma")!.data.config.period;
  const x = () => result.current.doc.nodes.find(({ id }) => id === "data")!.position.x;
  const setPeriod = (value: number, tag?: string) =>
    act(() => result.current.edit((doc) => updateConfig(doc, "fast_sma", { period: value }), { tag }));
  const move = (to: number, dragging: boolean) => act(() => result.current.onNodesChange(
    new NodeChangeset<StrategyFlowNode>([{ id: "data", type: "position", position: { x: to, y: 120 }, dragging }]),
  ));
  return { result, period, x, setPeriod, move };
}

it("undoes and redoes edits in order, and a new edit discards the redo branch", () => {
  const { result, period, setPeriod } = setup();
  expect(result.current.canUndo).toBe(false);
  setPeriod(3);
  setPeriod(4);
  act(() => result.current.undo());
  expect(period()).toBe(3);
  act(() => result.current.redo());
  expect(period()).toBe(4);
  act(() => result.current.undo());
  setPeriod(9);
  expect(result.current.canRedo).toBe(false);
  act(() => result.current.undo());
  act(() => result.current.undo());
  expect(period()).toBe(2);
  expect(result.current.canUndo).toBe(false);
});

it("treats a run of keystrokes as one step and a pause as a new one", () => {
  const { result, period, setPeriod } = setup();
  setPeriod(1, "period");
  setPeriod(12, "period");
  vi.advanceTimersByTime(5_000);
  setPeriod(123, "period");
  act(() => result.current.undo());
  expect(period()).toBe(12);
  act(() => result.current.undo());
  expect(period()).toBe(2);
});

it("undoes a whole drag at once, separately from the next one", () => {
  const { result, x, move } = setup();
  move(50, true);
  vi.advanceTimersByTime(5_000);
  move(90, true);
  move(90, false);
  move(120, true);
  move(120, false);
  act(() => result.current.undo());
  expect(x()).toBe(90);
  act(() => result.current.undo());
  expect(x()).toBe(40);
  expect(result.current.canUndo).toBe(false);
});

it("does not record selecting, measuring or an edit that changes nothing", () => {
  const { result, setPeriod } = setup();
  act(() => result.current.selectNode("sizer"));
  act(() => result.current.onNodesChange(new NodeChangeset<StrategyFlowNode>([
    { id: "data", type: "dimensions", dimensions: { width: 220, height: 90 } },
    { id: "data", type: "select", selected: true },
  ])));
  expect(result.current.selectedId).toBe("data");
  setPeriod(2);
  expect(result.current.canUndo).toBe(false);
});

it("brings the previous strategy back after another one replaced it", () => {
  const { result } = setup();
  act(() => result.current.replace(STRATEGY_PRESETS[1]!.graph));
  expect(result.current.doc.meta.id).toBe("us-aapl-momentum");
  act(() => result.current.undo());
  expect(result.current.doc.meta).toMatchObject({ id: graph.id, name: graph.name });
  expect(result.current.doc.nodes.map(({ id }) => id)).toEqual(graph.nodes.map(({ id }) => id));
});
