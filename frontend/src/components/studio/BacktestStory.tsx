import { Card } from "@astryxdesign/core/Card";
import { Grid } from "@astryxdesign/core/Grid";
import { Heading } from "@astryxdesign/core/Heading";
import { HStack } from "@astryxdesign/core/HStack";
import { ProgressBar } from "@astryxdesign/core/ProgressBar";
import { Text } from "@astryxdesign/core/Text";
import { VStack } from "@astryxdesign/core/VStack";

import { EquityCurveChart } from "@/components/studio/EquityCurveChart";
import { useI18n } from "@/design-system/i18n";
import { compactDecimal, decimalSign, differenceMoney, formatMoney, parseScaled } from "@/lib/format";
import { signalEvidence, stockName, type PlainRules } from "@/lib/plain-strategy";
import type { Currency } from "@/lib/schemas";
import type { BacktestFillTiming, BacktestResult, OHLCVBar } from "@/lib/workflow-schemas";

interface StoryProps {
  result: BacktestResult;
  rules: PlainRules;
  cash: string;
  currency: Currency;
  timing: BacktestFillTiming;
  bars: OHLCVBar[];
  isRealData?: boolean;
}

export function BacktestStory({ result, rules, cash, currency, timing, bars, isRealData = false }: StoryProps) {
  const { locale } = useI18n();
  const ko = locale === "ko";
  const { metrics, fills, equity_curve: points, rejected_orders: rejected } = result;
  const krw = currency === "KRW";
  const final = krw ? metrics.final_equity_krw : metrics.final_equity_usd;
  const rate = compactDecimal(krw ? metrics.total_return_krw_pct : metrics.total_return_usd_pct);
  const loss = compactDecimal(krw ? metrics.max_drawdown_krw_pct : metrics.max_drawdown_usd_pct).replace(/^-/, "");
  const { value, scale } = parseScaled(loss);
  const unit = 10n ** BigInt(scale);
  const band = value === 0n ? 0 : value < 5n * unit ? 1 : value < 15n * unit ? 2 : 3;
  const bands = ko ? ["하락 없음", "5% 미만", "5% 이상 15% 미만", "15% 이상"] : ["No drop", "Below 5%", "5% to under 15%", "15% or more"];
  const money = (raw: string) => ko ? raw.replace(" KRW", "원") : raw;
  const drawdown = `${ko ? "최대 하락폭" : "Largest drop"} ${value ? "−" : ""}${loss}% · ${bands[band]}`;
  const positiveOutcome = decimalSign(rate) >= 0;
  return (
    <Card padding={5} data-testid="backtest-story" className="sl-tabular">
      <VStack gap={5}>
        <div className={`${positiveOutcome ? "sl-outcome-profit" : "sl-outcome-loss"} p-4`}>
          <HStack gap={3} align="center" justify="between" wrap="wrap">
            <VStack gap={1}>
              <Text size="sm" color="secondary">
                {isRealData
                  ? (ko ? "실제 KIS 일봉 시뮬레이션 결과" : "Real KIS daily simulation outcome")
                  : (ko ? "샘플 기간 시뮬레이션 결과" : "Sample period simulation outcome")}
              </Text>
              <Heading level={2}>{money(formatMoney(cash, currency))} → {money(formatMoney(final, currency))}</Heading>
            </VStack>
            <div className={`rounded-full px-3.5 py-1.5 text-sm font-bold ${positiveOutcome ? "bg-profit-surface text-profit" : "bg-loss-surface text-loss"}`}>
              {money(differenceMoney(final, cash, currency))} · {decimalSign(rate) > 0 ? "+" : ""}{rate}%
            </div>
          </HStack>
        </div>
        <Grid columns={{ minWidth: 360, max: 2 }} gap={6}>
          <VStack gap={3}>
            <ProgressBar label={drawdown} value={band} max={3} />
            <Text size="sm" color="secondary">{ko ? "이 기간에 가장 높았던 금액에서 얼마나 떨어졌는지 봐요. 미래의 손실 한도는 아니에요."
              : "This is the fall from a previous high, not a limit on future losses."}</Text>
            <EquityCurveChart points={points} currency={currency} fills={fills} />
          </VStack>
          <VStack gap={3}>
            <Heading level={3}>{ko ? "언제 왜 사고팔았나요?" : "When and why did it trade?"}</Heading>
            <Text size="sm" color="secondary">{ko ? `규칙을 바탕으로 설명해요. 신호가 나온 ${timing === "next_open" ? "다음 날 시가" : "날 종가"} 기준이에요.`
              : `Explanations use your rules. Trades use the ${timing === "next_open" ? "next open" : "same close"}.`}</Text>
            {!fills.length && <Text>{ko ? "이 기간에는 체결된 주문이 없어요." : "No orders filled during this period."}</Text>}
            <ol data-testid="trade-story" className="max-h-96 space-y-3 overflow-y-auto pr-1">
              {fills.map((fill) => {
                const buy = fill.side === "buy";
                const name = stockName(fill.symbol, locale);
                const quantity = compactDecimal(fill.quantity);
                const price = money(formatMoney(fill.fill_price, currency));
                const evidence = signalEvidence(rules, bars, fill, timing, currency, locale);
                return <li key={fill.broker_order_id} className={`rounded-lg border border-border bg-canvas/55 p-3.5 border-l-4 ${buy ? "border-l-profit" : "border-l-loss"}`}>
                  <VStack gap={1}>
                    <HStack justify="between" align="center" gap={2}>
                      <span className={`text-xs font-bold ${buy ? "text-profit" : "text-loss"}`}>
                        {buy ? (ko ? "▲ 매수" : "▲ BUY") : (ko ? "▼ 매도" : "▼ SELL")}
                      </span>
                      <Text size="sm" color="secondary">{fill.filled_at_utc.slice(0, 10)}</Text>
                    </HStack>
                    <Text weight="semibold">{ko ? `${name} ${quantity}주를 주당 ${price}에 ${buy ? "샀어요" : "팔았어요"}.`
                      : `${buy ? "Bought" : "Sold"} ${quantity} shares of ${name} at ${price}.`}</Text>
                    <Text size="sm" color="secondary">{buy ? rules.buy : rules.sell}</Text>
                    {evidence && <Text size="sm" color="secondary">{evidence}</Text>}
                    {fill.realized_pnl !== null && <Text size="sm" weight="semibold">{ko ? "실현 손익" : "Realized gain/loss"} · {money(formatMoney(fill.realized_pnl, currency))}</Text>}
                  </VStack>
                </li>;
              })}
            </ol>
            {rejected.length > 0 && <Text>{ko ? `거절된 주문 ${rejected.length}건도 있어요.` : `${rejected.length} orders were rejected.`}</Text>}
          </VStack>
        </Grid>
      </VStack>
    </Card>
  );
}
