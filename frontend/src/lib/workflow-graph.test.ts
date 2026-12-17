import { describe, expect, it } from "vitest";

import {
  flowToWorkflowGraph,
  resolveSamples,
  STRATEGY_PRESETS,
  workflowGraphToFlow,
} from "@/lib/workflow-graph";
import { WorkflowGraphSchema } from "@/lib/workflow-schemas";

describe("WorkflowGraph <-> React Flow serialization round-trip (docs/testing.md)", () => {
  it("selects only the requested symbol series and rejects missing or mixed-currency inputs", () => {
    const [korea, apple, pair] = STRATEGY_PRESETS.map((preset) => workflowGraphToFlow(preset.graph).nodes);
    expect(resolveSamples(pair!)).toMatchObject({ currency: "USD", bars: STRATEGY_PRESETS[2]!.sampleBars });
    expect(resolveSamples([...apple!, ...pair!])?.bars).toEqual(STRATEGY_PRESETS[2]!.sampleBars);
    expect(resolveSamples([...korea!, ...apple!])).toBeNull();
    expect(resolveSamples([])).toBeNull();
    expect(resolveSamples([{ ...apple![0]!, data: { ...apple![0]!.data, config: {} } }])).toBeNull();
  });

  it("preserves exact nodes, configs, integer ui_position, and edges across round-trip for every preset", () => {
    for (const preset of STRATEGY_PRESETS) {
      const flow = workflowGraphToFlow(preset.graph);
      const restored = flowToWorkflowGraph(
        {
          id: preset.graph.id,
          name: preset.graph.name,
          description: preset.graph.description,
          execution_policy: preset.graph.execution_policy,
        },
        flow.nodes,
        flow.edges,
      );

      expect(restored).toEqual(preset.graph);
      expect(preset.sampleBars.length).toBeGreaterThanOrEqual(25);
    }
  });

  it("rounds fractional canvas positions to integer UIPosition values", () => {
    const preset = STRATEGY_PRESETS[0]!;
    const flow = workflowGraphToFlow(preset.graph);
    const movedNodes = flow.nodes.map((node, idx) =>
      idx === 0 ? { ...node, position: { x: 142.7, y: 88.2 } } : node,
    );

    const serialized = flowToWorkflowGraph(
      {
        id: preset.graph.id,
        name: preset.graph.name,
        description: preset.graph.description,
        execution_policy: preset.graph.execution_policy,
      },
      movedNodes,
      flow.edges,
    );

    expect(serialized.nodes[0]?.ui_position).toEqual({ x: 143, y: 88 });
    expect(WorkflowGraphSchema.safeParse(serialized).success).toBe(true);
  });
});
