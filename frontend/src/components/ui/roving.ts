import { useEffect, type KeyboardEvent, type RefObject } from "react";

const CONTROLS = "button:not(:disabled), a[href], input:not(:disabled), select:not(:disabled), summary, tr[tabindex]";
/** These use the arrow keys themselves. */
const TAKES_ARROWS = 'select, textarea, input:not([type="checkbox"], [type="radio"], [type="button"])';

/** Controls of an open menu are its own, so they stay ordinary Tab stops. */
const controlsIn = (root: Element): HTMLElement[] =>
  [...root.querySelectorAll<HTMLElement>(CONTROLS)].filter((item) => !item.closest("[data-popover]"));

function makeOnlyStop(all: readonly HTMLElement[], stop: HTMLElement | undefined): void {
  for (const item of all) item.tabIndex = item === stop ? 0 : -1;
}

/**
 * One Tab stop for a whole toolbar or table. Arrow keys move inside it, and Tab returns to the
 * control that was used last. Spread the result on the container.
 *
 * `row`: controls in a line. `grid`: rows of a table, where up and down keep the column.
 */
export function useRovingFocus(root: RefObject<HTMLElement | null>, layout: "row" | "grid") {
  // No dependencies: any render can add or remove controls.
  useEffect(() => {
    if (!root.current) return;
    const all = controlsIn(root.current);
    makeOnlyStop(all, all.find((item) => item === document.activeElement) ?? all.find((item) => item.dataset.rovingStop !== undefined) ?? all[0]);
  });

  function move(to: HTMLElement | undefined): boolean {
    if (!to) return false;
    to.focus();
    return true;
  }

  return {
    onFocus: ({ target }: { target: EventTarget }) => {
      if (!root.current) return;
      const all = controlsIn(root.current);
      const stop = all.find((item) => item === target);
      if (!stop) return;
      for (const item of all) delete item.dataset.rovingStop;
      stop.dataset.rovingStop = "";
      makeOnlyStop(all, stop);
    },
    onKeyDown: (event: KeyboardEvent) => {
      const { target, key } = event;
      if (!root.current || !(target instanceof HTMLElement) || target.matches(TAKES_ARROWS) || event.metaKey || event.ctrlKey || event.altKey) return;
      const lines = layout === "row" ? [controlsIn(root.current)]
        : [...root.current.querySelectorAll("tr")].map((row) => [...(row.tabIndex >= 0 || row.hasAttribute("tabindex") ? [row] : []), ...controlsIn(row)]).filter((line) => line.length > 0);
      const y = lines.findIndex((line) => line.includes(target));
      const line = lines[y];
      if (!line) return;
      const x = line.indexOf(target);
      const next = {
        ArrowRight: line[x + 1], ArrowLeft: line[x - 1], Home: line[0], End: line.at(-1),
        ...(layout === "grid" ? { ArrowDown: lines[y + 1]?.[Math.min(x, lines[y + 1]!.length - 1)], ArrowUp: lines[y - 1]?.[Math.min(x, lines[y - 1]!.length - 1)] } : {}),
      }[key];
      if (move(next)) event.preventDefault();
    },
  };
}
