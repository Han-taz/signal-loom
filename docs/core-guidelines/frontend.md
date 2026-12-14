# F: Frontend

Rules for `frontend/` Next.js App Router dashboard, TradingView charts, and `@xyflow/react` visual strategy studio.

<a id="f1"></a>
## F.1: Use CSS and browser mechanisms for layout and animation instead of real-time JS calibration

### Reason

Measuring DOM geometry inside `useLayoutEffect` or animating layout properties in `requestAnimationFrame` causes reflow jank and unnecessary React re-renders, especially when real-time quote updates arrive over WebSocket.

### Example, bad

```tsx
useLayoutEffect(() => {
  setCompact(panelRef.current!.getBoundingClientRect().width < 420);
}, [windowWidth]);
```

### Example

```css
.strategy-panel {
  container-type: inline-size;
}

@container (max-width: 420px) {
  .strategy-panel-metrics {
    grid-template-columns: 1fr;
  }
}
```

### Exception

Canvas/WebGL rendering (TradingView Lightweight Charts) and `@xyflow/react` node canvas coordinates are imperative drawing surfaces and are exempt.

### Enforcement

Review: flag `getBoundingClientRect`, `ResizeObserver`, or `requestAnimationFrame` loops used for responsive CSS layout or transitions that container queries, `clamp()`, or CSS transitions can express.

<a id="f2"></a>
## F.2: Derive order, position, and Kill Switch status from backend truth, never optimistic execution

### Reason

In a trading UI, optimistically displaying an order as "Filled" or the Kill Switch as "Active" before the backend confirms persistence misleads the operator during network failures or broker rejections.

### Example, bad

```tsx
async function activateKillSwitch() {
  setKillSwitchActive(true); // dangerous optimistic update
  await fetch("/api/risk/kill-switch", { method: "POST" });
}
```

### Example

```tsx
async function activateKillSwitch() {
  setPending(true);
  try {
    const res = await fetch("/api/risk/kill-switch", { method: "POST" });
    if (!res.ok) throw new Error(await res.text());
    const state = await res.json();
    setKillSwitchActive(state.active);
  } finally {
    setPending(false);
  }
}
```

### Note

Show explicit `pending` / `submitting` states while awaiting backend confirmation, and surface HTTP/WebSocket errors prominently instead of silently reverting.

### Enforcement

Review: flag optimistic client-state mutations on order submission, order cancellation, trading-mode switching, or Kill Switch toggling.

<a id="f3"></a>
## F.3: Build feature UI from Design System tokens and shadcn/Radix primitives, never raw palette utilities or hex literals

### Reason

Scattering ad-hoc palette classes (`bg-slate-900`, `text-rose-400`, `#10b981`) across feature components breaks Dark/Light theme parity, breaks KR/Global profit-loss palette switching, and causes inconsistent button/dialog accessibility.

### Example, bad

```tsx
<div className="rounded-xl border border-slate-800 bg-slate-900/70 p-4">
  <span className="text-emerald-400">+$40.00</span>
</div>
```

Hardcodes dark slate surfaces and green profit colors, ignoring both Light mode and KR market palette conventions.

### Example

```tsx
<Card>
  <span className="sl-tabular font-mono font-semibold text-profit">+$40.00</span>
</Card>
```

Composes the `Card` primitive and semantic `text-profit` token, automatically adapting across Dark/Light themes and KR/Global market palettes.

### Note

Raw color values live exclusively inside `frontend/src/design-system/tokens.css`. Reusable UI primitives live in `frontend/src/components/ui/`. See [docs/design-system.md](../design-system.md).

### Enforcement

Automated static gate: `python3 scripts/verify_invariants.py` rejects raw Tailwind color palette utilities and hex color literals in `frontend/src/` outside `frontend/src/design-system/` and `frontend/src/components/ui/`.
