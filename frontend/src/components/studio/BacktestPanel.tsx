"use client";

import { Play } from "lucide-react";

import { EquityCurveChart } from "@/components/studio/EquityCurveChart";
import {
  Alert,
  Badge,
  Button,
  Card,
  CardDescription,
  CardHeader,
  CardTitle,
  Input,
  Label,
  Select,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui";
import { useI18n } from "@/design-system/i18n";
import { formatMoney } from "@/lib/format";
import type {
  BacktestFillTiming,
  BacktestResult,
} from "@/lib/workflow-schemas";

interface BacktestPanelProps {
  currency: "KRW" | "USD";
  initialCashKrw: string;
  initialCashUsd: string;
  fillTiming: BacktestFillTiming;
  killSwitchSim: boolean;
  running: boolean;
  error: string | null;
  result: BacktestResult | null;
  onChangeInitialCashKrw: (val: string) => void;
  onChangeInitialCashUsd: (val: string) => void;
  onChangeFillTiming: (val: BacktestFillTiming) => void;
  onChangeKillSwitchSim: (val: boolean) => void;
  onRunBacktest: () => void;
}

export function BacktestPanel({
  currency,
  initialCashKrw,
  initialCashUsd,
  fillTiming,
  killSwitchSim,
  running,
  error,
  result,
  onChangeInitialCashKrw,
  onChangeInitialCashUsd,
  onChangeFillTiming,
  onChangeKillSwitchSim,
  onRunBacktest,
}: BacktestPanelProps) {
  const { messages } = useI18n();
  const s = messages.studio;

  const returnPct = result
    ? currency === "KRW"
      ? result.metrics.total_return_krw_pct
      : result.metrics.total_return_usd_pct
    : null;
  const mddPct = result
    ? currency === "KRW"
      ? result.metrics.max_drawdown_krw_pct
      : result.metrics.max_drawdown_usd_pct
    : null;
  const finalEquity = result
    ? currency === "KRW"
      ? result.metrics.final_equity_krw
      : result.metrics.final_equity_usd
    : null;
  const totalComm = result
    ? currency === "KRW"
      ? result.metrics.total_commission_krw
      : result.metrics.total_commission_usd
    : null;
  const totalTax = result
    ? currency === "KRW"
      ? result.metrics.total_tax_krw
      : result.metrics.total_tax_usd
    : null;

  const returnNum = returnPct !== null ? Number(returnPct) : 0;

  return (
    <Card>
      <CardHeader className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <CardTitle>{s.backtestTitle}</CardTitle>
          <CardDescription>{s.backtestDesc}</CardDescription>
        </div>
        <Button
          type="button"
          variant="primary"
          disabled={running}
          data-testid="run-backtest-btn"
          onClick={onRunBacktest}
        >
          <Play className="h-3.5 w-3.5" />
          <span>{running ? s.runningBacktest : s.runBacktest}</span>
        </Button>
      </CardHeader>

      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <div className="space-y-1">
          <Label htmlFor="bt-cash-krw">{s.initialCashKrw}</Label>
          <Input
            id="bt-cash-krw"
            value={initialCashKrw}
            onChange={(e) => onChangeInitialCashKrw(e.target.value)}
            className="sl-tabular font-mono"
          />
        </div>

        <div className="space-y-1">
          <Label htmlFor="bt-cash-usd">{s.initialCashUsd}</Label>
          <Input
            id="bt-cash-usd"
            value={initialCashUsd}
            onChange={(e) => onChangeInitialCashUsd(e.target.value)}
            className="sl-tabular font-mono"
          />
        </div>

        <div className="space-y-1">
          <Label htmlFor="bt-fill-timing">{s.fillTimingLabel}</Label>
          <Select
            id="bt-fill-timing"
            value={fillTiming}
            onChange={(e) =>
              onChangeFillTiming(e.target.value as BacktestFillTiming)
            }
          >
            <option value="next_open">{s.fillNextOpen}</option>
            <option value="same_close">{s.fillSameClose}</option>
          </Select>
        </div>

        <div className="flex items-end pb-1.5">
          <label className="flex cursor-pointer items-center gap-2 text-xs font-medium text-foreground">
            <input
              type="checkbox"
              checked={killSwitchSim}
              onChange={(e) => onChangeKillSwitchSim(e.target.checked)}
              className="h-4 w-4 accent-accent"
            />
            <span>{s.killSwitchSim}</span>
          </label>
        </div>
      </div>

      {error ? (
        <Alert role="alert" tone="error" className="mt-4">
          {error}
        </Alert>
      ) : null}

      {result ? (
        <div className="mt-5 space-y-5" data-testid="backtest-result-panel">
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
            <div className="rounded-lg border border-border bg-canvas p-3">
              <p className="text-xs font-medium text-muted-foreground">
                {s.metricReturn} ({currency})
              </p>
              <p
                data-testid="bt-total-return"
                className={`sl-tabular mt-1 font-mono text-xl font-bold ${
                  returnNum > 0
                    ? "text-profit"
                    : returnNum < 0
                      ? "text-loss"
                      : "text-foreground"
                }`}
              >
                {returnNum > 0 ? `+${returnPct}%` : `${returnPct}%`}
              </p>
              <p className="sl-tabular mt-0.5 font-mono text-xs text-muted-foreground">
                {s.metricFinalEquity}:{" "}
                {finalEquity ? formatMoney(finalEquity, currency) : "—"}
              </p>
            </div>

            <div className="rounded-lg border border-border bg-canvas p-3">
              <p className="text-xs font-medium text-muted-foreground">
                {s.metricMdd}
              </p>
              <p className="sl-tabular mt-1 font-mono text-xl font-bold text-loss">
                -{mddPct}%
              </p>
              <p className="mt-0.5 font-mono text-xs text-muted-foreground">
                bars: {result.bar_count}
              </p>
            </div>

            <div className="rounded-lg border border-border bg-canvas p-3">
              <p className="text-xs font-medium text-muted-foreground">
                {s.metricTradesWinRate}
              </p>
              <p
                data-testid="bt-total-fills"
                className="sl-tabular mt-1 font-mono text-xl font-bold text-foreground"
              >
                {result.metrics.total_fills} / {result.metrics.win_rate_pct}%
              </p>
              <p className="sl-tabular mt-0.5 font-mono text-xs text-muted-foreground">
                W:{result.metrics.winning_trades} · L:
                {result.metrics.losing_trades}
              </p>
            </div>

            <div className="rounded-lg border border-border bg-canvas p-3">
              <p className="text-xs font-medium text-muted-foreground">
                {s.metricCosts}
              </p>
              <p className="sl-tabular mt-1 font-mono text-base font-bold text-foreground">
                {totalComm ? formatMoney(totalComm, currency) : "—"}
              </p>
              <p className="sl-tabular mt-0.5 font-mono text-xs text-muted-foreground">
                Tax: {totalTax ? formatMoney(totalTax, currency) : "—"}
              </p>
            </div>
          </div>

          <EquityCurveChart points={result.equity_curve} currency={currency} />

          <div className="space-y-2">
            <h3 className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">
              {s.fillsTitle} ({result.fills.length})
            </h3>
            {result.fills.length > 0 ? (
              <Table className="text-xs">
                <TableHeader>
                  <TableRow>
                    <TableHead>{s.timestamp}</TableHead>
                    <TableHead>{messages.orderLog.symbol}</TableHead>
                    <TableHead>{messages.orderForm.side}</TableHead>
                    <TableHead className="text-right">
                      {messages.orderLog.qty}
                    </TableHead>
                    <TableHead className="text-right">{s.fillPrice}</TableHead>
                    <TableHead className="text-right">
                      {s.commissionTax}
                    </TableHead>
                    <TableHead className="pr-0 text-right">
                      {s.realizedPnl}
                    </TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {result.fills.map((fill) => {
                    const fillCurrency =
                      fill.symbol.exchange === "KRX" ||
                      fill.symbol.exchange === "NXT"
                        ? "KRW"
                        : "USD";
                    const pnlNum =
                      fill.realized_pnl !== null
                        ? Number(fill.realized_pnl)
                        : null;
                    return (
                      <TableRow key={fill.broker_order_id}>
                        <TableCell className="sl-tabular font-mono text-muted-foreground">
                          {fill.filled_at_utc.slice(0, 10)}
                        </TableCell>
                        <TableCell className="font-mono font-semibold text-foreground">
                          {fill.symbol.exchange}:{fill.symbol.ticker}
                        </TableCell>
                        <TableCell>
                          <span
                            className={
                              fill.side === "buy"
                                ? "font-semibold text-profit"
                                : "font-semibold text-loss"
                            }
                          >
                            {messages.orderSide[fill.side]}
                          </span>
                        </TableCell>
                        <TableCell className="sl-tabular text-right font-mono">
                          {fill.quantity}
                        </TableCell>
                        <TableCell className="sl-tabular text-right font-mono">
                          {formatMoney(fill.fill_price, fillCurrency)}
                        </TableCell>
                        <TableCell className="sl-tabular text-right font-mono text-muted-foreground">
                          {fill.commission} / {fill.tax}
                        </TableCell>
                        <TableCell
                          className={`sl-tabular pr-0 text-right font-mono font-semibold ${
                            pnlNum === null
                              ? "text-muted-foreground"
                              : pnlNum > 0
                                ? "text-profit"
                                : pnlNum < 0
                                  ? "text-loss"
                                  : "text-muted-foreground"
                          }`}
                        >
                          {fill.realized_pnl !== null
                            ? formatMoney(fill.realized_pnl, fillCurrency)
                            : "—"}
                        </TableCell>
                      </TableRow>
                    );
                  })}
                </TableBody>
              </Table>
            ) : (
              <p className="text-sm text-muted-foreground">{s.fillsEmpty}</p>
            )}
          </div>

          {result.rejected_orders.length > 0 ? (
            <div className="space-y-2">
              <h3 className="text-xs font-semibold uppercase tracking-wide text-danger-text">
                {s.rejectionsTitle} ({result.rejected_orders.length})
              </h3>
              <Table className="text-xs">
                <TableHeader>
                  <TableRow>
                    <TableHead>{s.timestamp}</TableHead>
                    <TableHead>{messages.orderLog.symbol}</TableHead>
                    <TableHead>{messages.orderForm.side}</TableHead>
                    <TableHead className="text-right">
                      {messages.orderLog.qty}
                    </TableHead>
                    <TableHead className="pr-0">{s.reason}</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {result.rejected_orders.map((rej, idx) => (
                    <TableRow key={`${rej.timestamp_utc}-${idx}`}>
                      <TableCell className="sl-tabular font-mono text-muted-foreground">
                        {rej.timestamp_utc.slice(0, 10)}
                      </TableCell>
                      <TableCell className="font-mono font-semibold text-foreground">
                        {rej.symbol.exchange}:{rej.symbol.ticker}
                      </TableCell>
                      <TableCell>
                        <Badge tone="danger">
                          {messages.orderSide[rej.side]}
                        </Badge>
                      </TableCell>
                      <TableCell className="sl-tabular text-right font-mono">
                        {rej.quantity}
                      </TableCell>
                      <TableCell className="pr-0 font-mono text-danger-text">
                        {rej.reason}
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </div>
          ) : null}
        </div>
      ) : (
        <p className="mt-4 text-sm text-muted-foreground">{s.backtestEmpty}</p>
      )}
    </Card>
  );
}
