"use client";

import { SegmentedControl, SegmentedControlItem } from "@astryxdesign/core/SegmentedControl";
import { useId, useState } from "react";
import { useI18n } from "@/design-system/i18n";
import { parseScaled } from "@/lib/format";
import type { Currency } from "@/lib/schemas";
import type { EquityPoint, SimulatedFill } from "@/lib/workflow-schemas";

interface EquityCurveChartProps {
  points: readonly EquityPoint[];
  currency: Currency;
  fills?: readonly SimulatedFill[];
}

function project(values: string[], inverted: boolean) {
  const decimals = values.map(parseScaled);
  const scale = decimals.reduce((largest, item) => Math.max(largest, item.scale), 0);
  const units = decimals.map(({ value, scale: digits }) => value * 10n ** BigInt(scale - digits));
  const min = units.reduce((lowest, value, index) => value < units[lowest]! ? index : lowest, 0);
  const max = units.reduce((highest, value, index) => value > units[highest]! ? index : highest, 0);
  const span = units[max]! - units[min]!;
  const heights = units.map((value) => {
    if (!span) return 105;
    const offset = inverted ? value - units[min]! : units[max]! - value;
    return 20 + Number((offset * 17000n) / span) / 100;
  });
  return { min, max, heights, gain: units[units.length - 1]! >= units[0]! };
}

export function EquityCurveChart({ points, currency, fills = [] }: EquityCurveChartProps) {
  const { messages: { workspace, studio, orderSide } } = useI18n();
  const [view, setView] = useState("equity");
  const [cursor, setCursor] = useState<number | null>(null);
  const gradientId = useId();
  if (!points.length) return null;

  const drawdown = view === "drawdown";
  const values = points.map((point) => drawdown
    ? currency === "KRW" ? point.drawdown_krw_pct : point.drawdown_usd_pct
    : currency === "KRW" ? point.equity_krw : point.equity_usd);
  const { min, max, heights, gain } = project(values, drawdown);
  const color = drawdown || !gain ? "var(--sl-loss)" : "var(--sl-profit)";
  const display = (index: number) => {
    const [whole, fraction] = values[index]!.split(".");
    const grouped = whole!.replace(/\B(?=(\d{3})+(?!\d))/g, ",");
    return `${grouped}${fraction ? `.${fraction}` : ""}${drawdown ? "%" : ` ${currency}`}`;
  };
  const times = points.map(({ timestamp_utc }) => Date.parse(timestamp_utc));
  const first = times[0]!;
  const duration = times[times.length - 1]! - first;
  const horizontal = (time: number) => duration ? 12 + (time - first) * 736 / duration : 380;
  const positions = times.map(horizontal);
  const coordinates = positions.map((left, index) => `${left},${heights[index]}`).join(" ");
  const active = cursor !== null && points[cursor] ? cursor : null;

  return (
    <section className="sl-tabular space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <SegmentedControl size="sm" label={studio.equityCurveTitle} value={view} onChange={setView}>
          <SegmentedControlItem value="equity" label={workspace.equity} />
          <SegmentedControlItem value="drawdown" label={workspace.drawdown} />
        </SegmentedControl>
        <div className="flex flex-wrap gap-4 text-xs text-muted-foreground">
          <span data-testid="curve-min">{workspace.min} · {display(min)}</span>
          <span data-testid="curve-max">{workspace.max} · {display(max)}</span>
        </div>
      </div>
      <div className="sl-sparkline-box relative p-2">
        <svg role="img" viewBox="0 0 760 210" preserveAspectRatio="none" className="h-56 w-full"
          aria-label={drawdown ? workspace.drawdown : studio.equityCurveTitle} onMouseLeave={() => setCursor(null)}>
          <defs>
            <linearGradient id={gradientId} x1="0" y1="0" x2="0" y2="1">
              <stop offset="0%" stopColor={color} stopOpacity="0.24" />
              <stop offset="100%" stopColor={color} stopOpacity="0.01" />
            </linearGradient>
          </defs>
          {[20, 105, 190].map((top) => (
            <line key={top} x1="12" x2="748" y1={top} y2={top} stroke="var(--sl-border)" strokeDasharray="4 4" />
          ))}
          {positions.length > 1 && (
            <polygon
              points={`${positions[0]},196 ${coordinates} ${positions[positions.length - 1]},196`}
              fill={`url(#${gradientId})`}
            />
          )}
          <polyline fill="none" stroke={color} strokeWidth="2.6" strokeLinecap="round" strokeLinejoin="round" points={coordinates} />
          {positions.map((left, index) => {
            const start = index ? (positions[index - 1]! + left) / 2 : 0;
            const end = index === positions.length - 1 ? 760 : (left + positions[index + 1]!) / 2;
            return (
              <g key={index}>
                {index === active && <line x1={left} x2={left} y1="10" y2="200" stroke="var(--sl-border-strong)" strokeDasharray="3 3" />}
                {index === active && <circle cx={left} cy={heights[index]} r={9} fill={color} fillOpacity="0.2" />}
                <circle cx={left} cy={heights[index]} r={index === active ? 5 : 2} fill={color} />
                <rect x={start} width={end - start} height="210" fill="transparent" tabIndex={0}
                  aria-label={`${points[index]!.timestamp_utc} ${display(index)}`} data-testid={`curve-point-${index}`}
                  onMouseEnter={() => setCursor(index)} onFocus={() => setCursor(index)} onBlur={() => setCursor(null)} />
              </g>
            );
          })}
          {fills.map((fill) => {
            const buy = fill.side === "buy";
            const when = Date.parse(fill.filled_at_utc);
            const left = horizontal(when);
            const index = times.findIndex((stamp) => stamp >= when);
            if (index < 0 || when < first) return null;
            const previous = Math.max(index - 1, 0);
            const gap = times[index]! - times[previous]!;
            const fraction = gap ? (when - times[previous]!) / gap : 0;
            const top = heights[previous]! + (heights[index]! - heights[previous]!) * fraction;
            return (
              <path key={fill.broker_order_id} data-testid={`fill-${fill.side}`} transform={`translate(${left},${top})`}
                d={buy ? "M0,3 L-6,15 H6 Z" : "M0,-3 L-6,-15 H6 Z"}
                fill={buy ? "var(--sl-profit)" : "var(--sl-loss)"} onMouseEnter={() => setCursor(null)}>
                <title>{fill.filled_at_utc} · {orderSide[fill.side]} {fill.symbol.ticker} · {fill.quantity} × {fill.fill_price}</title>
              </path>
            );
          })}
        </svg>
        {active !== null && (
          <div role="tooltip" className="pointer-events-none absolute top-0 max-w-full rounded-lg bg-surface p-3 text-xs shadow-md"
            style={{ left: `${Math.min(70, positions[active]! / 7.6)}%` }}>
            {points[active]!.timestamp_utc.slice(0, 10)} · {display(active)}
          </div>
        )}
      </div>
      <div className="flex justify-between gap-2 text-xs text-muted-foreground">
        <span>{points[0]!.timestamp_utc.slice(0, 10)}</span>
        <span><span className="text-profit">▲ {orderSide.buy}</span> · <span className="text-loss">▼ {orderSide.sell}</span></span>
        <span>{points[points.length - 1]!.timestamp_utc.slice(0, 10)}</span>
      </div>
    </section>
  );
}
