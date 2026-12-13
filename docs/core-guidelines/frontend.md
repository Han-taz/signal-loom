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
