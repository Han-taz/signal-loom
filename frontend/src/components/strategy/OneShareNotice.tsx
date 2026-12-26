"use client";

import { useEffect, useMemo, useState } from "react";

import { useTrading } from "@/components/frame/trading";
import { useSymbolName } from "@/components/frame/symbol-name";
import { Alert } from "@/components/ui";
import { useCopy, useI18n } from "@/design-system/i18n";
import { formatAmount } from "@/lib/format";
import { oneShareProblem, oneShareSize, type OneShareSize, type RuleNode } from "@/lib/one-share";
import { fetchRiskLimits } from "@/lib/risk-api";
import { orderCurrency } from "@/lib/risk-reason";
import { sameSymbol, symbolKey } from "@/lib/symbols";
import { resourceData } from "@/lib/trading/resource";

/** Says that the rule can never buy, because one share costs more than one purchase may. Silent while a number is unknown. */
export function OneShareNotice({ nodes }: { nodes: readonly RuleNode[] }) {
  const size = useMemo(() => oneShareSize(nodes), [nodes]);
  return size && <Notice key={symbolKey(size.symbol)} size={size} />;
}

function Notice({ size }: { size: OneShareSize }) {
  const { account, getQuote, priceOf } = useTrading();
  const { locale } = useI18n();
  const t = useCopy();
  const { symbol } = size;
  const name = useSymbolName(symbol) ?? symbol.ticker;
  const currency = orderCurrency(symbol);
  const known = priceOf(symbol)?.price ?? null;
  const [read, setRead] = useState<string | null>(null);
  const [limit, setLimit] = useState<string | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    if (known === null) {
      getQuote(symbol, controller.signal).then(
        (quote) => { if (!controller.signal.aborted && sameSymbol(quote.symbol, symbol)) setRead(quote.last_price); },
        () => undefined,
      );
    }
    fetchRiskLimits(controller.signal).then(
      ({ active }) => { if (!controller.signal.aborted) setLimit(currency === "KRW" ? active.max_order_notional_krw : active.max_order_notional_usd); },
      () => undefined,
    );
    return () => controller.abort();
    // Read once for a stock. The price that the page already has is used when there is one.
  }, [symbol.exchange, symbol.ticker]);

  const price = known ?? read;
  const equity = resourceData(account)?.balances[currency]?.total_equity;
  const problem = price && equity ? oneShareProblem(size, price, equity, limit) : null;
  if (!problem) return null;
  const share = formatAmount(problem.price, currency, locale);
  const budget = formatAmount(problem.budget, currency, locale);
  return (
    <Alert role="status" tone="warning" className="text-xs" data-testid="one-share">
      {problem.by === "size"
        ? t(`이대로는 한 주도 사지 못합니다. ${name} 한 주는 ${share}인데, 이 규칙이 한 번에 쓰는 돈은 ${budget}입니다. 비중을 올리거나 더 싼 종목으로 바꾸세요.`,
            `This rule cannot buy a single share. One share of ${name} costs ${share}, and one purchase uses ${budget}. Raise the size or choose a cheaper stock.`)
        : t(`이대로는 한 주도 사지 못합니다. ${name} 한 주는 ${share}인데, 1회 주문 한도가 ${budget}입니다. 설정의 위험 한도에서 1회 주문 금액을 올리거나 더 싼 종목으로 바꾸세요.`,
            `This rule cannot buy a single share. One share of ${name} costs ${share}, and the limit for one order is ${budget}. Raise that limit in Settings or choose a cheaper stock.`)}
    </Alert>
  );
}
