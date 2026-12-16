# SignalLoom Design System

SignalLoom uses Meta Astryx Core with the prebuilt Neutral theme. SignalLoom owns financial and safety colors in [tokens.css](../frontend/src/design-system/tokens.css).

Open `/design-system` by direct URL to inspect sample balances, typography, status badges and market colors. The trading sidebar exposes only Home and Easy autopilot. Run `pnpm --dir frontend exec astryx doctor --built .` after building to check the source and bundle together.

## Architecture layers

1. **Token layer (`frontend/src/design-system/tokens.css` & `src/app/globals.css`):**
   - Import `globals.css` first in the root layout. Its cascade order is `reset, theme, base, astryx-base, astryx-theme, components, utilities`. The Tailwind v4 bridge and `@theme inline` expose Neutral surfaces and `--sl-*` financial tokens.
   - `ThemeProvider` passes the same light/dark value to Astryx `Theme.mode` and the HTML `data-theme` attribute. The independent `data-market-palette` attribute belongs to the HTML root, not the nested theme wrapper. `I18nProvider` selects Korean by default and supplies Astryx's Korean catalog alongside app copy.
2. **Primitives and navigation:**
   - [Workspace](../frontend/src/components/Workspace.tsx) composes `AppShell`, `TopNav`, `SideNav` and `Layout`. Astryx links use Next.js `Link` through `LinkProvider`. Every route shows the backend trading mode and global Kill Switch.
   - Use Astryx cards, tables, text inputs, segmented controls and tabs. [Local primitives](../frontend/src/components/ui/) provide native selects, financial variants and the Radix confirmation dialog.
3. **Feature layer (`frontend/src/components/` & `frontend/src/app/`):**
   - Feature components compose primitives and semantic tokens only; raw Tailwind palette classes (`bg-slate-*`, `text-rose-*`, etc.) and hex literals are statically rejected by `scripts/verify_invariants.py` ([F.3](core-guidelines/frontend.md#f3)).
   - `/studio` opens the three-question recipe. Astryx `SelectableCardGroup` choices and the expert editor share the same graph. [Rule translation](../frontend/src/lib/plain-strategy.ts) follows connected inputs, not preset names. Unsupported graphs show a review prompt rather than invented conditions. A stock change loads a new recipe; switching modes does not.
   - The backtest story labels synthetic data and derives signal-day examples from matching sample bars. The API owns fill dates, quantities, drawdown and final equity. Editing rules or test inputs hides obsolete results.
   - Recipes start with signals only. Quick activation saves a separate workflow and registers a five-minute, regular-hours schedule after checking paper status again. Home and recipe test runs preserve the schedule policy and market-hours check; automatic schedules can submit paper orders. Pausing remains available during a halt.

## Theme and market-palette matrices

| Axis | DOM attribute | Default | Options |
|---|---|---|---|
| **Surface theme** | `data-theme` | `dark` | `dark` (trading desk), `light` (daylight workspace) |
| **Market P&L palette** | `data-market-palette` | `kr` | `kr` (up = red, down = blue), `global` (up = green, down = red) |

## Semantic token roles

| Role | Tailwind utility classes | Usage |
|---|---|---|
| **Surfaces** | `bg-canvas`, `bg-surface`, `bg-surface-elevated`, `bg-surface-muted` | Page background, cards, modals, hover/muted surfaces |
| **Ink & Borders** | `text-foreground`, `text-muted-foreground`, `border-border`, `border-border-strong`, `ring-ring` | Primary copy, secondary labels, dividers, focus rings |
| **Action** | `bg-accent`, `hover:bg-accent-hover`, `text-accent-foreground` | Primary action buttons |
| **Market P&L** | `text-profit`, `bg-profit-surface`, `border-profit-border`, `text-loss`, `bg-loss-surface`, `border-loss-border` | Positive/negative PnL and buy/sell direction (auto-adapts to `kr` vs `global`) |
| **Trading Mode** | `text-paper` / `bg-paper-surface`, `text-live` / `bg-live-surface`, `text-backtest` / `bg-backtest-surface` | Persistent top-level environment badges |
| **Safety & Status** | `bg-danger` / `text-danger-text`, `bg-success` / `text-success-text`, `text-warning-text` | Kill Switch, risk rejections, broker errors, confirmations |

## Financial typography rules

- Apply `.sl-tabular` (`font-variant-numeric: tabular-nums`) to financial values. Use `font-mono` for identifiers and dense audit columns.
- Never format financial values with binary `float` arithmetic; use exact scaled `BigInt` formatting (`frontend/src/lib/format.ts`, [G.6](core-guidelines/general.md#g6)).
