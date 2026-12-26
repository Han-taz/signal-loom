import { z } from "zod";

import type { SignalLoomApiClient } from "@/lib/api";
import { DecimalStringSchema, SymbolSchema, type SymbolId } from "@/lib/schemas";
import { symbolKey } from "@/lib/symbols";
import { readPref } from "@/lib/viewer-prefs";

const PointSchema = z.object({ date: z.string().regex(/^\d{4}-\d{2}-\d{2}$/), price: DecimalStringSchema });
export type ChartPoint = z.infer<typeof PointSchema>;

const DrawingSchema = z.discriminatedUnion("kind", [
  z.object({ kind: z.literal("horizontal"), id: z.string(), price: DecimalStringSchema }),
  z.object({ kind: z.literal("trend"), id: z.string(), from: PointSchema, to: PointSchema }),
]);
export type Drawing = z.infer<typeof DrawingSchema>;

/** Where chart lines live. `save` takes the whole set for a symbol. */
export interface DrawingStore {
  load(symbol: SymbolId): Promise<Drawing[]>;
  save(symbol: SymbolId, drawings: readonly Drawing[]): Promise<void>;
}

const ChartLineSchema = z.object({
  line_id: z.string(),
  symbol: SymbolSchema,
  shape: z.discriminatedUnion("kind", [
    z.object({ kind: z.literal("horizontal"), price: DecimalStringSchema }),
    z.object({ kind: z.literal("trend"), start: PointSchema, end: PointSchema }),
  ]),
}).transform(({ line_id: id, shape }): Drawing => shape.kind === "horizontal" ? { kind: shape.kind, id, price: shape.price } : { kind: shape.kind, id, from: shape.start, to: shape.end });

/** Lines drawn before the server could keep them. */
const localKey = (symbol: SymbolId) => `chart.lines.${symbolKey(symbol)}`;
export const newLineId = () => `line-${Array.from(crypto.getRandomValues(new Uint8Array(8)), (byte) => byte.toString(16).padStart(2, "0")).join("")}`;

/** Keeps lines on the server and sends only what changed. Saves of one symbol run one after another. */
export function serverDrawingStore(client: SignalLoomApiClient): DrawingStore {
  /** What the server is known to hold, by symbol and line. */
  const stored = new Map<string, Map<string, string>>();
  const queue = new Map<string, Promise<void>>();

  const put = (symbol: SymbolId, drawing: Drawing) => client.request(`/api/v1/chart-lines/${encodeURIComponent(drawing.id)}`, ChartLineSchema, {
    method: "PUT",
    body: JSON.stringify({ symbol, shape: drawing.kind === "horizontal" ? { kind: drawing.kind, price: drawing.price } : { kind: drawing.kind, start: drawing.from, end: drawing.to } }),
  });
  const remove = (id: string) => client.request(`/api/v1/chart-lines/${encodeURIComponent(id)}`, z.null(), { method: "DELETE" }).catch((error: unknown) => {
    // Already gone is what the user asked for.
    if (!(error instanceof Error && "status" in error && error.status === 404)) throw error;
  });

  async function sync(symbol: SymbolId, drawings: readonly Drawing[]) {
    const key = symbolKey(symbol);
    const known = stored.get(key) ?? new Map<string, string>();
    stored.set(key, known);
    for (const drawing of drawings) {
      const content = JSON.stringify(drawing);
      if (known.get(drawing.id) === content) continue;
      await put(symbol, drawing);
      known.set(drawing.id, content);
    }
    const kept = new Set(drawings.map(({ id }) => id));
    for (const id of [...known.keys()]) {
      if (kept.has(id)) continue;
      await remove(id);
      known.delete(id);
    }
  }
  function save(symbol: SymbolId, drawings: readonly Drawing[]): Promise<void> {
    const key = symbolKey(symbol);
    const next = (queue.get(key) ?? Promise.resolve()).catch(() => undefined).then(() => sync(symbol, drawings));
    queue.set(key, next);
    return next;
  }

  return {
    save,
    async load(symbol) {
      const key = symbolKey(symbol);
      await queue.get(key)?.catch(() => undefined);
      const found = await client.request(`/api/v1/chart-lines?symbol=${encodeURIComponent(key)}`, z.array(ChartLineSchema));
      stored.set(key, new Map(found.map((drawing) => [drawing.id, JSON.stringify(drawing)])));
      const local = readPref(localKey(symbol), z.array(DrawingSchema)) ?? [];
      if (local.length === 0) return found;
      const all = [...found, ...local.filter(({ id }) => !found.some((line) => line.id === id))];
      await save(symbol, all);
      window.localStorage.removeItem(`signalloom.${localKey(symbol)}`);
      return all;
    },
  };
}
