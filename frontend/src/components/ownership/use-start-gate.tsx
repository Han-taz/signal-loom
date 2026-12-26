"use client";

import { useState, type ReactNode } from "react";

import { TimeCell } from "@/components/dock/cells";
import { SymbolLabel } from "@/components/frame/symbol-name";
import { ConfirmDialog } from "@/components/ui";
import { useCopy, useI18n } from "@/design-system/i18n";
import { ApiRequestError } from "@/lib/api";
import type { OutsideTrading } from "@/lib/schemas";
import { parseSymbolKey } from "@/lib/symbols";

/** Starts a strategy. `confirmed` goes to the server as `confirm_outside_trading`. */
type Start = (confirmed: boolean) => Promise<void>;
interface Question { message: string; stocks: readonly OutsideTrading[]; start: Start }

/**
 * For every action that starts a strategy. When the server answers that a stock is also traded
 * outside the app, it shows what the server saw and starts only after the owner agreed. The first
 * promise then resolves without a start, so `start` has to do its own follow-up work.
 */
export function useStartGate(): [run: (start: Start) => Promise<void>, dialog: ReactNode] {
  const [question, setQuestion] = useState<Question | null>(null);
  async function run(start: Start) {
    try {
      await start(false);
    } catch (failure) {
      if (!(failure instanceof ApiRequestError && failure.code === "outside_trading_unconfirmed")) throw failure;
      setQuestion({ message: failure.message, stocks: failure.outsideStocks, start });
    }
  }
  return [run, question && <OutsideTradingDialog question={question} onClose={() => setQuestion(null)} />];
}

function OutsideTradingDialog({ question: { message, stocks, start }, onClose }: { question: Question; onClose: () => void }) {
  const t = useCopy();
  const { locale } = useI18n();
  const seen = stocks.flatMap(({ symbol: key, orders, last_order_at_utc }) => {
    const symbol = parseSymbolKey(key);
    return symbol ? [{ symbol, orders, last_order_at_utc }] : [];
  });
  return (
    <ConfirmDialog open onOpenChange={(open) => { if (!open) onClose(); }} onConfirm={() => start(true)}
      title={seen.length > 0 ? t("앱 밖에서도 거래되는 종목입니다", "This stock is also traded outside the app") : t("앱 밖 거래를 확인하지 못했습니다", "Trades outside the app could not be checked")}
      confirmLabel={t("알고 시작하기", "Start anyway")} dismissLabel={t("시작하지 않기", "Do not start")}
      description={(
        <div className="space-y-3">
          {seen.length > 0 && (
            <ul className="divide-y divide-border rounded-md border border-border text-foreground" data-testid="outside-orders">
              {seen.map(({ symbol, orders, last_order_at_utc }) => (
                <li key={symbol.ticker} className="flex flex-wrap items-baseline justify-between gap-x-3 px-3 py-1.5">
                  <SymbolLabel symbol={symbol} />
                  <span className="sl-tabular text-xs">{t(`지난 30일 앱 밖 주문 ${orders}건, 마지막`, `${orders} outside orders in 30 days, last`)} <TimeCell iso={last_order_at_utc} /></span>
                </li>
              ))}
            </ul>
          )}
          <p>{locale === "ko" ? message : seen.length > 0
            ? "The broker's records do not say whose shares an outside sale took. After each one this strategy may sell fewer shares, so its stop may cover only a part or none. The sure solution is a separate account for this app."
            : "The broker's order list could not be read. The sure way to keep this strategy apart from other programs and your own trades is a separate account for this app."}</p>
        </div>
      )} />
  );
}
