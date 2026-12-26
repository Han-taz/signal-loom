"use client";

import { useEffect, useMemo, useState } from "react";

import { priceProblem } from "@/components/ticket/ticket-draft";
import { Button, Input, Label } from "@/components/ui";
import { useCopy, useI18n } from "@/design-system/i18n";
import { formatAmount, multiplyDecimal } from "@/lib/format";
import { describeFailure } from "@/lib/plain-error";
import { RiskApiClient } from "@/lib/risk-api";
import { orderCurrency } from "@/lib/risk-reason";
import type { LossBudgetRecommendation } from "@/lib/risk-schemas";
import type { SymbolId } from "@/lib/schemas";

interface LossSizerProps {
  symbol: SymbolId;
  /** The ticket's price. Sizing needs an entry price. */
  price: string;
  onUse: (quantity: string) => void;
  client?: RiskApiClient;
}

type Result = { kind: "idle" } | { kind: "loading" } | { kind: "ready"; data: LossBudgetRecommendation } | { kind: "error"; message: string };

/** Works out how many shares fit a loss the user can accept (server rule, whole shares). */
export function LossSizer({ symbol, price, onUse, client }: LossSizerProps) {
  const t = useCopy();
  const { locale } = useI18n();
  const api = useMemo(() => client ?? new RiskApiClient(), [client]);
  const currency = orderCurrency(symbol);
  const [loss, setLoss] = useState("");
  const [stop, setStop] = useState("5");
  const [result, setResult] = useState<Result>({ kind: "idle" });
  const { exchange, ticker } = symbol;
  const ready = !priceProblem(price) && !priceProblem(loss) && !priceProblem(stop);

  useEffect(() => {
    if (!ready) {
      setResult({ kind: "idle" });
      return;
    }
    const controller = new AbortController();
    setResult({ kind: "loading" });
    const timer = window.setTimeout(() => {
      api.calculateLossBudget({
        symbol: { exchange, ticker }, entry_price: price.trim(), max_loss_amount: loss.trim(),
        stop_loss_pct: multiplyDecimal(stop.trim(), "0.01"),
      }, controller.signal).then(
        (data) => { if (!controller.signal.aborted) setResult({ kind: "ready", data }); },
        (failure: unknown) => {
          if (!controller.signal.aborted) setResult({ kind: "error", message: describeFailure(failure) });
        },
      );
    }, 300);
    return () => {
      window.clearTimeout(timer);
      controller.abort();
    };
  }, [api, exchange, loss, price, ready, stop, ticker]);

  return (
    <div className="space-y-2 rounded-md bg-surface-elevated p-2.5">
      <div className="grid grid-cols-2 gap-2">
        <div className="space-y-1">
          <Label htmlFor="sizer-loss">{t(`잃어도 되는 금액 (${currency === "KRW" ? "원" : "$"})`, `Loss I accept (${currency})`)}</Label>
          <Input id="sizer-loss" inputMode="decimal" className="sl-tabular text-right" value={loss} onChange={(event) => setLoss(event.target.value)} />
        </div>
        <div className="space-y-1">
          <Label htmlFor="sizer-stop">{t("손절 폭 (%)", "Stop distance (%)")}</Label>
          <Input id="sizer-stop" inputMode="decimal" className="sl-tabular text-right" value={stop} onChange={(event) => setStop(event.target.value)} />
        </div>
      </div>
      <div aria-live="polite" className="sl-tabular min-h-8 text-xs text-muted-foreground">
        {result.kind === "idle" && (priceProblem(price)
          ? t("위에 가격을 먼저 입력하세요.", "Enter a price above first.")
          : t("금액과 손절 폭을 입력하면 수량을 계산합니다.", "Enter both to get a share count."))}
        {result.kind === "loading" && t("계산 중", "Calculating")}
        {result.kind === "error" && <span className="text-warning-text">{t("계산하지 못했습니다", "Could not calculate")}: {result.message}</span>}
        {result.kind === "ready" && (
          <div className="flex items-start justify-between gap-2">
            <p>
              <strong className="text-sm text-foreground">{result.data.recommended_qty}{t("주", " sh")}</strong>
              {" · "}{t("손절가", "stop")} {formatAmount(result.data.stop_loss_price, currency, locale)}
              {" · "}{t("예상 손실", "loss")} {formatAmount(result.data.estimated_max_loss, currency, locale)}
              <br />{locale === "ko" ? result.data.explanation_ko : result.data.explanation_en}
            </p>
            <Button size="sm" variant="outline" disabled={!/[1-9]/.test(result.data.recommended_qty)}
              onClick={() => onUse(result.data.recommended_qty)}>{t("이 수량 사용", "Use")}</Button>
          </div>
        )}
      </div>
    </div>
  );
}
