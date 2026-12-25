"use client";

import { Button } from "@astryxdesign/core/Button";
import { Drawer, DrawerHeader } from "@astryxdesign/core/Drawer";
import { HStack } from "@astryxdesign/core/HStack";
import { Text } from "@astryxdesign/core/Text";
import { TextInput } from "@astryxdesign/core/TextInput";
import { VStack } from "@astryxdesign/core/VStack";
import { Loader2, ShieldAlert, ShoppingCart } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";

import { Alert, Badge } from "@/components/ui";
import { useI18n } from "@/design-system/i18n";
import {
  isDefiniteRejection,
  endedOrderReason,
  isUnresolvedOrderStatus,
  reuseUnresolvedIntent,
  settleIntent,
  unconfirmedOrderMessage,
} from "@/lib/order-status";
import { ApiRequestError, SignalLoomApiClient } from "@/lib/api";
import { decimalSign, productMoney } from "@/lib/format";
import { humanizeRiskReasons, riskRejectionMessage } from "@/lib/risk-reason";
import {
  DecimalStringSchema,
  OrderIntentRequestSchema,
  type Currency,
  type OrderRecord,
  type SymbolId,
} from "@/lib/schemas";

export interface CopyBuyTarget {
  symbol: SymbolId;
  nameKo: string;
  nameEn?: string;
  currency?: Currency;
  strategyId: string;
  subtitle?: string;
  defaultRationale?: string;
}

export interface CopyBuyDrawerProps {
  target: CopyBuyTarget | null;
  onClose: () => void;
  safetyBlocked: boolean;
  safetyReason?: string;
  apiClient?: SignalLoomApiClient;
  onSubmitted?: (order: OrderRecord) => void;
}

function resolveCurrency(target: CopyBuyTarget): Currency {
  if (target.currency) return target.currency;
  return target.symbol.exchange === "KRX" || target.symbol.exchange === "NXT"
    ? "KRW"
    : "USD";
}

function quickSharePresets(currency: Currency): readonly string[] {
  return currency === "KRW" ? ["1", "5", "10", "20"] : ["1", "3", "5", "10"];
}

export function CopyBuyDrawer({
  target,
  onClose,
  safetyBlocked,
  safetyReason,
  apiClient,
  onSubmitted,
}: CopyBuyDrawerProps) {
  const { locale } = useI18n();
  const ko = locale === "ko";
  const client = useMemo(() => apiClient ?? new SignalLoomApiClient(), [apiClient]);

  const [qty, setQty] = useState("1");
  const [limitPrice, setLimitPrice] = useState("");
  const [loadingQuote, setLoadingQuote] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [orderResult, setOrderResult] = useState<OrderRecord | null>(null);
  const [orderError, setOrderError] = useState<string | null>(null);
  const quoteAbort = useRef<AbortController | null>(null);

  const currency: Currency = target ? resolveCurrency(target) : "USD";
  const isOpen = target !== null;
  const priceEditedRef = useRef(false);

  useEffect(() => {
    quoteAbort.current?.abort();
    if (!target) {
      return;
    }

    const controller = new AbortController();
    quoteAbort.current = controller;
    priceEditedRef.current = false;
    setQty("1");
    setLimitPrice("");
    setOrderResult(null);
    setOrderError(null);
    setLoadingQuote(true);

    client
      .getQuote(target.symbol.exchange, target.symbol.ticker, controller.signal)
      .then((quote) => {
        // Never overwrite a price the user already started typing (P1-20)
        if (!controller.signal.aborted && !priceEditedRef.current && decimalSign(quote.last_price) > 0) {
          setLimitPrice(quote.last_price);
        }
      })
      .catch(() => {
        // User can still enter a limit price manually if quote lookup fails.
      })
      .finally(() => {
        if (!controller.signal.aborted) {
          setLoadingQuote(false);
        }
      });

    return () => controller.abort();
  }, [target, client]);

  const estimatedOrderValue =
    limitPrice.trim() &&
    qty.trim() &&
    DecimalStringSchema.safeParse(limitPrice.trim()).success &&
    DecimalStringSchema.safeParse(qty.trim()).success &&
    decimalSign(limitPrice.trim()) > 0 &&
    decimalSign(qty.trim()) > 0
      ? productMoney(limitPrice.trim(), qty.trim(), currency)
      : null;

  async function handleSubmit() {
    if (!target || safetyBlocked || submitting) return;
    setOrderError(null);
    setOrderResult(null);

    const strategyId = target.strategyId.slice(0, 64);
    const orderSignature = `${strategyId}:${target.symbol.exchange}:${target.symbol.ticker}:${qty.trim()}:${limitPrice.trim()}`;
    const rationale =
      target.defaultRationale ??
      (ko
        ? `스마트 머니 따라 사기: ${target.nameKo} (${target.symbol.exchange}:${target.symbol.ticker})`
        : `Smart money copy buy: ${target.nameEn ?? target.nameKo} (${target.symbol.exchange}:${target.symbol.ticker})`);

    const parsed = OrderIntentRequestSchema.safeParse({
      strategy_id: strategyId,
      run_id: `sm-copy-${target.symbol.ticker.toLowerCase()}-${Date.now()}`.slice(0, 64),
      symbol: target.symbol,
      side: "buy",
      quantity: qty.trim(),
      spec: { kind: "limit", limit_price: limitPrice.trim() },
      reference_price: limitPrice.trim(),
      rationale: rationale.slice(0, 1000),
    });
    if (!parsed.success) {
      setOrderError(
        ko
          ? "수량(양의 정수)과 지정가(양수 숫자)를 정확히 입력해 주세요."
          : "Enter a valid positive whole-share quantity and limit price.",
      );
      return;
    }

    setSubmitting(true);
    try {
      const record = await client.submitOrderIntent(reuseUnresolvedIntent(orderSignature, parsed.data));
      if (isUnresolvedOrderStatus(record.status)) {
        setOrderError(unconfirmedOrderMessage(ko));
        return;
      }
      settleIntent(orderSignature);
      const ended = endedOrderReason(record);
      if (ended) {
        setOrderError(humanizeRiskReasons(ended, { locale, currency }).join(" "));
        return;
      }
      setOrderResult(record);
      onSubmitted?.(record);
    } catch (err) {
      const uncertain = !isDefiniteRejection(err);
      if (!uncertain) settleIntent(orderSignature);
      const rejection = riskRejectionMessage(err, { locale, currency });
      if (rejection) {
        setOrderError(rejection);
        return;
      }
      const hint = ko
        ? " (중복 주문 방지를 위해 동일 주문 키를 유지합니다. 체결 동기화로 먼저 확인하세요.)"
        : " (Keeping the same order key to prevent duplicates. Sync fills before retrying.)";
      if (err instanceof ApiRequestError) {
        const detail = Array.isArray(err.detail) ? err.detail.join("; ") : err.detail;
        const base = detail ? `${err.code}: ${detail}` : `${err.code}: ${err.message}`;
        setOrderError(uncertain ? `${base}${hint}` : base);
      } else {
        const base = err instanceof Error ? err.message : String(err);
        setOrderError(`${base}${hint}`);
      }
    } finally {
      setSubmitting(false);
    }
  }

  const presets = quickSharePresets(currency);
  const displayName = target ? (ko ? target.nameKo : (target.nameEn ?? target.nameKo)) : "";

  return (
    <Drawer
      isOpen={isOpen}
      onOpenChange={(open) => {
        if (!open) onClose();
      }}
      side="end"
      width={440}
      purpose="form"
      padding={5}
      data-testid="copy-buy-drawer"
      label={
        target
          ? ko
            ? `${displayName} 따라 사기`
            : `Copy Buy ${displayName}`
          : ko
            ? "따라 사기"
            : "Copy Buy"
      }
    >
      {target && (
        <VStack gap={4}>
          <DrawerHeader
            title={
              ko
                ? `${displayName} 따라 사기`
                : `Copy Buy ${displayName}`
            }
            subtitle={`${target.symbol.exchange}:${target.symbol.ticker} · ${currency}`}
            onOpenChange={(open) => {
              if (!open) onClose();
            }}
          />

          <HStack wrap="wrap" gap={2}>
            <Badge tone="neutral">{`${target.symbol.exchange}:${target.symbol.ticker}`}</Badge>
            <Badge tone="backtest">{currency}</Badge>
            <Badge tone="paper">
              {ko ? "리스크 엔진 · Kill Switch 경유" : "Via RiskManager & Kill Switch"}
            </Badge>
          </HStack>

          {target.subtitle && (
            <Text size="sm" color="secondary">
              {target.subtitle}
            </Text>
          )}

          {safetyBlocked && (
            <Alert role="alert" tone="warning" data-testid="copy-buy-safety-blocked">
              <div className="flex items-start gap-2">
                <ShieldAlert size={16} className="mt-0.5 shrink-0" />
                <span>
                  {safetyReason ||
                    (ko
                      ? "긴급 정지(Kill Switch)가 활성화되었거나 안전 상태를 확인할 수 없어 주문이 차단되었습니다."
                      : "Trading is blocked by Kill Switch or unverified backend safety state.")}
                </span>
              </div>
            </Alert>
          )}

          <div className="rounded-lg border border-border-strong bg-canvas p-4">
            <VStack gap={3}>
              <TextInput
                id="copy-buy-drawer-qty"
                inputMode="numeric"
                label={ko ? "매수 수량 (주)" : "Quantity (shares)"}
                value={qty}
                onChange={setQty}
              />

              <HStack wrap="wrap" gap={1}>
                {presets.map((preset) => (
                  <Button
                    key={preset}
                    size="sm"
                    variant={qty === preset ? "primary" : "secondary"}
                    label={ko ? `${preset}주` : `${preset} sh`}
                    onClick={() => setQty(preset)}
                  />
                ))}
              </HStack>

              <TextInput
                id="copy-buy-drawer-price"
                inputMode="decimal"
                label={
                  loadingQuote
                    ? ko
                      ? `현재가 조회 중… (${currency})`
                      : `Fetching quote… (${currency})`
                    : ko
                      ? `지정가 (${currency})`
                      : `Limit price (${currency})`
                }
                value={limitPrice}
                onChange={(val) => {
                  priceEditedRef.current = true;
                  setLimitPrice(val);
                }}
              />

              {loadingQuote && (
                <div className="flex items-center gap-1.5 text-xs text-muted-foreground">
                  <Loader2 size={13} className="animate-spin" />
                  <span>{ko ? "실시간 기준가를 불러오는 중…" : "Loading live quote…"}</span>
                </div>
              )}

              {estimatedOrderValue && (
                <div
                  data-testid="copy-buy-estimate"
                  className="flex items-center justify-between rounded-md border border-border bg-surface px-3 py-2 text-xs"
                >
                  <span className="text-muted-foreground">
                    {ko ? "예상 주문 금액 (수수료 제외)" : "Estimated notional (excl. fees)"}
                  </span>
                  <span className="sl-tabular font-mono font-semibold text-foreground">
                    {estimatedOrderValue}
                  </span>
                </div>
              )}
            </VStack>
          </div>

          <Alert tone="info">
            {ko
              ? "주문은 즉시 체결을 가정하지 않고 표준 OrderIntent(POST /api/v1/orders/intents)로 제출되어 RiskManager와 브로커 확인 상태를 그대로 표시합니다."
              : "Orders are submitted non-optimistically as OrderIntent via POST /api/v1/orders/intents and reflect backend RiskManager and broker truth."}
          </Alert>

          {orderError && (
            <Alert role="alert" tone="error" data-testid="copy-buy-drawer-error">
              {orderError}
            </Alert>
          )}

          {orderResult && (
            <Alert role="status" tone="success" data-testid="copy-buy-drawer-success">
              {ko
                ? `주문 접수 완료: ${orderResult.symbol.exchange}:${orderResult.symbol.ticker} · ${orderResult.quantity}주 · 상태 ${orderResult.status}`
                : `Order submitted: ${orderResult.symbol.exchange}:${orderResult.symbol.ticker} · ${orderResult.quantity} sh · status ${orderResult.status}`}
            </Alert>
          )}

          <HStack justify="end" gap={2}>
            <Button
              variant="secondary"
              label={ko ? "닫기" : "Close"}
              onClick={onClose}
            />
            <Button
              variant="primary"
              data-testid="copy-buy-drawer-submit"
              icon={<ShoppingCart size={15} />}
              isDisabled={safetyBlocked || submitting || !limitPrice.trim()}
              label={
                submitting
                  ? ko
                    ? "주문 제출 중…"
                    : "Submitting…"
                  : ko
                    ? `${currency} 지정가로 따라 사기`
                    : `Submit ${currency} Limit Buy`
              }
              onClick={() => void handleSubmit()}
            />
          </HStack>
        </VStack>
      )}
    </Drawer>
  );
}
