"use client";

import { Button } from "@astryxdesign/core/Button";
import { TextInput } from "@astryxdesign/core/TextInput";
import { useState, type FormEvent } from "react";

import {
  Alert,
  Label,
  Select,
} from "@/components/ui";
import { useI18n } from "@/design-system/i18n";
import { ApiRequestError } from "@/lib/api";
import {
  OrderIntentRequestSchema,
  type Exchange,
  type OrderIntentRequest,
  type OrderSide,
} from "@/lib/schemas";

interface OrderIntentFormProps {
  blocked: boolean;
  onSubmitIntent: (intent: OrderIntentRequest) => Promise<void>;
}

export function OrderIntentForm({ blocked, onSubmitIntent }: OrderIntentFormProps) {
  const { messages } = useI18n();
  const t = messages.orderForm;

  const [exchange, setExchange] = useState<Exchange>("NASDAQ");
  const [ticker, setTicker] = useState("AAPL");
  const [side, setSide] = useState<OrderSide>("buy");
  const [orderKind, setOrderKind] = useState<"limit" | "market">("limit");
  const [quantity, setQuantity] = useState("1");
  const [limitPrice, setLimitPrice] = useState("200.00");
  const [referencePrice, setReferencePrice] = useState("200.00");
  const [rationale, setRationale] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [successMsg, setSuccessMsg] = useState<string | null>(null);

  async function handleSubmit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    if (blocked || submitting || (orderKind === "market" && exchange !== "KRX")) return;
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
      rationale: rationale.trim() || t.defaultRationale,
    };

    const parsed = OrderIntentRequestSchema.safeParse(candidate);
    if (!parsed.success) {
      setError(t.invalidFields);
      return;
    }

    setSubmitting(true);
    try {
      await onSubmitIntent(parsed.data);
      setSuccessMsg(
        `${t.submittedPrefix} (${parsed.data.symbol.exchange}:${parsed.data.symbol.ticker})`,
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
        setError(err instanceof Error ? err.message : t.submitFailed);
      }
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <section className="px-5 pb-5" aria-label={t.regionLabel}>
      <p className="mb-4 text-sm text-muted-foreground">{blocked ? messages.workspace.blocked : t.description}</p>

      <form
        onSubmit={handleSubmit}
        className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4"
      >
        <div className="space-y-1">
          <Label htmlFor="order-exchange">{t.exchange}</Label>
          <Select
            id="order-exchange"
            value={exchange}
            onChange={(event) => {
              const next = event.target.value as Exchange;
              setExchange(next);
              if (next !== "KRX") setOrderKind("limit");
              setTicker("");
              setLimitPrice("");
              setReferencePrice("");
              setSuccessMsg(null);
            }}
          >
            <option value="KRX">{t.exchangeKrx}</option>
            <option value="NASDAQ">{t.exchangeNasdaq}</option>
            <option value="NYSE">{t.exchangeNyse}</option>
            <option value="AMEX">{t.exchangeAmex}</option>
          </Select>
        </div>

        <TextInput id="order-ticker" label={t.ticker} value={ticker} onChange={setTicker} placeholder={t.tickerPlaceholder} />

        <div className="space-y-1">
          <Label htmlFor="order-side">{t.side}</Label>
          <Select
            id="order-side"
            value={side}
            onChange={(e) => setSide(e.target.value as OrderSide)}
          >
            <option value="buy">{t.sideBuy}</option>
            <option value="sell">{t.sideSell}</option>
          </Select>
        </div>

        <div className="space-y-1">
          <Label htmlFor="order-kind">{t.orderType}</Label>
          <Select
            id="order-kind"
            value={orderKind}
            onChange={(e) => setOrderKind(e.target.value as "limit" | "market")}
          >
            <option value="limit">{t.orderTypeLimit}</option>
            {exchange === "KRX" && <option value="market">{t.orderTypeMarket}</option>}
          </Select>
        </div>

        <TextInput id="order-qty" inputMode="decimal" label={t.quantity} value={quantity} onChange={setQuantity} />
        {orderKind === "limit" ? (
          <TextInput id="order-limit-price" inputMode="decimal" label={t.limitPrice} value={limitPrice} onChange={setLimitPrice} />
        ) : (
          <TextInput id="order-ref-price" inputMode="decimal" label={t.referencePrice} value={referencePrice} onChange={setReferencePrice} />
        )}
        <div className="sm:col-span-2">
          <TextInput id="order-rationale" label={t.rationale} value={rationale} onChange={setRationale} placeholder={t.defaultRationale} />
        </div>

        <fieldset disabled={blocked || submitting} className="flex items-end sm:col-span-2 lg:col-span-4">
          <Button
            type="submit"
            isDisabled={blocked || submitting}
            label={submitting ? t.submitting : t.submit}
            variant="primary"
            data-testid="submit-order-intent"
          />
        </fieldset>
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
    </section>
  );
}
