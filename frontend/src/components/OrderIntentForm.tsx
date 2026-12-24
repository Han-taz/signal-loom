"use client";

import { Badge } from "@astryxdesign/core/Badge";
import { Button } from "@astryxdesign/core/Button";
import { Grid } from "@astryxdesign/core/Grid";
import { HStack } from "@astryxdesign/core/HStack";
import { SegmentedControl, SegmentedControlItem } from "@astryxdesign/core/SegmentedControl";
import { Text } from "@astryxdesign/core/Text";
import { TextInput } from "@astryxdesign/core/TextInput";
import { VStack } from "@astryxdesign/core/VStack";
import { Minus, Plus, RefreshCw } from "lucide-react";
import { useEffect, useRef, useState, type FormEvent } from "react";

import { SymbolSearchBox } from "@/components/SymbolSearchBox";
import { COPILOT_FILL_ORDER_EVENT } from "@/components/copilot/copilot-events";
import { OrderRiskPreviewPill } from "@/components/risk/OrderRiskPreviewPill";
import { Alert, Label, Select } from "@/components/ui";
import { useI18n } from "@/design-system/i18n";
import type { OrderDraftPayload } from "@/lib/a2ui-schemas";
import { ApiRequestError, type SignalLoomApiClient } from "@/lib/api";
import { compactDecimal, decimalSign, productMoney } from "@/lib/format";
import { stockName } from "@/lib/plain-strategy";
import { riskRejectionMessage } from "@/lib/risk-reason";
import {
  DecimalStringSchema,
  OrderIntentRequestSchema,
  type Exchange,
  type OrderIntentRequest,
  type OrderSide,
  type TradingMode,
} from "@/lib/schemas";
import type { SymbolSearchItem } from "@/lib/workflow-schemas";

/** The backend accepts whole shares only (`OrderIntent.quantity`), written as `3` or `3.0`. */
function quantityProblem(raw: string, ko: boolean): string | null {
  const value = raw.trim();
  if (!value) return ko ? "수량을 입력해 주세요." : "Enter a quantity.";
  if (!DecimalStringSchema.safeParse(value).success) {
    return ko ? "수량은 숫자로만 입력해 주세요." : "Quantity must be a number.";
  }
  if (decimalSign(value) <= 0) return ko ? "수량은 1주 이상이어야 해요." : "Quantity must be at least 1 share.";
  if (compactDecimal(value).includes(".")) {
    return ko ? "수량은 1주 단위로만 주문할 수 있어요." : "Quantity must be a whole number of shares.";
  }
  return null;
}

function priceProblem(raw: string, label: string, ko: boolean): string | null {
  const value = raw.trim();
  if (!value) {
    return ko ? `${label}를 입력하거나 현재가를 불러와 주세요.` : `Enter a ${label.toLowerCase()} or load the live price.`;
  }
  if (!DecimalStringSchema.safeParse(value).success) {
    return ko ? `${label}는 쉼표 없이 숫자로만 입력해 주세요.` : `${label} must be a number without commas.`;
  }
  if (decimalSign(value) <= 0) return ko ? `${label}는 0보다 커야 해요.` : `${label} must be greater than 0.`;
  return null;
}

function tickerProblem(raw: string, ko: boolean): string | null {
  const length = raw.trim().length;
  if (length === 0) return ko ? "종목코드를 입력해 주세요." : "Enter a ticker.";
  if (length > 16) return ko ? "종목코드는 16자 이하여야 해요." : "Ticker must be 16 characters or fewer.";
  return null;
}

interface OrderIntentFormProps {
  client?: SignalLoomApiClient;
  blocked: boolean;
  mode: TradingMode | undefined;
  onSubmitIntent: (intent: OrderIntentRequest) => Promise<void>;
}

export function OrderIntentForm({ client, blocked, mode, onSubmitIntent }: OrderIntentFormProps) {
  const { messages, locale } = useI18n();
  const ko = locale === "ko";
  const t = messages.orderForm;

  const [exchange, setExchange] = useState<Exchange>("NASDAQ");
  const [ticker, setTicker] = useState("AAPL");
  const [selectedLabel, setSelectedLabel] = useState<string | null>(null);
  const [custom, setCustom] = useState(false);
  const [side, setSide] = useState<OrderSide>("buy");
  const [orderKind, setOrderKind] = useState<"limit" | "market">("limit");
  const [quantity, setQuantity] = useState("1");
  const [limitPrice, setLimitPrice] = useState("");
  const [referencePrice, setReferencePrice] = useState("");
  const [rationale, setRationale] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [quoting, setQuoting] = useState(false);
  const [quoteAsOf, setQuoteAsOf] = useState<string | null>(null);
  const quoteAbort = useRef<AbortController | null>(null);
  const quoteRevRef = useRef(0);
  // Logical order run_id lock (P0-04): stays stable across retries of the same order draft
  const draftRunIdRef = useRef<string>(`manual-${Date.now()}`);
  const lastDraftSigRef = useRef<string>("");
  const [error, setError] = useState<string | null>(null);
  const [successMsg, setSuccessMsg] = useState<string | null>(null);
  useEffect(() => () => quoteAbort.current?.abort(), []);
  useEffect(() => {
    function onFillDraft(event: Event) {
      const draft = (event as CustomEvent<OrderDraftPayload>).detail;
      if (!draft) return;
      quoteAbort.current?.abort();
      quoteRevRef.current++;
      setQuoting(false);
      setCustom(false);
      setExchange(draft.exchange);
      setTicker(draft.ticker);
      setSelectedLabel(draft.name);
      setSide(draft.side);
      setOrderKind(draft.order_kind === "market" && draft.exchange === "KRX" ? "market" : "limit");
      setQuantity(draft.quantity);
      // Always clear stale prices from previous symbol even if Copilot draft has no price (P1-20)
      if (draft.limit_price) {
        setLimitPrice(draft.limit_price);
        setReferencePrice(draft.limit_price);
      } else {
        setLimitPrice("");
        setReferencePrice("");
      }
      setQuoteAsOf(draft.quote_as_of_utc ?? null);
      draftRunIdRef.current = `manual-${Date.now()}`;
      lastDraftSigRef.current = "";
      setSuccessMsg(null);
      setError(null);
    }
    window.addEventListener(COPILOT_FILL_ORDER_EVENT, onFillDraft);
    return () => window.removeEventListener(COPILOT_FILL_ORDER_EVENT, onFillDraft);
  }, []);
  const name = selectedLabel || stockName({ exchange, ticker: ticker.trim().toUpperCase() }, locale) || "—";
  const whole = /^\d+$/.test(quantity) ? BigInt(quantity) : null;
  const currency = exchange === "KRX" ? "KRW" : "USD";
  const price = orderKind === "limit" ? limitPrice.trim() : referencePrice.trim();
  const total = [price, quantity.trim()].every((value) => DecimalStringSchema.safeParse(value).success && decimalSign(value) > 0)
    ? productMoney(price, quantity.trim(), currency) : null;
  const problems = {
    ticker: tickerProblem(ticker, ko),
    quantity: quantityProblem(quantity, ko),
    price: priceProblem(price, orderKind === "limit" ? t.limitPrice : t.referencePrice, ko),
  };
  const invalid = Object.values(problems).some((problem) => problem !== null);
  const disabled = blocked || !mode || submitting || invalid;
  // An empty or half-typed price ("410.") is a next step, not a mistake, so it is a hint rather
  // than an announced error.
  const priceFeedback = !problems.price
    ? {}
    : price && !price.endsWith(".")
      ? { status: { type: "error" as const, message: problems.price } }
      : { description: problems.price };

  function selectSymbol(nextExchange: Exchange, nextTicker: string, displayName: string | null = null) {
    quoteAbort.current?.abort();
    quoteRevRef.current++;
    setQuoting(false);
    setQuoteAsOf(null);
    setExchange(nextExchange);
    setTicker(nextTicker);
    setSelectedLabel(displayName);
    setLimitPrice("");
    setReferencePrice("");
    setOrderKind("limit");
    draftRunIdRef.current = `manual-${Date.now()}`;
    lastDraftSigRef.current = "";
    setSuccessMsg(null);
    setError(null);
  }

  function handleSearchSelect(item: SymbolSearchItem) {
    setCustom(false);
    selectSymbol(
      item.symbol.exchange,
      item.symbol.ticker,
      ko ? item.name_ko : item.name_en,
    );
  }

  async function handleLoadQuote() {
    const cleanTicker = ticker.trim().toUpperCase();
    if (!client || !cleanTicker || quoting || submitting) return;
    quoteAbort.current?.abort();
    const reqRev = ++quoteRevRef.current;
    const reqExchange = exchange;
    const reqOrderKind = orderKind;
    const controller = new AbortController();
    quoteAbort.current = controller;
    setQuoting(true);
    setError(null);
    setQuoteAsOf(null);
    try {
      const quote = await client.getQuote(reqExchange, cleanTicker, controller.signal);
      // Discard stale quote if user changed symbol or typed a price while request was in flight (P1-20)
      if (controller.signal.aborted || reqRev !== quoteRevRef.current) return;
      if (
        quote.symbol.exchange !== reqExchange ||
        quote.symbol.ticker !== cleanTicker ||
        quote.currency !== (reqExchange === "KRX" ? "KRW" : "USD") ||
        decimalSign(quote.last_price) <= 0
      ) {
        setError(ko ? "현재가를 불러오지 못했어요. 직접 가격을 입력해 주세요." : "Could not load live quote. Enter a price manually.");
        return;
      }
      if (reqOrderKind === "limit") setLimitPrice(quote.last_price);
      else setReferencePrice(quote.last_price);
      setQuoteAsOf(quote.as_of_utc);
    } catch {
      if (!controller.signal.aborted && reqRev === quoteRevRef.current) {
        setError(ko ? "현재가를 불러오지 못했어요. 직접 가격을 입력해 주세요." : "Could not load live quote. Enter a price manually.");
      }
    } finally {
      if (!controller.signal.aborted && reqRev === quoteRevRef.current) setQuoting(false);
    }
  }

  async function handleSubmit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    if (disabled || (orderKind === "market" && exchange !== "KRX")) return;
    setError(null);
    setSuccessMsg(null);

    const normalizedTicker = ticker.trim().toUpperCase();
    const effectivePrice = orderKind === "limit" ? limitPrice.trim() : referencePrice.trim();
    const draftSig = `${exchange}:${normalizedTicker}:${side}:${orderKind}:${quantity.trim()}:${effectivePrice}`;
    if (lastDraftSigRef.current && lastDraftSigRef.current !== draftSig) {
      // Only mint a fresh run_id when the user actually changed the logical order parameters (P0-04)
      draftRunIdRef.current = `manual-${Date.now()}`;
    }
    lastDraftSigRef.current = draftSig;
    const runId = draftRunIdRef.current;

    const candidate = {
      strategy_id: "manual-dashboard",
      run_id: runId,
      symbol: { exchange, ticker: normalizedTicker },
      side,
      quantity: quantity.trim(),
      spec:
        orderKind === "limit"
          ? { kind: "limit" as const, limit_price: limitPrice.trim() }
          : { kind: "market" as const },
      reference_price: effectivePrice,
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
      // Confirmed submission: rotate run_id for the next distinct order
      draftRunIdRef.current = `manual-${Date.now()}`;
      lastDraftSigRef.current = "";
      setSuccessMsg(
        `${t.submittedPrefix} (${parsed.data.symbol.exchange}:${parsed.data.symbol.ticker})`,
      );
    } catch (err) {
      const uncertainTransport =
        !(err instanceof ApiRequestError) ||
        err.status === 0 ||
        err.status === 408 ||
        err.status >= 500;
      const syncHint = ko
        ? " (중복 주문 방지를 위해 동일 주문 키를 유지합니다. 먼저 '체결 동기화'로 접수 여부를 확인하세요.)"
        : " (Keeping the same order key to prevent duplicates. Sync fills before retrying.)";
      const rejection = riskRejectionMessage(err, { locale, currency });
      if (rejection) {
        setError(rejection);
        // The server recorded this key as rejected and would replay that result forever. No order
        // reached the broker, so the next attempt is a new order with a fresh risk check.
        lastDraftSigRef.current = "";
        draftRunIdRef.current = `manual-${Date.now()}`;
      } else if (err instanceof ApiRequestError) {
        const detail = Array.isArray(err.detail)
          ? err.detail.join("; ")
          : err.detail;
        const base = detail ? `${err.code}: ${detail}` : `${err.code}: ${err.message}`;
        setError(uncertainTransport ? `${base}${syncHint}` : base);
      } else {
        const base = err instanceof Error ? err.message : t.submitFailed;
        setError(`${base}${syncHint}`);
      }
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <section className="px-5 pb-5" aria-label={t.regionLabel}>
      <Text color="secondary" size="sm">{blocked ? messages.workspace.blocked : t.description}</Text>

      <form onSubmit={handleSubmit} className="mt-4">
        <VStack gap={4}>
          <SymbolSearchBox client={client} onSelect={handleSearchSelect} />
          <HStack gap={2} align="center" justify="between" wrap="wrap" data-testid="order-selected-symbol">
            <HStack gap={2} align="center" wrap="wrap">
              <Text size="sm" color="secondary">
                {ko ? "선택된 종목" : "Selected stock"}
              </Text>
              <Badge
                variant="info"
                label={
                  ticker.trim()
                    ? name !== "—"
                      ? `${name} · ${exchange}:${ticker.trim().toUpperCase()}`
                      : `${exchange}:${ticker.trim().toUpperCase()}`
                    : ko
                      ? "종목 미선택"
                      : "No stock selected"
                }
              />
            </HStack>
            <Button
              type="button"
              size="sm"
              variant="secondary"
              data-testid="toggle-custom-ticker"
              label={
                custom
                  ? ko ? "직접 입력 닫기" : "Hide manual input"
                  : ko ? "티커 직접 입력" : "Enter ticker manually"
              }
              onClick={() => setCustom((prev) => !prev)}
            />
          </HStack>
          {custom && <Grid columns={{ minWidth: 180, max: 2 }} gap={3}>
            <VStack gap={1}>
              <Label htmlFor="order-exchange">{t.exchange}</Label>
              <Select
                id="order-exchange"
                value={exchange}
                onChange={(event) => selectSymbol(event.target.value as Exchange, "")}
              >
                <option value="KRX">{t.exchangeKrx}</option>
                <option value="NASDAQ">{t.exchangeNasdaq}</option>
                <option value="NYSE">{t.exchangeNyse}</option>
                <option value="AMEX">{t.exchangeAmex}</option>
              </Select>
            </VStack>

            <TextInput id="order-ticker" label={t.ticker} value={ticker} onChange={(value) => selectSymbol(exchange, value)}
              description={problems.ticker ?? undefined} placeholder={t.tickerPlaceholder} />
          </Grid>}
          <HStack wrap="wrap" align="center" gap={4}>
            <SegmentedControl label={t.side} value={side} onChange={(value) => setSide(value === "sell" ? "sell" : "buy")}>
              <SegmentedControlItem value="buy" label={ko ? "사기" : "Buy"} />
              <SegmentedControlItem value="sell" label={ko ? "팔기" : "Sell"} />
            </SegmentedControl>
            <HStack gap={2} wrap="wrap" align="center">
              <Button type="button" isIconOnly icon={<Minus size={16} />} label={ko ? "한 주 빼기" : "Remove one share"}
                isDisabled={whole === null || whole <= 1n} onClick={() => { if (whole && whole > 1n) setQuantity(String(whole - 1n)); }} />
              {(["1", "5", "10"]).map((amount) => <Button type="button" key={amount} variant={quantity === amount ? "primary" : "secondary"}
                label={ko ? `${amount}주` : amount === "1" ? "1 share" : `${amount} shares`} onClick={() => setQuantity(amount)} />)}
              <Button type="button" isIconOnly icon={<Plus size={16} />} label={ko ? "한 주 더하기" : "Add one share"}
                isDisabled={whole === null} onClick={() => { if (whole !== null) setQuantity(String(whole + 1n)); }} />
            </HStack>
          </HStack>
          <Grid columns={{ minWidth: 190, max: 4 }} gap={3}>
            <VStack gap={1}>
              <Label htmlFor="order-kind">{t.orderType}</Label>
              <Select
                id="order-kind"
                value={orderKind}
                onChange={(e) => setOrderKind(e.target.value as "limit" | "market")}
              >
                <option value="limit">{t.orderTypeLimit}</option>
                {exchange === "KRX" && <option value="market">{t.orderTypeMarket}</option>}
              </Select>
            </VStack>

            <TextInput id="order-qty" inputMode="decimal" label={t.quantity} value={quantity} onChange={setQuantity}
              status={problems.quantity ? { type: "error", message: problems.quantity } : undefined} />
            <VStack gap={2}>
              {orderKind === "limit" ? (
                <TextInput id="order-limit-price" inputMode="decimal" label={t.limitPrice} value={limitPrice} {...priceFeedback} onChange={(val) => { quoteRevRef.current++; setQuoteAsOf(null); setLimitPrice(val); }} />
              ) : (
                <TextInput id="order-ref-price" inputMode="decimal" label={t.referencePrice} value={referencePrice} {...priceFeedback} onChange={(val) => { quoteRevRef.current++; setQuoteAsOf(null); setReferencePrice(val); }} />
              )}
              {client && (
                <HStack align="center" gap={2} wrap="wrap">
                  <Button
                    type="button"
                    size="sm"
                    variant="secondary"
                    data-testid="load-quote-btn"
                    isDisabled={quoting || submitting || !ticker.trim()}
                    icon={<RefreshCw size={14} className={quoting ? "animate-spin" : ""} />}
                    label={quoting ? (ko ? "조회 중…" : "Loading…") : (ko ? "현재가 불러오기" : "Load live price")}
                    onClick={() => void handleLoadQuote()}
                  />
                  {quoteAsOf && <Text size="sm" color="secondary">{ko ? "현재가 반영됨" : "Live price applied"}</Text>}
                </HStack>
              )}
            </VStack>
            <TextInput id="order-rationale" label={t.rationale} value={rationale} onChange={setRationale} placeholder={t.defaultRationale} />
          </Grid>
          {ticker.trim() && (
            <OrderRiskPreviewPill
              symbol={{ exchange, ticker: ticker.trim().toUpperCase() }}
              side={side}
              quantity={quantity}
              referencePrice={orderKind === "limit" ? limitPrice : referencePrice}
              orderKind={orderKind}
              limitPrice={orderKind === "limit" ? limitPrice : null}
              locale={locale}
            />
          )}
          <HStack wrap="wrap" align="center" gap={3} justify="between">
            <Text weight="semibold" data-testid="order-preview" aria-live="polite" className="sl-tabular">
              {ko ? `${name} ${quantity || "—"}주 · ${messages.tradingMode[mode ?? "connecting"]} ${messages.orderSide[side]}`
                : `${name} · ${quantity || "—"} shares · ${messages.tradingMode[mode ?? "connecting"]} ${messages.orderSide[side]}`} · {total
                  ? (ko ? `예상 ${total.replace(" KRW", "원")} (비용 제외)` : `Est. ${total} before costs`) : currency}
            </Text>
            <fieldset disabled={disabled}>
              <Button
                type="submit"
                isDisabled={disabled}
                label={submitting ? t.submitting : t.submit}
                variant="primary"
                data-testid="submit-order-intent"
              />
            </fieldset>
          </HStack>
        </VStack>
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
