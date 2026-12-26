"use client";

import { ShieldAlert, ShieldCheck, ShieldQuestion } from "lucide-react";
import { useEffect, useMemo, useState } from "react";

import { decimalSign, formatAmount, percent } from "@/lib/format";
import { RiskApiClient } from "@/lib/risk-api";
import { humanizeRiskReasons, orderCurrency } from "@/lib/risk-reason";
import type { RiskHealthStatus, RiskXRayPreviewResponse } from "@/lib/risk-schemas";
import type { OrderSide, SymbolId } from "@/lib/schemas";

interface OrderRiskPreviewPillProps {
  symbol: SymbolId;
  side: OrderSide;
  quantity: string;
  referencePrice: string;
  orderKind?: "market" | "limit";
  limitPrice?: string | null;
  debounceMs?: number;
  client?: RiskApiClient;
  locale?: "ko" | "en";
  /** The server's answer depends on the halt too. A change here asks again. */
  haltState?: string;
  /** Hears why the order would be refused, and null as soon as the order changes or passes. */
  onRefusal?: (reason: string | null) => void;
}

const WHOLE_POSITIVE_RE = /^[1-9]\d*$/;
const DECIMAL_POSITIVE_RE = /^(?:0\.\d*[1-9]\d*|[1-9]\d*(?:\.\d+)?)$/;

function severityClasses(severity: RiskHealthStatus): string {
  return severity === "safe"
    ? "border-border bg-surface-elevated text-foreground"
    : "border-warning-border bg-warning-surface text-warning-text";
}

/** Names what stands in the way. A closed market or a halt is no limit that was exceeded. */
function refusalTitle(reasons: readonly string[], isKo: boolean): string {
  const every = (code: string) => reasons.length > 0 && reasons.every((reason) => reason.startsWith(code));
  if (every("market_closed")) return isKo ? "지금은 보낼 수 없습니다 (장이 닫혀 있음)" : "Cannot be sent now (market closed)";
  if (reasons.some((reason) => reason.startsWith("kill_switch_active"))) return isKo ? "보낼 수 없습니다 (전체 정지 중)" : "Cannot be sent (trading is halted)";
  if (reasons.some((reason) => reason.startsWith("market_closed"))) return isKo ? "거절됩니다 (장이 닫혀 있고 한도에도 걸림)" : "Would be refused (market closed, and a limit)";
  return isKo ? "거절됩니다 (한도에 걸림)" : "Would be refused by a limit";
}

export function OrderRiskPreviewPill({
  symbol,
  side,
  quantity,
  referencePrice,
  orderKind = "market",
  limitPrice = null,
  debounceMs = 300,
  client: providedClient,
  locale = "ko",
  haltState,
  onRefusal,
}: OrderRiskPreviewPillProps) {
  const isKo = locale === "ko";
  const client = useMemo(() => providedClient ?? new RiskApiClient(), [providedClient]);

  const [preview, setPreview] = useState<RiskXRayPreviewResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [failed, setFailed] = useState(false);

  const qtyClean = quantity.trim();
  const priceClean = referencePrice.trim();
  const limitClean = limitPrice ? limitPrice.trim() : null;
  const tickerClean = symbol.ticker.trim().toUpperCase();

  const inputsValid =
    tickerClean.length > 0 &&
    WHOLE_POSITIVE_RE.test(qtyClean) &&
    DECIMAL_POSITIVE_RE.test(priceClean) &&
    (orderKind === "market" || (limitClean !== null && DECIMAL_POSITIVE_RE.test(limitClean)));

  useEffect(() => {
    if (!inputsValid) {
      setPreview(null);
      setFailed(false);
      setLoading(false);
      return;
    }

    const controller = new AbortController();
    setLoading(true);
    const timer = window.setTimeout(() => {
      void client
        .previewOrderRisk(
          {
            symbol: { exchange: symbol.exchange, ticker: tickerClean },
            side,
            quantity: qtyClean,
            reference_price: priceClean,
            order_kind: orderKind,
            limit_price: orderKind === "limit" ? limitClean : null,
          },
          controller.signal,
        )
        .then((res) => {
          if (!controller.signal.aborted) {
            setPreview(res);
            setFailed(false);
          }
        })
        .catch(() => {
          if (!controller.signal.aborted) {
            setPreview(null);
            setFailed(true);
          }
        })
        .finally(() => {
          if (!controller.signal.aborted) {
            setLoading(false);
          }
        });
    }, debounceMs);

    return () => {
      window.clearTimeout(timer);
      controller.abort();
    };
  }, [
    client,
    debounceMs,
    haltState,
    inputsValid,
    limitClean,
    orderKind,
    priceClean,
    qtyClean,
    side,
    symbol.exchange,
    tickerClean,
  ]);

  const refusal = preview && !loading && !preview.approved
    ? humanizeRiskReasons(preview.rejection_reasons, { locale, currency: orderCurrency(symbol) })[0] ?? refusalTitle(preview.rejection_reasons, isKo)
    : null;
  useEffect(() => onRefusal?.(refusal), [onRefusal, refusal]);
  useEffect(() => () => onRefusal?.(null), [onRefusal]);

  if (!inputsValid) return null;

  if (loading && !preview) {
    return (
      <div
        data-testid="order-risk-preview-loading"
        className="flex items-center gap-1.5 rounded-md border border-border bg-surface-elevated px-2.5 py-2 text-xs text-muted-foreground"
      >
        <ShieldQuestion size={14} />
        <span>{isKo ? "한도와 위험을 확인하는 중" : "Checking pre-order risk..."}</span>
      </div>
    );
  }

  if (failed) {
    return (
      <p role="status" data-testid="order-risk-preview-failed" className="flex items-start gap-1.5 text-xs text-warning-text">
        <ShieldQuestion size={14} aria-hidden className="mt-px shrink-0" />
        {isKo
          ? "위험 사전 점검을 하지 못했습니다. 주문을 보내면 서버가 한도를 다시 검사합니다."
          : "The risk preview failed. The server still checks every limit when you send the order."}
      </p>
    );
  }

  if (!preview) return null;

  const warnings = isKo ? preview.warnings_ko : preview.warnings_en;
  const deltaSign = decimalSign(preview.worst_stress_delta_krw);

  return (
    <div
      data-testid="order-risk-preview-pill"
      data-severity={preview.severity}
      className={`space-y-1 rounded-md border px-2.5 py-2 text-xs ${severityClasses(preview.severity)}`}
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <span className="flex items-center gap-1.5 font-semibold">
          {preview.severity === "safe" ? (
            <ShieldCheck size={14} />
          ) : preview.severity === "danger" ? (
            <ShieldAlert size={14} />
          ) : (
            <ShieldQuestion size={14} />
          )}
          {!preview.approved
            ? refusalTitle(preview.rejection_reasons, isKo)
            : preview.severity === "danger"
              ? isKo
                ? "한도는 통과하지만 위험이 큽니다"
                : "Within limits, but risk is high"
              : preview.severity === "caution"
                ? isKo
                  ? "한도는 통과, 편중 주의"
                  : "Within limits, concentrated"
                : isKo
                  ? "한도를 통과합니다"
                  : "Passes active risk checks"}
        </span>
        <span className="sl-tabular text-foreground">
          {isKo ? `${preview.theme_label_ko} 분야 비중` : `Weight of ${preview.theme_label_en}`}{" "}
          {percent(preview.theme_weight_before, 1)} → {percent(preview.theme_weight_after, 1)}
        </span>
      </div>

      <div className="flex flex-wrap items-center justify-between gap-2 text-foreground sl-tabular">
        <span>
          {isKo ? "가장 나쁜 폭락 가정에서 이 주문이 더하는 손익:" : "Added in the worst crash scenario:"}{" "}
          {deltaSign > 0 ? "+" : ""}
          {formatAmount(preview.worst_stress_delta_krw, "KRW", locale)}
        </span>
      </div>

      {warnings.length > 0 ? (
        <ul className="list-disc pl-4 text-foreground">
          {warnings.map((msg) => (
            <li key={msg}>{msg}</li>
          ))}
        </ul>
      ) : null}

      {!preview.approved && preview.rejection_reasons.length > 0 ? (
        <div className="text-xs font-medium" data-testid="order-risk-preview-reasons">
          {humanizeRiskReasons(preview.rejection_reasons, {
            locale,
            currency: orderCurrency(symbol),
          }).join(" ")}
        </div>
      ) : null}
    </div>
  );
}
