# SignalLoom Design System

Colors, density and the shared pieces every screen is built from. The frame, the order ticket and the chart have their own contract in [desktop-frame.md](subsystems/desktop-frame.md).

## What a color means

Raw values live only in [tokens.css](../frontend/src/design-system/tokens.css), and `scripts/verify_invariants.py` rejects them elsewhere ([F.3](core-guidelines/frontend.md#f3)).

| Meaning | Classes | Use |
|---|---|---|
| Price direction | `text-profit`, `text-loss` | A price or a result that rose or fell. Nothing else, including the buy and sell buttons |
| A problem | `text-warning-text`, `bg-warning-surface`, `border-warning-border` | Errors, stale data, unknown state, halt. Always with an icon |
| Signal | `text-signal`, `text-success-text` | Focus, a finished check, the unseen period |
| Ink | `bg-accent`, `text-foreground` | Primary actions and selection |
| Surfaces | `bg-canvas`, `bg-surface`, `bg-surface-elevated`, `bg-surface-muted` | Page, panels, hover, selected |

`data-market-palette` swaps the direction colors: `kr` is up red and down blue, `global` is up green and down red. `data-theme` is `light` or `dark` and follows the operating system until the viewer chooses. A script in `<head>` sets both before the first paint. `danger` and `success` classes exist for older components and resolve to the problem and signal colors. PAPER is outlined and LIVE is solid.

## Density and type

- Table rows are 32 px with 13 px tabular text. A table with more columns than fit beside an open side pane lets values take two lines, or marks a column `optional`; it never makes the reader scroll sideways. Controls are 32 px, small ones 26 px. On touch screens targets grow to 40 px.
- Text sizes are 12, 13, 14, 16, 18, 22 and 26 px (`text-xs` to `text-3xl`), for our classes and for Astryx.
- The typeface is Pretendard, bundled with the app. Nothing loads from another host.
- Add `sl-tabular` to numbers outside a `DataTable`.
- Format money with [format.ts](../frontend/src/lib/format.ts), never with floats ([G.6](core-guidelines/general.md#g6)): `formatPrice` for columns, `formatAmount` with a currency, `signedPercent` for a fraction, `directionClass` for the color.

## Shared pieces

Import from `@/components/ui`.

| Component | Use it for | Rule |
|---|---|---|
| `ResourceView` | Any server data | Draws loading, error and stale states around its children. Pass `onRetry` |
| `EmptyState`, `ErrorState`, `LoadingState`, `StaleNotice` | The same states by hand | Empty means the read worked. Never show it for a failure |
| `DataTable` | Rows | Give `compare` to every sortable column and compare values, not text. Mark one column `title` for phones and the buttons `actions`. Leave prices in mixed currencies unsortable |
| `Stat` | One number | Takes a value or the reason it is missing. Pass `sample` whenever the number rests on trades or bars |
| `StateBadge` | A state | Five tones: `ok`, `waiting`, `running`, `problem`, `off` |
| `SectionHeader` | A heading with a count and actions | `level={1}` once per screen |
| `ConfirmDialog` | Deleting, or real money | A rejected `onConfirm` keeps the dialog open and shows the message. `confirmDisabled` waits for a required answer |
| `Menu` | A small panel under a button | Closes on Escape and outside presses |
| `Sparkline` | A trend in a table cell | Real values only. Fewer than two draw nothing |
| `EquityDrawdownChart` from `@/components/chart/EquityDrawdownChart` | Test and live results | The first line carries the drawdown. Benchmarks are dashed, a second one dotted. `unseenFrom` shades the unseen period. `currency={null}` is for lines that start at 100 |

Poll with `usePolledResource` from [resource.ts](../frontend/src/lib/trading/resource.ts). It aborts older reads, keeps the last good data as `stale`, and returns what `ResourceView` takes. Its `load` argument must be stable, so wrap it in `useCallback`.

Write one-off copy with `useCopy()`: `t("한국어", "English")`.

## Checks

`pnpm --dir frontend check:layout` opens every screen at 1920, 1440, 1280 and 390 px in both themes, and fails when a control is clipped or covered, a table column is cut off or hidden under the pinned last column, or the page scrolls sideways. It needs a running app on a safe backend. `--self-test` proves that it catches each defect. Add a line to `STATES` in [check-layout.mjs](../frontend/scripts/check-layout.mjs) for each new screen state.
