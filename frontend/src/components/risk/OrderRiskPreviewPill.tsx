"use client";

import { ShieldAlert, ShieldCheck, ShieldQuestion } from "lucide-react";
import { useEffect, useMemo, useState } from "react";

import { decimalSign, formatMoney, percent } from "@/lib/format";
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
}

const WHOLE_POSITIVE_RE = /^[1-9]\d*$/;
const DECIMAL_POSITIVE_RE = /^(?:0\.\d*[1-9]\d*|[1-9]\d*(?:\.\d+)?)$/;

function severityClasses(severity: RiskHealthStatus): string {
  if (severity === "danger") {
    return "border-danger-border bg-danger-surface text-danger-text";
  }
  if (severity === "caution") {
    return "border-warning-border bg-warning-surface text-warning-text";
  }
  return "border-success-border bg-success-surface text-success-text";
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
}: OrderRiskPreviewPillProps) {
  const isKo = locale === "ko";
  const client = useMemo(() => providedClient ?? new RiskApiClient(), [providedClient]);

  const [preview, setPreview] = useState<RiskXRayPreviewResponse | null>(null);
  const [loading, setLoading] = useState(false);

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
          }
        })
        .catch(() => {
          if (!controller.signal.aborted) {
            setPreview(null);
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
    inputsValid,
    limitClean,
    orderKind,
    priceClean,
    qtyClean,
    side,
    symbol.exchange,
    tickerClean,
  ]);

  if (!inputsValid) return null;

  if (loading && !preview) {
    return (
      <div
        data-testid="order-risk-preview-loading"
        className="inline-flex items-center gap-1.5 rounded-lg border border-border bg-surface-elevated px-2.5 py-1.5 text-xs text-muted-foreground"
      >
        <ShieldQuestion size={14} />
        <span>{isKo ? "주문 위험 사전 점검 중..." : "Checking pre-order risk..."}</span>
      </div>
    );
  }

  if (!preview) return null;

  const warnings = isKo ? preview.warnings_ko : preview.warnings_en;
  const deltaSign = decimalSign(preview.worst_stress_delta_krw);

  return (
    <div
      data-testid="order-risk-preview-pill"
      data-severity={preview.severity}
      className={`space-y-1 rounded-lg border px-3 py-2 text-xs ${severityClasses(preview.severity)}`}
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
            ? isKo
              ? "주문 거절 예상 (안전 한도 초과)"
              : "Order would be rejected"
            : preview.severity === "caution"
              ? isKo
                ? "편중 주의 (사전 점검)"
                : "Concentration caution"
              : isKo
                ? "안전 한도 통과 예상"
                : "Passes active risk checks"}
        </span>
        <span className="sl-tabular text-foreground">
          {isKo ? preview.theme_label_ko : preview.theme_label_en}:{" "}
          {percent(preview.theme_weight_before)} → {percent(preview.theme_weight_after)}
        </span>
      </div>

      <div className="flex flex-wrap items-center justify-between gap-2 text-foreground sl-tabular">
        <span>
          {isKo ? "최악 폭락장 예상 손익 변화:" : "Worst-case stress delta:"}{" "}
          {deltaSign > 0 ? "+" : ""}
          {formatMoney(preview.worst_stress_delta_krw, "KRW")}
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
