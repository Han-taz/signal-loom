import {
  CandlestickSeries, createChart, createSeriesMarkers, HistogramSeries, LineSeries, LineStyle, PriceScaleMode,
  type IChartApi, type IPriceLine, type ISeriesApi, type ISeriesMarkersPluginApi, type MouseEventParams, type Time,
} from "lightweight-charts";

import type { ChartBar, ChartMarker } from "@/components/chart/chart-data";
import { CHART_FONT, readChartColors, type ChartColors } from "@/components/chart/chart-theme";
import { newLineId, type ChartPoint, type Drawing } from "@/components/chart/drawing-store";
import { DRAWING_PREFIX, DrawingsPrimitive, type DrawingHit } from "@/components/chart/drawings-primitive";
import type { ChartStudies } from "@/components/chart/studies";
import type { Series } from "@/lib/indicators";
import type { Currency } from "@/lib/schemas";

export type DrawingTool = "none" | "horizontal" | "trend";
export interface Comparison { label: string; currency: Currency; closes: ReadonlyMap<string, string> }

/** A price of the user's own: the average cost, or an open order. Drawn across the chart and labelled on the axis. */
export interface OwnPrice { id: string; label: string; price: string; kind: "cost" | "order" }

export interface PriceChartState {
  bars: readonly ChartBar[];
  studies: ChartStudies;
  /** Fraction digits of a price: 0 for won, 2 for dollars. */
  decimals: 0 | 2;
  /** First visible date. Applied when it, or the first bar, changes. */
  visibleFrom: string;
  log: boolean;
  comparison: Comparison | null;
  markers: readonly ChartMarker[];
  markerText: (marker: ChartMarker) => string;
  ownPrices: readonly OwnPrice[];
  drawings: readonly Drawing[];
  selectedDrawing: string | null;
  tool: DrawingTool;
  /** Changes with the theme or the up and down colors. */
  themeKey: string;
}

export interface PriceChartEvents {
  /** Bar under the crosshair, or null when it leaves. */
  onHover: (index: number | null) => void;
  onMarker: (id: string) => void;
  onDrawings: (drawings: Drawing[]) => void;
  onSelectDrawing: (id: string | null) => void;
  onToolDone: () => void;
  onPriceMenu: (menu: { price: number; x: number; y: number }) => void;
  /** Turns a pixel price into one an order can have. */
  tick: (price: number) => string;
}

const DRAFT_ID = "draft";

/**
 * Owns the chart canvas. React hands it a whole state, and it applies only what changed.
 * Panes: 0 price and volume, then RSI, then MACD, each present only when it is switched on.
 */
export class PriceChartEngine {
  private readonly chart: IChartApi;
  private readonly candles: ISeriesApi<"Candlestick">;
  private readonly volume: ISeriesApi<"Histogram">;
  private readonly lines = new Map<string, ISeriesApi<"Line">>();
  private macdHistogram: ISeriesApi<"Histogram"> | null = null;
  private readonly markers: ISeriesMarkersPluginApi<Time>;
  private readonly primitive = new DrawingsPrimitive();
  private ownLines: IPriceLine[] = [];
  private levelLabels: IPriceLine[] = [];
  private colors: ChartColors;
  private state: PriceChartState | null = null;
  private trendStart: ChartPoint | null = null;
  /** The press that placed a point also ends in a library click, which must not change the selection. */
  private placed = false;
  private readonly cleanup: (() => void)[] = [];

  /** The axis would otherwise use the language of the browser, not of the app. */
  setLocale(locale: string) {
    this.chart.applyOptions({ localization: { dateFormat: "yyyy-MM-dd", locale } });
  }

  constructor(private readonly container: HTMLElement, private readonly events: () => PriceChartEvents, locale: string) {
    this.colors = readChartColors();
    this.chart = createChart(container, {
      autoSize: true,
      layout: { attributionLogo: true, fontFamily: CHART_FONT, fontSize: 11 },
      // Half a label at the edge of one pane would run into the first label of the next.
      rightPriceScale: { minimumWidth: 68, entireTextOnly: true },
      timeScale: { rightOffset: 4, minBarSpacing: 0.2 },
    });
    this.setLocale(locale);
    this.candles = this.chart.addSeries(CandlestickSeries, { borderVisible: false });
    this.candles.priceScale().applyOptions({ scaleMargins: { top: 0.14, bottom: 0.17 } });
    this.volume = this.chart.addSeries(HistogramSeries, {
      priceScaleId: "volume", priceFormat: { type: "volume" }, lastValueVisible: false, priceLineVisible: false,
    });
    this.volume.priceScale().applyOptions({ scaleMargins: { top: 0.84, bottom: 0 } });
    this.markers = createSeriesMarkers(this.candles, []);
    this.candles.attachPrimitive(this.primitive);
    this.chart.subscribeCrosshairMove((event) => this.onCrosshair(event));
    this.chart.subscribeClick((event) => this.onClick(event));
    this.listen("contextmenu", (event) => this.onContextMenu(event));
    this.listen("pointerdown", (event) => this.onPointerDown(event), true);
  }

  destroy(): void {
    for (const stop of this.cleanup) stop();
    this.chart.remove();
  }

  update(next: PriceChartState): void {
    const previous = this.state;
    this.state = next;
    const barsChanged = previous?.bars !== next.bars;
    const themeChanged = previous?.themeKey !== next.themeKey;
    if (themeChanged) this.applyTheme();
    if (barsChanged || themeChanged || previous?.decimals !== next.decimals) this.drawPrices(next);
    if (barsChanged || themeChanged || previous?.studies !== next.studies || previous?.comparison !== next.comparison) this.drawLines(next);
    if (previous?.log !== next.log || previous?.comparison !== next.comparison || previous?.studies !== next.studies) {
      this.candles.priceScale().applyOptions({
        mode: next.comparison ? PriceScaleMode.Percentage : next.log ? PriceScaleMode.Logarithmic : PriceScaleMode.Normal,
        autoScale: true,
      });
      // Panes share the scale options they start with. RSI and MACD always read as plain numbers.
      for (const series of [this.lines.get("rsi"), this.lines.get("macd:line")]) {
        series?.priceScale().applyOptions({ mode: PriceScaleMode.Normal });
      }
    }
    if (barsChanged || themeChanged || previous?.markers !== next.markers) this.drawMarkers(next);
    if (themeChanged || previous?.ownPrices !== next.ownPrices) this.drawOwnPrices(next);
    if (barsChanged || themeChanged || previous?.drawings !== next.drawings || previous?.selectedDrawing !== next.selectedDrawing) {
      this.primitive.update({ selected: next.selectedDrawing, dates: next.bars.map(({ date }) => date) });
      this.showDrawings(next.drawings);
    }
    if (previous?.tool !== next.tool) {
      this.trendStart = null;
      this.container.style.cursor = next.tool === "none" ? "" : "crosshair";
    }
    if (previous?.visibleFrom !== next.visibleFrom || previous?.bars[0]?.date !== next.bars[0]?.date) this.showFrom(next);
  }

  private listen<K extends "contextmenu" | "pointerdown">(type: K, handler: (event: HTMLElementEventMap[K]) => void, capture = false): void {
    this.container.addEventListener(type, handler, { capture });
    this.cleanup.push(() => this.container.removeEventListener(type, handler, { capture }));
  }

  private applyTheme(): void {
    this.colors = readChartColors();
    const { text, grid, border, surface, ink, muted, up, down } = this.colors;
    this.chart.applyOptions({
      layout: { background: { color: surface }, textColor: text, panes: { separatorColor: border, separatorHoverColor: muted } },
      grid: { vertLines: { color: grid }, horzLines: { color: grid } },
      rightPriceScale: { borderColor: border },
      timeScale: { borderColor: border },
      crosshair: { vertLine: { color: muted, labelBackgroundColor: ink }, horzLine: { color: muted, labelBackgroundColor: ink } },
    });
    this.candles.applyOptions({ upColor: up, downColor: down, wickUpColor: up, wickDownColor: down });
    this.primitive.update({ color: ink });
  }

  private drawPrices({ bars, decimals }: PriceChartState): void {
    const digits = { minimumFractionDigits: decimals, maximumFractionDigits: decimals };
    this.candles.applyOptions({
      // The room kept for volume can reach below zero, where no price exists.
      priceFormat: { type: "custom", minMove: decimals === 0 ? 1 : 0.01, formatter: (value: number) => value < 0 ? "" : value.toLocaleString("en-US", digits) },
    });
    this.candles.setData(bars.map(({ date, open, high, low, close }) => ({
      time: date, open: Number(open), high: Number(high), low: Number(low), close: Number(close),
    })));
    this.volume.setData(bars.map(({ date, volume, close }, index) => {
      const before = bars[index - 1];
      return { time: date, value: volume, color: `${!before || Number(close) >= Number(before.close) ? this.colors.up : this.colors.down}59` };
    }));
  }

  private drawLines({ bars, studies, comparison, decimals }: PriceChartState): void {
    const wanted = new Set<string>();
    const points = (values: Series) => bars.map(({ date }, index) => {
      const value = values[index];
      return value === null || value === undefined ? { time: date } : { time: date, value };
    });
    const line = (id: string, values: Series, color: string, pane = 0, extra: { dashed?: boolean; own?: boolean } = {}) => {
      wanted.add(id);
      const existing = this.lines.get(id);
      const series = existing ?? this.chart.addSeries(LineSeries, {
        lineWidth: 1, lastValueVisible: false, priceLineVisible: false, crosshairMarkerVisible: false,
      }, pane);
      if (existing && existing.getPane().paneIndex() !== pane) existing.moveToPane(pane);
      this.lines.set(id, series);
      series.applyOptions({
        color,
        lineStyle: extra.dashed ? LineStyle.Dashed : LineStyle.Solid,
        priceFormat: extra.own ? { type: "price", precision: 2, minMove: 0.01 } : { type: "price", precision: decimals, minMove: decimals === 0 ? 1 : 0.01 },
      });
      series.setData(points(values));
      return series;
    };
    const { lines: hues, muted, text } = this.colors;

    studies.averages.forEach(({ period, values }, index) => line(`ma:${period}`, values, hues[index % 3] ?? text));
    if (studies.bollinger) {
      line("bb:upper", studies.bollinger.upper, hues[3], 0, { dashed: true });
      line("bb:lower", studies.bollinger.lower, hues[3], 0, { dashed: true });
    }
    if (comparison) {
      const closes = bars.map(({ date }) => comparison.closes.get(date));
      line("compare", closes.map((close) => (close === undefined ? null : Number(close))), this.colors.ink).applyOptions({ lineWidth: 2 });
    }
    let pane = 1;
    if (studies.rsi) {
      const series = line("rsi", studies.rsi.values, hues[0], pane, { own: true });
      // Always the whole scale, so 30 and 70 sit at the same height and stay in view.
      series.applyOptions({ autoscaleInfoProvider: () => ({ priceRange: { minValue: 0, maxValue: 100 } }) });
      if (series.priceLines().length === 0) {
        for (const price of [30, 70]) series.createPriceLine({ price, color: muted, lineStyle: LineStyle.Dashed, lineWidth: 1, axisLabelVisible: false, title: "" });
      }
      pane += 1;
    }
    if (studies.macd) {
      this.macdHistogram ??= this.chart.addSeries(HistogramSeries, { lastValueVisible: false, priceLineVisible: false }, pane);
      if (this.macdHistogram.getPane().paneIndex() !== pane) this.macdHistogram.moveToPane(pane);
      this.macdHistogram.applyOptions({ color: muted, priceFormat: { type: "price", precision: 2, minMove: 0.01 } });
      this.macdHistogram.setData(points(studies.macd.histogram));
      line("macd:line", studies.macd.line, hues[1], pane, { own: true });
      line("macd:signal", studies.macd.signal, hues[2], pane, { own: true });
    }
    if (!studies.macd && this.macdHistogram) {
      this.chart.removeSeries(this.macdHistogram);
      this.macdHistogram = null;
    }
    for (const [id, series] of this.lines) {
      if (wanted.has(id)) continue;
      this.chart.removeSeries(series);
      this.lines.delete(id);
    }
    this.chart.panes().forEach((item, index) => item.setStretchFactor(index === 0 ? 5 : 1.3));
  }

  private drawMarkers({ markers, markerText }: PriceChartState): void {
    this.markers.setMarkers(markers.map((marker) => ({
      id: marker.id, time: marker.date, color: this.colors.ink, text: markerText(marker),
      position: marker.side === "buy" ? "belowBar" : "aboveBar", shape: marker.side === "buy" ? "arrowUp" : "arrowDown",
    })));
  }

  /** The primitive draws the lines. Their labels are price lines, because only those are kept from covering each other. */
  private showDrawings(drawings: readonly Drawing[]): void {
    this.primitive.update({ drawings });
    for (const label of this.levelLabels) this.candles.removePriceLine(label);
    this.levelLabels = drawings.flatMap((drawing) => drawing.kind === "horizontal"
      ? [this.candles.createPriceLine({ price: Number(drawing.price), color: this.colors.ink, lineVisible: false, axisLabelVisible: true, title: "" })] : []);
  }

  /** Price lines take no part in the scale, so a cost far from today's price never squeezes the candles. */
  private drawOwnPrices({ ownPrices }: PriceChartState): void {
    for (const line of this.ownLines) this.candles.removePriceLine(line);
    this.ownLines = ownPrices.map(({ price, label, kind }) => this.candles.createPriceLine({
      price: Number(price), color: this.colors.text, lineStyle: kind === "cost" ? LineStyle.Dotted : LineStyle.LargeDashed, lineWidth: 1, axisLabelVisible: true, title: label,
    }));
  }

  private showFrom({ bars, visibleFrom }: PriceChartState): void {
    if (bars.length === 0) return;
    const first = bars.findIndex(({ date }) => date >= visibleFrom);
    this.chart.timeScale().setVisibleLogicalRange({ from: Math.max(0, first), to: bars.length + 3 });
    this.candles.priceScale().applyOptions({ autoScale: true });
  }

  /** Price and date under a pixel in the price pane, or null outside it. */
  private locate(x: number, y: number): ChartPoint | null {
    const { state } = this;
    if (!state || y < 0 || y > this.chart.paneSize(0).height) return null;
    const price = this.candles.coordinateToPrice(y);
    const logical = this.chart.timeScale().coordinateToLogical(x);
    if (price === null || logical === null) return null;
    const index = Math.max(0, Math.min(state.bars.length - 1, Math.round(logical)));
    const bar = state.bars[index];
    return bar ? { date: bar.date, price: this.events().tick(price) } : null;
  }

  private onCrosshair(event: MouseEventParams): void {
    const { state } = this;
    if (!state) return;
    const index = event.logical === undefined || !event.point ? null : Math.round(event.logical);
    this.events().onHover(index !== null && index >= 0 && index < state.bars.length ? index : null);
    if (state.tool !== "trend" || !this.trendStart || !event.point) return;
    const to = this.locate(event.point.x, event.point.y);
    if (to) this.primitive.update({ drawings: [...state.drawings, { kind: "trend", id: DRAFT_ID, from: this.trendStart, to }] });
  }

  /** Selects. Placing lines uses `place`, because the library drops the second of two quick clicks. */
  private onClick(event: MouseEventParams): void {
    if (this.placed || this.state?.tool !== "none") return;
    const events = this.events();
    const id = String(event.hoveredInfo?.objectId ?? "");
    if (id.startsWith(DRAWING_PREFIX)) events.onSelectDrawing(id.slice(DRAWING_PREFIX.length));
    else {
      events.onSelectDrawing(null);
      if (id) events.onMarker(id);
    }
  }

  private place(point: ChartPoint): void {
    const { state } = this;
    if (!state) return;
    const events = this.events();
    const id = newLineId();
    if (state.tool === "horizontal") {
      events.onDrawings([...state.drawings, { kind: "horizontal", id, price: point.price }]);
    } else if (!this.trendStart) {
      this.trendStart = point;
      return;
    } else {
      events.onDrawings([...state.drawings, { kind: "trend", id, from: this.trendStart, to: point }]);
    }
    this.trendStart = null;
    events.onSelectDrawing(id);
    events.onToolDone();
  }

  private onContextMenu(event: MouseEvent): void {
    const box = this.container.getBoundingClientRect();
    const x = event.clientX - box.left;
    const y = event.clientY - box.top;
    if (x > this.chart.timeScale().width() || y > this.chart.paneSize(0).height) return;
    const price = this.candles.coordinateToPrice(y);
    if (price === null) return;
    event.preventDefault();
    this.events().onPriceMenu({ price, x, y });
  }

  private onPointerDown(event: PointerEvent): void {
    const { state } = this;
    this.placed = false;
    if (!state || event.button !== 0) return;
    const box = this.container.getBoundingClientRect();
    if (state.tool !== "none") {
      const up = (ended: PointerEvent) => {
        // A drag scrolls the chart. Only a press that stays put is a point.
        if (Math.hypot(ended.clientX - event.clientX, ended.clientY - event.clientY) > 4) return;
        const point = this.locate(ended.clientX - box.left, ended.clientY - box.top);
        if (!point) return;
        this.placed = true;
        this.place(point);
      };
      window.addEventListener("pointerup", up, { once: true });
      return;
    }
    const hit = this.primitive.hit(event.clientX - box.left, event.clientY - box.top);
    const target = hit && state.drawings.find(({ id }) => id === hit.id);
    if (!hit || !target || (target.kind === "trend" && hit.part === "line")) return;
    this.dragDrawing(target, hit, box);
  }

  private dragDrawing(target: Drawing, hit: DrawingHit, box: DOMRect): void {
    let moved: Drawing = target;
    this.chart.applyOptions({ handleScroll: false, handleScale: false });
    const move = (event: PointerEvent) => {
      const point = this.locate(event.clientX - box.left, event.clientY - box.top);
      if (!point || !this.state) return;
      if (target.kind === "horizontal") moved = { ...target, price: point.price };
      else moved = hit.part === "from" ? { ...target, from: point } : { ...target, to: point };
      this.primitive.update({ selected: target.id });
      this.showDrawings(this.state.drawings.map((drawing) => (drawing.id === target.id ? moved : drawing)));
    };
    const stop = () => {
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", stop);
      window.removeEventListener("pointercancel", stop);
      this.chart.applyOptions({ handleScroll: true, handleScale: true });
      if (moved !== target && this.state) {
        this.events().onDrawings(this.state.drawings.map((drawing) => (drawing.id === target.id ? moved : drawing)));
      }
    };
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", stop);
    window.addEventListener("pointercancel", stop);
  }
}
