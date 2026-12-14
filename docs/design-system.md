# SignalLoom Design System

Single source of truth for SignalLoom's frontend visual language, built on **shadcn/ui + Radix UI primitives** and **CSS semantic tokens** (`frontend/src/design-system/tokens.css`).

Inspect every token and component live at `/design-system` when running the frontend locally (`pnpm --dir frontend dev`).

## Architecture layers

1. **Token layer (`frontend/src/design-system/tokens.css` & `src/app/globals.css`):**
   - Defines all raw color values exclusively inside CSS custom properties (`--sl-*`) mapped to Tailwind v4 `@theme inline` semantic tokens.
   - Theme switching uses DOM attributes only (`<html data-theme="dark|light" data-market-palette="kr|global">`) managed by `ThemeProvider` (`frontend/src/design-system/theme-provider.tsx`) with zero JS style calibration ([F.1](core-guidelines/frontend.md#f1)).
2. **Primitive layer (`frontend/src/components/ui/`):**
   - Accessible, variant-typed primitives (`Button`, `Badge`, `Card`, `Input`, `Select`, `Label`, `Alert`, `AlertDialog`, `Table`, `ThemeControls`) styled with `class-variance-authority` and semantic tokens only.
3. **Feature layer (`frontend/src/components/` & `frontend/src/app/`):**
   - Feature components compose primitives and semantic tokens only; raw Tailwind palette classes (`bg-slate-*`, `text-rose-*`, etc.) and hex literals are statically rejected by `scripts/verify_invariants.py` ([F.3](core-guidelines/frontend.md#f3)).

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

- Apply `.sl-tabular` (`font-variant-numeric: tabular-nums`) and `font-mono` to every price, quantity, notional balance, PnL, and order ID so numeric columns stay aligned during live updates.
- Never format financial values with binary `float` arithmetic; use exact scaled `BigInt` formatting (`frontend/src/lib/format.ts`, [G.6](core-guidelines/general.md#g6)).
