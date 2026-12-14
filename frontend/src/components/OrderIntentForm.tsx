"use client";

import { useState, type FormEvent } from "react";

import { ApiRequestError } from "@/lib/api";
import {
  OrderIntentRequestSchema,
  type Exchange,
  type OrderIntentRequest,
  type OrderSide,
} from "@/lib/schemas";

interface OrderIntentFormProps {
  onSubmitIntent: (intent: OrderIntentRequest) => Promise<void>;
}

export function OrderIntentForm({ onSubmitIntent }: OrderIntentFormProps) {
  const [exchange, setExchange] = useState<Exchange>("NASDAQ");
  const [ticker, setTicker] = useState("AAPL");
  const [side, setSide] = useState<OrderSide>("buy");
  const [orderKind, setOrderKind] = useState<"limit" | "market">("limit");
  const [quantity, setQuantity] = useState("1");
  const [limitPrice, setLimitPrice] = useState("200.00");
  const [referencePrice, setReferencePrice] = useState("200.00");
  const [rationale, setRationale] = useState("manual dashboard test intent");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [successMsg, setSuccessMsg] = useState<string | null>(null);

  async function handleSubmit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    setError(null);
    setSuccessMsg(null);

    const runId = `manual-${Date.now()}`;
    const candidate = {
      strategy_id: "manual-dashboard",
      run_id: runId,
      symbol: { exchange, ticker: ticker.trim().toUpperCase() },
      side,
      quantity: quantity.trim(),
      spec:
        orderKind === "limit"
          ? { kind: "limit" as const, limit_price: limitPrice.trim() }
          : { kind: "market" as const },
      reference_price:
        orderKind === "limit" ? limitPrice.trim() : referencePrice.trim(),
      rationale: rationale.trim(),
    };

    const parsed = OrderIntentRequestSchema.safeParse(candidate);
    if (!parsed.success) {
      setError(parsed.error.issues[0]?.message ?? "Invalid order intent fields");
      return;
    }

    setSubmitting(true);
    try {
      await onSubmitIntent(parsed.data);
      setSuccessMsg(`OrderIntent submitted (${parsed.data.symbol.exchange}:${parsed.data.symbol.ticker})`);
    } catch (err) {
      if (err instanceof ApiRequestError) {
        const detail = Array.isArray(err.detail)
          ? err.detail.join("; ")
          : err.detail;
        setError(detail ? `${err.code}: ${detail}` : `${err.code}: ${err.message}`);
      } else {
        setError(err instanceof Error ? err.message : "Order submission failed");
      }
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <section
      aria-label="Submit Order Intent"
      className="rounded-xl border border-slate-800 bg-slate-900/70 p-4"
    >
      <div className="mb-3">
        <h2 className="text-sm font-semibold tracking-wider text-slate-200 uppercase">
          Submit Test OrderIntent (Risk-Gated)
        </h2>
        <p className="mt-0.5 text-xs text-slate-400">
          Every intent passes RiskManager and ExecutionEngine before reaching KIS.
        </p>
      </div>

      <form onSubmit={handleSubmit} className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <label className="text-xs text-slate-300">
          Exchange
          <select
            value={exchange}
            onChange={(e) => setExchange(e.target.value as Exchange)}
            className="mt-1 w-full rounded-md border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-sm text-slate-100"
          >
            <option value="KRX">KRX (Korea)</option>
            <option value="NASDAQ">NASDAQ (US)</option>
            <option value="NYSE">NYSE (US)</option>
            <option value="AMEX">AMEX (US)</option>
          </select>
        </label>

        <label className="text-xs text-slate-300">
          Ticker
          <input
            type="text"
            value={ticker}
            onChange={(e) => setTicker(e.target.value)}
            placeholder="005930 or AAPL"
            className="mt-1 w-full rounded-md border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-sm text-slate-100"
          />
        </label>

        <label className="text-xs text-slate-300">
          Side
          <select
            value={side}
            onChange={(e) => setSide(e.target.value as OrderSide)}
            className="mt-1 w-full rounded-md border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-sm text-slate-100"
          >
            <option value="buy">BUY</option>
            <option value="sell">SELL</option>
          </select>
        </label>

        <label className="text-xs text-slate-300">
          Order Type
          <select
            value={orderKind}
            onChange={(e) => setOrderKind(e.target.value as "limit" | "market")}
            className="mt-1 w-full rounded-md border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-sm text-slate-100"
          >
            <option value="limit">LIMIT</option>
            <option value="market">MARKET (KRX only)</option>
          </select>
        </label>

        <label className="text-xs text-slate-300">
          Quantity (Decimal)
          <input
            type="text"
            value={quantity}
            onChange={(e) => setQuantity(e.target.value)}
            className="mt-1 w-full rounded-md border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-sm text-slate-100"
          />
        </label>

        {orderKind === "limit" ? (
          <label className="text-xs text-slate-300">
            Limit Price (Decimal)
            <input
              type="text"
              value={limitPrice}
              onChange={(e) => setLimitPrice(e.target.value)}
              className="mt-1 w-full rounded-md border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-sm text-slate-100"
            />
          </label>
        ) : (
          <label className="text-xs text-slate-300">
            Reference Price (Decimal)
            <input
              type="text"
              value={referencePrice}
              onChange={(e) => setReferencePrice(e.target.value)}
              className="mt-1 w-full rounded-md border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-sm text-slate-100"
            />
          </label>
        )}

        <label className="text-xs text-slate-300 sm:col-span-2">
          Rationale
          <input
            type="text"
            value={rationale}
            onChange={(e) => setRationale(e.target.value)}
            className="mt-1 w-full rounded-md border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-sm text-slate-100"
          />
        </label>

        <div className="flex items-end sm:col-span-2 lg:col-span-4">
          <button
            type="submit"
            disabled={submitting}
            className="rounded-lg bg-sky-600 px-4 py-2 text-sm font-semibold text-white transition-colors hover:bg-sky-500 disabled:cursor-not-allowed disabled:opacity-50"
          >
            {submitting ? "Submitting Intent..." : "Submit OrderIntent"}
          </button>
        </div>
      </form>

      {error ? (
        <p role="alert" className="mt-3 rounded-md border border-rose-500/40 bg-rose-950/50 px-3 py-2 text-sm text-rose-200">
          {error}
        </p>
      ) : null}

      {successMsg ? (
        <p role="status" className="mt-3 rounded-md border border-emerald-500/40 bg-emerald-950/40 px-3 py-2 text-sm text-emerald-200">
          {successMsg}
        </p>
      ) : null}
    </section>
  );
}
