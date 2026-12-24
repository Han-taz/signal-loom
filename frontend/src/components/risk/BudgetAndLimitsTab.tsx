"use client";

import { Card } from "@astryxdesign/core/Card";
import { Switch } from "@astryxdesign/core/Switch";
import { Calculator, ChevronDown, History, RotateCcw, Shield, SlidersHorizontal } from "lucide-react";
import { useEffect, useMemo, useState } from "react";

import {
  Alert,
  AlertDialog,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
  Badge,
  Button,
  Input,
  Label,
  Select,
} from "@/components/ui";
import { formatMoney, parseScaled, percent } from "@/lib/format";
import type { RiskApiClient } from "@/lib/risk-api";
import type {
  LossBudgetRecommendation,
  RiskLimitsResponse,
  RiskLimitsUpdateRequest,
} from "@/lib/risk-schemas";
import type { Exchange } from "@/lib/schemas";

interface BudgetAndLimitsTabProps {
  client: RiskApiClient;
  limits: RiskLimitsResponse | null;
  onLimitsUpdated: (next: RiskLimitsResponse) => void;
  locale?: "ko" | "en";
}

interface LimitDraft {
  maxOrderKrw: string;
  maxOrderUsd: string;
  maxSymbolWeightPct: string;
  maxDailyLossPct: string;
  maxDrawdownPct: string;
  enforceMarketHours: boolean;
}

interface LimitDiffRow {
  field: string;
  label: string;
  before: string;
  after: string;
  loosened: boolean;
}

const DECIMAL_INPUT_RE = /^\d+(\.\d+)?$/;

function compareDecimals(a: string, b: string): -1 | 0 | 1 {
  const sa = parseScaled(a);
  const sb = parseScaled(b);
  const scale = Math.max(sa.scale, sb.scale);
  const va = sa.value * 10n ** BigInt(scale - sa.scale);
  const vb = sb.value * 10n ** BigInt(scale - sb.scale);
  if (va < vb) return -1;
  if (va > vb) return 1;
  return 0;
}

function ratioToPercentInput(ratio: string): string {
  const { value, scale } = parseScaled(ratio);
  const scaled = value * 100n;
  const divisor = 10n ** BigInt(scale);
  const intPart = scaled / divisor;
  const rem = scaled % divisor;
  if (rem === 0n) return intPart.toString();
  const frac = rem.toString().padStart(scale, "0").replace(/0+$/, "");
  return `${intPart.toString()}.${frac}`;
}

function percentInputToRatio(pctInput: string): string | null {
  const trimmed = pctInput.trim();
  if (!DECIMAL_INPUT_RE.test(trimmed)) return null;
  const { value, scale } = parseScaled(trimmed);
  const nextScale = scale + 2;
  const digits = value.toString().padStart(nextScale + 1, "0");
  const intPart = digits.slice(0, -nextScale);
  const fracPart = digits.slice(-nextScale).replace(/0+$/, "");
  return fracPart.length > 0 ? `${intPart}.${fracPart}` : intPart;
}

function draftFromLimits(limits: RiskLimitsResponse): LimitDraft {
  return {
    maxOrderKrw: limits.active.max_order_notional_krw,
    maxOrderUsd: limits.active.max_order_notional_usd,
    maxSymbolWeightPct: ratioToPercentInput(limits.active.max_symbol_weight),
    maxDailyLossPct: ratioToPercentInput(limits.active.max_daily_loss_pct),
    maxDrawdownPct: ratioToPercentInput(limits.active.max_drawdown_pct),
    enforceMarketHours: limits.active.enforce_market_hours,
  };
}

export function BudgetAndLimitsTab({
  client,
  limits,
  onLimitsUpdated,
  locale = "ko",
}: BudgetAndLimitsTabProps) {
  const isKo = locale === "ko";

  // --- Loss-budget reverse calculator state ---
  const [exchange, setExchange] = useState<Exchange>("KRX");
  const [ticker, setTicker] = useState("005930");
  const [entryPrice, setEntryPrice] = useState("80000");
  const [maxLossAmount, setMaxLossAmount] = useState("80000");
  const [stopLossPctInput, setStopLossPctInput] = useState("8");
  const [budgetLoading, setBudgetLoading] = useState(false);
  const [budgetError, setBudgetError] = useState<string | null>(null);
  const [budgetResult, setBudgetResult] = useState<LossBudgetRecommendation | null>(null);

  // --- Dynamic RiskLimitsEditor state (F.2 non-optimistic) ---
  const [draft, setDraft] = useState<LimitDraft | null>(() =>
    limits ? draftFromLimits(limits) : null,
  );
  const [confirmOpen, setConfirmOpen] = useState(false);
  const [confirmAction, setConfirmAction] = useState<"update" | "reset">("update");
  const [auditReason, setAuditReason] = useState("");
  const [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState<string | null>(null);
  const [saveSuccess, setSaveSuccess] = useState<string | null>(null);

  useEffect(() => {
    if (limits) {
      setDraft(draftFromLimits(limits));
    }
  }, [limits]);

  async function handleCalculateBudget(e: React.FormEvent) {
    e.preventDefault();
    setBudgetError(null);
    const stopRatio = percentInputToRatio(stopLossPctInput);
    if (!stopRatio || !DECIMAL_INPUT_RE.test(entryPrice.trim()) || !DECIMAL_INPUT_RE.test(maxLossAmount.trim())) {
      setBudgetError(
        isKo ? "매수가, 허용 손실금, 손절폭(%)을 올바른 숫자로 입력하세요." : "Enter valid positive numbers.",
      );
      return;
    }
    setBudgetLoading(true);
    try {
      const res = await client.calculateLossBudget({
        symbol: { exchange, ticker: ticker.trim().toUpperCase() },
        entry_price: entryPrice.trim(),
        max_loss_amount: maxLossAmount.trim(),
        stop_loss_pct: stopRatio,
      });
      setBudgetResult(res);
    } catch (err) {
      setBudgetError(err instanceof Error ? err.message : String(err));
    } finally {
      setBudgetLoading(false);
    }
  }

  const diffAnalysis = useMemo<{
    diffs: LimitDiffRow[];
    loosened: boolean;
    payload: RiskLimitsUpdateRequest | null;
    validationError: string | null;
  }>(() => {
    if (!limits || !draft) {
      return { diffs: [], loosened: false, payload: null, validationError: null };
    }

    const krwStr = draft.maxOrderKrw.trim();
    const usdStr = draft.maxOrderUsd.trim();
    const weightRatio = percentInputToRatio(draft.maxSymbolWeightPct);
    const dailyRatio = percentInputToRatio(draft.maxDailyLossPct);
    const drawdownRatio = percentInputToRatio(draft.maxDrawdownPct);

    if (
      !DECIMAL_INPUT_RE.test(krwStr) ||
      !DECIMAL_INPUT_RE.test(usdStr) ||
      !weightRatio ||
      !dailyRatio ||
      !drawdownRatio
    ) {
      return {
        diffs: [],
        loosened: false,
        payload: null,
        validationError: isKo ? "모든 한도 값은 양수 숫자여야 합니다." : "All limits must be valid positive numbers.",
      };
    }

    const active = limits.active;
    const diffs: LimitDiffRow[] = [];
    const payload: RiskLimitsUpdateRequest = { reason: "" };

    if (compareDecimals(krwStr, active.max_order_notional_krw) !== 0) {
      const isLoosened = compareDecimals(krwStr, active.max_order_notional_krw) > 0;
      diffs.push({
        field: "max_order_notional_krw",
        label: isKo ? "1회 최대 주문 (KRW)" : "Max order (KRW)",
        before: formatMoney(active.max_order_notional_krw, "KRW"),
        after: formatMoney(krwStr, "KRW"),
        loosened: isLoosened,
      });
      payload.max_order_notional_krw = krwStr;
    }

    if (compareDecimals(usdStr, active.max_order_notional_usd) !== 0) {
      const isLoosened = compareDecimals(usdStr, active.max_order_notional_usd) > 0;
      diffs.push({
        field: "max_order_notional_usd",
        label: isKo ? "1회 최대 주문 (USD)" : "Max order (USD)",
        before: formatMoney(active.max_order_notional_usd, "USD"),
        after: formatMoney(usdStr, "USD"),
        loosened: isLoosened,
      });
      payload.max_order_notional_usd = usdStr;
    }

    if (compareDecimals(weightRatio, active.max_symbol_weight) !== 0) {
      const isLoosened = compareDecimals(weightRatio, active.max_symbol_weight) > 0;
      diffs.push({
        field: "max_symbol_weight",
        label: isKo ? "단일 종목 최대 비중" : "Max symbol weight",
        before: percent(active.max_symbol_weight),
        after: percent(weightRatio),
        loosened: isLoosened,
      });
      payload.max_symbol_weight = weightRatio;
    }

    if (compareDecimals(dailyRatio, active.max_daily_loss_pct) !== 0) {
      const isLoosened = compareDecimals(dailyRatio, active.max_daily_loss_pct) > 0;
      diffs.push({
        field: "max_daily_loss_pct",
        label: isKo ? "일일 최대 손실 한도" : "Max daily loss",
        before: percent(active.max_daily_loss_pct),
        after: percent(dailyRatio),
        loosened: isLoosened,
      });
      payload.max_daily_loss_pct = dailyRatio;
    }

    if (compareDecimals(drawdownRatio, active.max_drawdown_pct) !== 0) {
      const isLoosened = compareDecimals(drawdownRatio, active.max_drawdown_pct) > 0;
      diffs.push({
        field: "max_drawdown_pct",
        label: isKo ? "최대 낙폭(MDD) 차단" : "Max drawdown",
        before: percent(active.max_drawdown_pct),
        after: percent(drawdownRatio),
        loosened: isLoosened,
      });
      payload.max_drawdown_pct = drawdownRatio;
    }

    if (draft.enforceMarketHours !== active.enforce_market_hours) {
      const isLoosened = active.enforce_market_hours && !draft.enforceMarketHours;
      diffs.push({
        field: "enforce_market_hours",
        label: isKo ? "정규장 시간 가드" : "Enforce market hours",
        before: active.enforce_market_hours ? "ON" : "OFF",
        after: draft.enforceMarketHours ? "ON" : "OFF",
        loosened: isLoosened,
      });
      payload.enforce_market_hours = draft.enforceMarketHours;
    }

    return {
      diffs,
      loosened: diffs.some((d) => d.loosened),
      payload,
      validationError: null,
    };
  }, [draft, isKo, limits]);

  const requiresReason = confirmAction === "update" && diffAnalysis.loosened;
  const reasonTooShort = requiresReason && auditReason.trim().length < 4;
  const nothingToSave = confirmAction === "update" && diffAnalysis.diffs.length === 0;

  async function handleConfirmSubmit() {
    if (!limits) return;
    setSaveError(null);
    setSaveSuccess(null);
    setSaving(true);
    try {
      if (confirmAction === "reset") {
        const confirmed = await client.resetRiskLimits(
          auditReason.trim() || "reset-to-defaults",
        );
        onLimitsUpdated(confirmed);
        setSaveSuccess(isKo ? "기본 안전 한도로 복원되었습니다." : "Restored default risk limits.");
      } else {
        if (!diffAnalysis.payload) return;
        const confirmed = await client.updateRiskLimits({
          ...diffAnalysis.payload,
          reason: auditReason.trim(),
        });
        onLimitsUpdated(confirmed);
        setSaveSuccess(isKo ? "안전 한도가 백엔드에 반영되었습니다." : "Risk limits saved and applied.");
      }
      setConfirmOpen(false);
      setAuditReason("");
    } catch (err) {
      setSaveError(err instanceof Error ? err.message : String(err));
    } finally {
      setSaving(false);
    }
  }

  return (
    <div className="space-y-4" data-testid="budget-and-limits-tab">
      {/* 1. Loss-budget reverse position sizing calculator */}
      <Card padding={4}>
        <h3 className="mb-1 flex items-center gap-1.5 text-sm font-semibold text-foreground">
          <Calculator size={15} className="text-accent" />
          {isKo ? "손실예산 역산 계산기 (몇 주까지 안전할까?)" : "Loss-budget reverse position sizer"}
        </h3>
        <p className="mb-3 text-xs text-muted-foreground">
          {isKo
            ? "감당 가능한 최대 손실금과 손절폭을 입력하면, 계좌 한도와 현금을 모두 반영한 안전한 매수 수량을 계산합니다."
            : "Enter your max tolerable loss and stop-loss % to compute the exact safe share quantity."}
        </p>

        <form onSubmit={(e) => void handleCalculateBudget(e)} className="space-y-3">
          <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
            <div className="space-y-1">
              <Label htmlFor="lb-exchange">{isKo ? "시장" : "Exchange"}</Label>
              <Select
                id="lb-exchange"
                value={exchange}
                onChange={(e) => setExchange(e.target.value as Exchange)}
              >
                <option value="KRX">KRX</option>
                <option value="NASDAQ">NASDAQ</option>
                <option value="NYSE">NYSE</option>
                <option value="AMEX">AMEX</option>
              </Select>
            </div>
            <div className="space-y-1">
              <Label htmlFor="lb-ticker">{isKo ? "종목 코드" : "Ticker"}</Label>
              <Input
                id="lb-ticker"
                value={ticker}
                onChange={(e) => setTicker(e.target.value)}
                placeholder="005930 / NVDA"
              />
            </div>
            <div className="space-y-1">
              <Label htmlFor="lb-entry">{isKo ? "예상 매수가" : "Entry price"}</Label>
              <Input
                id="lb-entry"
                value={entryPrice}
                onChange={(e) => setEntryPrice(e.target.value)}
                inputMode="decimal"
              />
            </div>
            <div className="space-y-1">
              <Label htmlFor="lb-stop">{isKo ? "손절폭 (%)" : "Stop loss (%)"}</Label>
              <Input
                id="lb-stop"
                value={stopLossPctInput}
                onChange={(e) => setStopLossPctInput(e.target.value)}
                inputMode="decimal"
              />
            </div>
          </div>

          <div className="flex flex-wrap items-end gap-2">
            <div className="min-w-44 flex-1 space-y-1">
              <Label htmlFor="lb-max-loss">
                {isKo
                  ? `최대 감당 손실금 (${exchange === "KRX" || exchange === "NXT" ? "KRW" : "USD"})`
                  : `Max tolerable loss (${exchange === "KRX" || exchange === "NXT" ? "KRW" : "USD"})`}
              </Label>
              <Input
                id="lb-max-loss"
                value={maxLossAmount}
                onChange={(e) => setMaxLossAmount(e.target.value)}
                inputMode="decimal"
              />
            </div>
            <Button
              type="submit"
              disabled={budgetLoading}
              data-testid="loss-budget-submit"
            >
              {budgetLoading
                ? isKo
                  ? "계산 중..."
                  : "Calculating..."
                : isKo
                  ? "안전 수량 계산"
                  : "Calculate safe qty"}
            </Button>
          </div>
        </form>

        {budgetError ? (
          <Alert role="alert" tone="error" className="mt-3">
            {budgetError}
          </Alert>
        ) : null}

        {budgetResult ? (
          <div
            data-testid="loss-budget-result"
            className="mt-3 space-y-2 rounded-lg border border-border-strong bg-surface-elevated p-3"
          >
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div>
                <div className="text-xs text-muted-foreground">
                  {isKo ? "추천 안전 매수 수량" : "Recommended safe quantity"}
                </div>
                <div className="text-lg font-bold text-foreground sl-tabular">
                  {budgetResult.recommended_qty}
                  {isKo ? "주" : " shares"}
                </div>
              </div>
              <Badge
                tone={budgetResult.binding_constraint === "loss_budget" ? "success" : "paper"}
              >
                {budgetResult.binding_constraint}
              </Badge>
            </div>
            <p className="text-xs text-foreground">
              {isKo ? budgetResult.explanation_ko : budgetResult.explanation_en}
            </p>
            <div className="grid grid-cols-2 gap-2 text-xs text-muted-foreground sm:grid-cols-4 sl-tabular">
              <div>
                {isKo ? "손실예산 기준:" : "Budget:"} {budgetResult.budget_qty}
              </div>
              <div>
                {isKo ? "1회 주문한도:" : "Order cap:"} {budgetResult.notional_cap_qty}
              </div>
              <div>
                {isKo ? "종목 비중한도:" : "Weight cap:"} {budgetResult.weight_cap_qty}
              </div>
              <div>
                {isKo ? "가용 현금한도:" : "Cash cap:"} {budgetResult.cash_cap_qty}
              </div>
            </div>
            <div className="text-xs text-muted-foreground sl-tabular">
              {isKo ? "예상 주문금" : "Notional"}:{" "}
              {formatMoney(budgetResult.estimated_notional, budgetResult.currency)} ·{" "}
              {isKo ? "손절가" : "Stop"}:{" "}
              {formatMoney(budgetResult.stop_loss_price, budgetResult.currency)}
            </div>
          </div>
        ) : null}
      </Card>

      {/* 2. Dynamic Risk Limits Editor (F.2 non-optimistic with confirmation dialog) */}
      <Card padding={4}>
        <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
          <div>
            <h3 className="flex items-center gap-1.5 text-sm font-semibold text-foreground">
              <SlidersHorizontal size={15} className="text-accent" />
              {isKo ? "안전 한도 편집기 (RiskManager)" : "Dynamic risk limits editor"}
            </h3>
            <p className="mt-0.5 text-xs text-muted-foreground">
              {isKo
                ? "한도를 완화할 때는 확인 절차와 감사 사유(4자 이상)가 필수이며, 시스템 상한선은 넘길 수 없습니다."
                : "Loosening limits requires confirmation and an audit reason (≥4 chars). Hard ceilings cannot be bypassed."}
            </p>
          </div>
          {limits ? (
            <Badge tone={limits.mode === "live" ? "live" : "paper"}>
              {limits.mode.toUpperCase()}
            </Badge>
          ) : null}
        </div>

        {!limits || !draft ? (
          <p className="text-xs text-muted-foreground">
            {isKo ? "안전 한도를 불러오는 중입니다..." : "Loading risk limits..."}
          </p>
        ) : (
          <div className="space-y-3" data-testid="risk-limits-editor">
            <div className="rounded-lg border border-border bg-canvas p-2.5 text-xs text-muted-foreground sl-tabular">
              <span className="font-semibold text-foreground">
                {isKo ? "현재 적용 중: " : "Confirmed active: "}
              </span>
              <span data-testid="active-limit-krw">
                {formatMoney(limits.active.max_order_notional_krw, "KRW")}
              </span>{" "}
              ·{" "}
              <span data-testid="active-limit-weight">
                {percent(limits.active.max_symbol_weight)}
              </span>{" "}
              ·{" "}
              <span>{percent(limits.active.max_daily_loss_pct)}</span> /{" "}
              <span>{percent(limits.active.max_drawdown_pct)}</span>
            </div>

            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <div className="space-y-1">
                <Label htmlFor="rl-max-krw">
                  {isKo ? "1회 최대 주문 (KRW)" : "Max order notional (KRW)"}
                </Label>
                <Input
                  id="rl-max-krw"
                  value={draft.maxOrderKrw}
                  onChange={(e) => setDraft({ ...draft, maxOrderKrw: e.target.value })}
                  inputMode="decimal"
                />
                <span className="text-xs text-muted-foreground sl-tabular">
                  {isKo ? "시스템 상한:" : "Ceiling:"}{" "}
                  {formatMoney(limits.hard_bounds.max_order_notional_krw_ceiling, "KRW")}
                </span>
              </div>

              <div className="space-y-1">
                <Label htmlFor="rl-max-usd">
                  {isKo ? "1회 최대 주문 (USD)" : "Max order notional (USD)"}
                </Label>
                <Input
                  id="rl-max-usd"
                  value={draft.maxOrderUsd}
                  onChange={(e) => setDraft({ ...draft, maxOrderUsd: e.target.value })}
                  inputMode="decimal"
                />
                <span className="text-xs text-muted-foreground sl-tabular">
                  {isKo ? "시스템 상한:" : "Ceiling:"}{" "}
                  {formatMoney(limits.hard_bounds.max_order_notional_usd_ceiling, "USD")}
                </span>
              </div>

              <div className="space-y-1">
                <Label htmlFor="rl-max-weight">
                  {isKo ? "단일 종목 최대 비중 (%)" : "Max symbol weight (%)"}
                </Label>
                <Input
                  id="rl-max-weight"
                  value={draft.maxSymbolWeightPct}
                  onChange={(e) => setDraft({ ...draft, maxSymbolWeightPct: e.target.value })}
                  inputMode="decimal"
                />
                <span className="text-xs text-muted-foreground sl-tabular">
                  {isKo ? "시스템 상한:" : "Ceiling:"}{" "}
                  {percent(limits.hard_bounds.max_symbol_weight_ceiling)}
                </span>
              </div>

              <div className="space-y-1">
                <Label htmlFor="rl-max-daily">
                  {isKo ? "일일 최대 손실 차단 (%)" : "Max daily loss (%)"}
                </Label>
                <Input
                  id="rl-max-daily"
                  value={draft.maxDailyLossPct}
                  onChange={(e) => setDraft({ ...draft, maxDailyLossPct: e.target.value })}
                  inputMode="decimal"
                />
                <span className="text-xs text-muted-foreground sl-tabular">
                  {isKo ? "시스템 상한:" : "Ceiling:"}{" "}
                  {percent(limits.hard_bounds.max_daily_loss_pct_ceiling)}
                </span>
              </div>

              <div className="space-y-1">
                <Label htmlFor="rl-max-mdd">
                  {isKo ? "최대 낙폭(MDD) 차단 (%)" : "Max drawdown (%)"}
                </Label>
                <Input
                  id="rl-max-mdd"
                  value={draft.maxDrawdownPct}
                  onChange={(e) => setDraft({ ...draft, maxDrawdownPct: e.target.value })}
                  inputMode="decimal"
                />
                <span className="text-xs text-muted-foreground sl-tabular">
                  {isKo ? "시스템 상한:" : "Ceiling:"}{" "}
                  {percent(limits.hard_bounds.max_drawdown_pct_ceiling)}
                </span>
              </div>

              <div className="flex items-center pt-4">
                <Switch
                  label={isKo ? "정규장 시간 가드 강제" : "Enforce regular market hours"}
                  value={draft.enforceMarketHours}
                  isDisabled={limits.hard_bounds.market_hours_locked_true}
                  disabledMessage={
                    limits.hard_bounds.market_hours_locked_true
                      ? isKo
                        ? "실전(LIVE) 모드에서는 정규장 가드를 끌 수 없습니다."
                        : "Market hours guard is locked ON in LIVE mode."
                      : undefined
                  }
                  onChange={(checked) => setDraft({ ...draft, enforceMarketHours: checked })}
                />
              </div>
            </div>

            {diffAnalysis.validationError ? (
              <Alert role="alert" tone="error">
                {diffAnalysis.validationError}
              </Alert>
            ) : null}

            {saveSuccess ? (
              <Alert tone="success">{saveSuccess}</Alert>
            ) : null}

            <div className="flex flex-wrap items-center justify-between gap-2 pt-1">
              <Button
                type="button"
                variant="outline"
                size="sm"
                disabled={!limits.has_override || saving}
                data-testid="risk-limits-reset-trigger"
                onClick={() => {
                  setSaveError(null);
                  setConfirmAction("reset");
                  setAuditReason("reset-to-defaults");
                  setConfirmOpen(true);
                }}
              >
                <RotateCcw size={14} />
                {isKo ? "기본값 복원" : "Reset defaults"}
              </Button>

              <Button
                type="button"
                variant={diffAnalysis.loosened ? "danger" : "primary"}
                size="sm"
                disabled={
                  diffAnalysis.diffs.length === 0 ||
                  Boolean(diffAnalysis.validationError) ||
                  saving
                }
                data-testid="risk-limits-save-trigger"
                onClick={() => {
                  setSaveError(null);
                  setConfirmAction("update");
                  setAuditReason("");
                  setConfirmOpen(true);
                }}
              >
                <Shield size={14} />
                {isKo ? "안전 한도 저장" : "Review & save limits"}
              </Button>
            </div>

            {/* Collapsible append-only audit history */}
            <details className="rounded-lg border border-border bg-canvas p-3" data-testid="risk-limits-audit-details">
              <summary className="flex items-center justify-between text-xs font-semibold text-foreground">
                <span className="flex items-center gap-1.5">
                  <History size={14} className="text-muted-foreground" />
                  {isKo
                    ? `한도 변경 감사 이력 (${limits.audit_history.length}건)`
                    : `Limit change audit history (${limits.audit_history.length})`}
                </span>
                <ChevronDown size={14} className="text-muted-foreground" />
              </summary>
              <div className="mt-2.5 space-y-2">
                {limits.audit_history.length === 0 ? (
                  <p className="text-xs text-muted-foreground">
                    {isKo ? "아직 한도 변경 이력이 없습니다." : "No limit changes recorded yet."}
                  </p>
                ) : (
                  limits.audit_history.map((entry) => (
                    <div
                      key={entry.audit_id}
                      className="rounded border border-border bg-surface p-2 text-xs"
                    >
                      <div className="flex flex-wrap items-center justify-between gap-1">
                        <div className="flex items-center gap-1.5">
                          <Badge tone={entry.loosened ? "paper" : "success"}>
                            {entry.action === "reset"
                              ? isKo
                                ? "복원"
                                : "Reset"
                              : entry.loosened
                                ? isKo
                                  ? "한도 완화"
                                  : "Loosened"
                                : isKo
                                  ? "한도 강화"
                                  : "Tightened"}
                          </Badge>
                          <span className="font-medium text-foreground">{entry.reason}</span>
                        </div>
                        <span className="text-muted-foreground sl-tabular">
                          {entry.changed_at_utc.slice(0, 19).replace("T", " ")} UTC
                        </span>
                      </div>
                      {entry.changed_fields.length > 0 ? (
                        <div className="mt-1 text-muted-foreground">
                          {entry.changed_fields.join(", ")}
                        </div>
                      ) : null}
                    </div>
                  ))
                )}
              </div>
            </details>
          </div>
        )}
      </Card>

      {/* Non-optimistic F.2 confirmation dialog with diff & mandatory loosening reason */}
      <AlertDialog
        open={confirmOpen}
        onOpenChange={(nextOpen) => {
          if (!saving) {
            setConfirmOpen(nextOpen);
            if (!nextOpen) setSaveError(null);
          }
        }}
      >
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>
              {confirmAction === "reset"
                ? isKo
                  ? "안전 한도를 기본값으로 복원할까요?"
                  : "Reset risk limits to defaults?"
                : diffAnalysis.loosened
                  ? isKo
                    ? "안전 한도 완화 확인"
                    : "Confirm loosening risk limits"
                  : isKo
                    ? "안전 한도 변경 확인"
                    : "Confirm risk limit update"}
            </AlertDialogTitle>
            <AlertDialogDescription>
              {confirmAction === "reset"
                ? isKo
                  ? "현재 모드의 사용자 한도 오버라이드를 삭제하고 환경 기본값으로 되돌립니다."
                  : "Deletes mode overrides and restores environment defaults."
                : diffAnalysis.loosened
                  ? isKo
                    ? "한도가 완화되면 더 큰 손실에 노출될 수 있습니다. 변경 내역을 확인하고 감사 사유(4자 이상)를 입력하세요."
                    : "Loosening limits increases capital exposure. Review the diff and enter an audit reason (≥4 chars)."
                  : isKo
                    ? "변경 사항을 백엔드 RiskManager에 즉시 적용하고 감사 이력에 기록합니다."
                    : "Applies the updated limits to RiskManager and records an audit entry."}
            </AlertDialogDescription>
          </AlertDialogHeader>

          {confirmAction === "update" && diffAnalysis.diffs.length > 0 ? (
            <div className="mt-3 space-y-1.5 rounded-lg border border-border bg-canvas p-3 text-xs">
              {diffAnalysis.diffs.map((row) => (
                <div key={row.field} className="flex items-center justify-between gap-2 sl-tabular">
                  <span className="font-medium text-foreground">{row.label}</span>
                  <span className="flex items-center gap-1.5">
                    <span className="text-muted-foreground">{row.before}</span>
                    <span>→</span>
                    <span className={row.loosened ? "font-bold text-warning-text" : "font-bold text-success-text"}>
                      {row.after}
                    </span>
                  </span>
                </div>
              ))}
            </div>
          ) : null}

          <div className="mt-3 space-y-1.5">
            <Label htmlFor="risk-limits-audit-reason">
              {requiresReason
                ? isKo
                  ? "감사 사유 (필수, 4자 이상)"
                  : "Audit reason (required, ≥4 chars)"
                : isKo
                  ? "감사 사유 (선택)"
                  : "Audit reason (optional)"}
            </Label>
            <Input
              id="risk-limits-audit-reason"
              data-testid="risk-limits-reason-input"
              value={auditReason}
              onChange={(e) => setAuditReason(e.target.value)}
              placeholder={
                isKo
                  ? "예: 모의투자 분산 전략 테스트를 위해 상향"
                  : "e.g. Paper portfolio rebalance validation"
              }
            />
            {reasonTooShort ? (
              <p className="text-xs text-warning-text" data-testid="risk-limits-reason-hint">
                {isKo
                  ? "한도 완화 시 최소 4자 이상의 사유를 입력해야 저장할 수 있습니다."
                  : "Enter at least 4 characters to loosen risk limits."}
              </p>
            ) : null}
          </div>

          {saveError ? (
            <Alert role="alert" tone="error" className="mt-3">
              {saveError}
            </Alert>
          ) : null}

          <AlertDialogFooter>
            <Button
              type="button"
              variant="outline"
              disabled={saving}
              onClick={() => {
                setConfirmOpen(false);
                setSaveError(null);
              }}
            >
              {isKo ? "취소" : "Cancel"}
            </Button>
            <Button
              type="button"
              variant={diffAnalysis.loosened ? "danger" : "primary"}
              disabled={saving || reasonTooShort || nothingToSave}
              data-testid="risk-limits-confirm-submit"
              onClick={() => void handleConfirmSubmit()}
            >
              {saving
                ? isKo
                  ? "반영 중..."
                  : "Saving..."
                : isKo
                  ? "확인 후 적용"
                  : "Confirm & apply"}
            </Button>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </div>
  );
}
