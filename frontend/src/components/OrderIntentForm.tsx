"use client";

import { useState, type FormEvent } from "react";

import {
  Alert,
  Button,
  Card,
  CardDescription,
  CardHeader,
  CardTitle,
  Input,
  Label,
  Select,
} from "@/components/ui";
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
      setSuccessMsg(
        `OrderIntent submitted (${parsed.data.symbol.exchange}:${parsed.data.symbol.ticker})`,
      );
    } catch (err) {
      if (err instanceof ApiRequestError) {
        const detail = Array.isArray(err.detail)
          ? err.detail.join("; ")
          : err.detail;
        setError(
          detail ? `${err.code}: ${detail}` : `${err.code}: ${err.message}`,
        );
      } else {
        setError(err instanceof Error ? err.message : "Order submission failed");
      }
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <Card aria-label="Submit Order Intent">
      <CardHeader>
        <CardTitle>Submit Test OrderIntent (Risk-Gated)</CardTitle>
        <CardDescription>
          Every intent passes RiskManager and ExecutionEngine before reaching KIS.
        </CardDescription>
      </CardHeader>

      <form
        onSubmit={handleSubmit}
        className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4"
      >
        <div className="space-y-1">
          <Label htmlFor="order-exchange">Exchange</Label>
          <Select
            id="order-exchange"
            value={exchange}
            onChange={(e) => setExchange(e.target.value as Exchange)}
          >
            <option value="KRX">KRX (Korea)</option>
            <option value="NASDAQ">NASDAQ (US)</option>
            <option value="NYSE">NYSE (US)</option>
            <option value="AMEX">AMEX (US)</option>
          </Select>
        </div>

        <div className="space-y-1">
          <Label htmlFor="order-ticker">Ticker</Label>
          <Input
            id="order-ticker"
            type="text"
            value={ticker}
            onChange={(e) => setTicker(e.target.value)}
            placeholder="005930 or AAPL"
          />
        </div>

        <div className="space-y-1">
          <Label htmlFor="order-side">Side</Label>
          <Select
            id="order-side"
            value={side}
            onChange={(e) => setSide(e.target.value as OrderSide)}
          >
            <option value="buy">BUY</option>
            <option value="sell">SELL</option>
          </Select>
        </div>

        <div className="space-y-1">
          <Label htmlFor="order-kind">Order Type</Label>
          <Select
            id="order-kind"
            value={orderKind}
            onChange={(e) => setOrderKind(e.target.value as "limit" | "market")}
          >
            <option value="limit">LIMIT</option>
            <option value="market">MARKET (KRX only)</option>
          </Select>
        </div>

        <div className="space-y-1">
          <Label htmlFor="order-qty">Quantity (Decimal)</Label>
          <Input
            id="order-qty"
            type="text"
            value={quantity}
            onChange={(e) => setQuantity(e.target.value)}
            className="sl-tabular font-mono"
          />
        </div>

        {orderKind === "limit" ? (
          <div className="space-y-1">
            <Label htmlFor="order-limit-price">Limit Price (Decimal)</Label>
            <Input
              id="order-limit-price"
              type="text"
              value={limitPrice}
              onChange={(e) => setLimitPrice(e.target.value)}
              className="sl-tabular font-mono"
            />
          </div>
        ) : (
          <div className="space-y-1">
            <Label htmlFor="order-ref-price">Reference Price (Decimal)</Label>
            <Input
              id="order-ref-price"
              type="text"
              value={referencePrice}
              onChange={(e) => setReferencePrice(e.target.value)}
              className="sl-tabular font-mono"
            />
          </div>
        )}

        <div className="space-y-1 sm:col-span-2">
          <Label htmlFor="order-rationale">Rationale</Label>
          <Input
            id="order-rationale"
            type="text"
            value={rationale}
            onChange={(e) => setRationale(e.target.value)}
          />
        </div>

        <div className="flex items-end sm:col-span-2 lg:col-span-4">
          <Button type="submit" disabled={submitting}>
            {submitting ? "Submitting Intent..." : "Submit OrderIntent"}
          </Button>
        </div>
      </form>

      {error ? (
        <Alert role="alert" tone="error" className="mt-3">
          {error}
        </Alert>
      ) : null}

      {successMsg ? (
        <Alert role="status" tone="success" className="mt-3">
          {successMsg}
        </Alert>
      ) : null}
    </Card>
  );
}
