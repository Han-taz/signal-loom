"use client";

import { useEffect, useRef } from "react";

import { useI18n } from "@/design-system/i18n";
import { PriceChartEngine, type PriceChartEvents, type PriceChartState } from "@/components/chart/price-chart-engine";

interface PriceChartProps extends PriceChartState, PriceChartEvents {
  /** Text summary, because a canvas has no content for a screen reader. */
  label: string;
}

/** React wrapper around `PriceChartEngine`. Pass stable references, since each prop is diffed. */
export function PriceChart({ label, onHover, onMarker, onDrawings, onSelectDrawing, onToolDone, onPriceMenu, tick, ...state }: PriceChartProps) {
  const container = useRef<HTMLDivElement>(null);
  const engine = useRef<PriceChartEngine | null>(null);
  const latest: PriceChartEvents = { onHover, onMarker, onDrawings, onSelectDrawing, onToolDone, onPriceMenu, tick };
  const { locale } = useI18n();
  const language = useRef(locale);
  language.current = locale;
  const events = useRef(latest);
  events.current = latest;

  useEffect(() => {
    if (!container.current) return;
    const created = new PriceChartEngine(container.current, () => events.current, language.current);
    engine.current = created;
    return () => {
      engine.current = null;
      created.destroy();
    };
  }, []);
  useEffect(() => engine.current?.setLocale(locale), [locale]);
  useEffect(() => engine.current?.update(state));

  return <div ref={container} role="img" aria-label={label} className="sl-chart-canvas absolute inset-0" data-testid="price-chart" />;
}
