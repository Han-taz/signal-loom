/** Canvas code cannot read CSS variables, so the chart asks for their current values. */
export interface ChartColors {
  text: string;
  grid: string;
  border: string;
  surface: string;
  ink: string;
  muted: string;
  up: string;
  down: string;
  lines: readonly [string, string, string, string];
}

export function readChartColors(): ChartColors {
  const style = getComputedStyle(document.documentElement);
  const read = (name: string) => style.getPropertyValue(`--sl-${name}`).trim();
  return {
    text: read("muted-foreground"),
    grid: read("chart-grid"),
    border: read("border"),
    surface: read("surface"),
    ink: read("foreground"),
    muted: read("border-strong"),
    up: read("profit"),
    down: read("loss"),
    lines: [read("chart-1"), read("chart-2"), read("chart-3"), read("chart-4")],
  };
}

export const CHART_FONT = '"Pretendard Variable", Pretendard, -apple-system, "Apple SD Gothic Neo", sans-serif';
