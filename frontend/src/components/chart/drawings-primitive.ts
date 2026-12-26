import type {
  IPrimitivePaneRenderer, IPrimitivePaneView, ISeriesPrimitive, Logical, PrimitiveHoveredItem,
  SeriesAttachedParameter, Time,
} from "lightweight-charts";

import type { ChartPoint, Drawing } from "@/components/chart/drawing-store";

type DrawTarget = Parameters<IPrimitivePaneRenderer["draw"]>[0];
export type DrawingPart = "line" | "from" | "to";
export interface DrawingHit { id: string; part: DrawingPart }

interface Segment { id: string; x1: number; y1: number; x2: number; y2: number; handles: boolean }

export const DRAWING_PREFIX = "line:";
const HIT_PX = 6;

function distanceToSegment(x: number, y: number, { x1, y1, x2, y2 }: Segment): number {
  const dx = x2 - x1;
  const dy = y2 - y1;
  const length = dx * dx + dy * dy;
  const share = length === 0 ? 0 : Math.max(0, Math.min(1, ((x - x1) * dx + (y - y1) * dy) / length));
  return Math.hypot(x - (x1 + share * dx), y - (y1 + share * dy));
}

/** Position of a date on the bar axis. Dates outside the loaded bars are placed by trading days. */
export function dateToLogical(dates: readonly string[], date: string): number | null {
  const first = dates[0];
  const last = dates.at(-1);
  if (first === undefined || last === undefined) return null;
  const tradingDays = (from: string, to: string) => ((Date.parse(to) - Date.parse(from)) / 86_400_000) * (5 / 7);
  if (date < first) return -tradingDays(date, first);
  if (date > last) return dates.length - 1 + tradingDays(last, date);
  let low = 0;
  let high = dates.length - 1;
  while (low < high) {
    const middle = (low + high) >> 1;
    if (dates[middle]! < date) low = middle + 1;
    else high = middle;
  }
  return low;
}

/** Draws horizontal lines and trendlines on the price series and answers what is under the pointer. */
export class DrawingsPrimitive implements ISeriesPrimitive<Time> {
  private attachment: SeriesAttachedParameter<Time> | null = null;
  private drawings: readonly Drawing[] = [];
  private dates: readonly string[] = [];
  private selected: string | null = null;
  private color = "";

  attached(attachment: SeriesAttachedParameter<Time>): void {
    this.attachment = attachment;
  }

  detached(): void {
    this.attachment = null;
  }

  update(next: { drawings?: readonly Drawing[]; dates?: readonly string[]; selected?: string | null; color?: string }): void {
    this.drawings = next.drawings ?? this.drawings;
    this.dates = next.dates ?? this.dates;
    this.color = next.color ?? this.color;
    if (next.selected !== undefined) this.selected = next.selected;
    this.attachment?.requestUpdate();
  }

  paneViews(): readonly IPrimitivePaneView[] {
    return [{ zOrder: () => "top", renderer: () => ({ draw: (target) => this.draw(target) }) }];
  }

  hitTest(x: number, y: number): PrimitiveHoveredItem | null {
    const hit = this.hit(x, y);
    return hit && {
      externalId: `${DRAWING_PREFIX}${hit.id}`, zOrder: "top",
      cursorStyle: hit.part === "line" && this.kindOf(hit.id) === "horizontal" ? "ns-resize" : hit.part === "line" ? "pointer" : "move",
    };
  }

  hit(x: number, y: number): DrawingHit | null {
    for (const segment of this.segments().reverse()) {
      if (segment.handles) {
        if (Math.hypot(x - segment.x1, y - segment.y1) <= HIT_PX + 2) return { id: segment.id, part: "from" };
        if (Math.hypot(x - segment.x2, y - segment.y2) <= HIT_PX + 2) return { id: segment.id, part: "to" };
      }
      if (distanceToSegment(x, y, segment) <= HIT_PX) return { id: segment.id, part: "line" };
    }
    return null;
  }

  private kindOf(id: string): Drawing["kind"] | undefined {
    return this.drawings.find((drawing) => drawing.id === id)?.kind;
  }

  private point({ date, price }: ChartPoint): { x: number; y: number } | null {
    const { attachment } = this;
    const logical = dateToLogical(this.dates, date);
    if (!attachment || logical === null) return null;
    const x = attachment.chart.timeScale().logicalToCoordinate(logical as Logical);
    const y = attachment.series.priceToCoordinate(Number(price));
    return x === null || y === null ? null : { x, y };
  }

  private segments(): Segment[] {
    const { attachment } = this;
    if (!attachment) return [];
    return this.drawings.flatMap((drawing): Segment[] => {
      if (drawing.kind === "horizontal") {
        const y = attachment.series.priceToCoordinate(Number(drawing.price));
        return y === null ? [] : [{ id: drawing.id, x1: 0, y1: y, x2: attachment.chart.timeScale().width(), y2: y, handles: false }];
      }
      const from = this.point(drawing.from);
      const to = this.point(drawing.to);
      return from && to ? [{ id: drawing.id, x1: from.x, y1: from.y, x2: to.x, y2: to.y, handles: true }] : [];
    });
  }

  private draw(target: DrawTarget): void {
    target.useBitmapCoordinateSpace(({ context, horizontalPixelRatio: h, verticalPixelRatio: v }) => {
      for (const segment of this.segments()) {
        const selected = segment.id === this.selected;
        context.lineWidth = (selected ? 2 : 1.25) * v;
        context.strokeStyle = this.color;
        context.beginPath();
        context.moveTo(segment.x1 * h, segment.y1 * v);
        context.lineTo(segment.x2 * h, segment.y2 * v);
        context.stroke();
        if (!segment.handles || !selected) continue;
        context.fillStyle = this.color;
        for (const [x, y] of [[segment.x1, segment.y1], [segment.x2, segment.y2]] as const) {
          context.beginPath();
          context.arc(x * h, y * v, 4 * v, 0, 2 * Math.PI);
          context.fill();
        }
      }
    });
  }
}
