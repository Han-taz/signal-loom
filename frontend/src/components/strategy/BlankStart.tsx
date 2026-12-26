"use client";

import { SymbolSearch } from "@/components/frame/SymbolSearch";
import { useTrading } from "@/components/frame/trading";
import { rememberSymbolName, useSymbolNames } from "@/components/strategy/use-symbol-names";
import { useCopy, useI18n } from "@/design-system/i18n";
import { symbolText } from "@/lib/rule-text";
import type { SymbolId } from "@/lib/schemas";
import { symbolCode, symbolKey } from "@/lib/symbols";

const COMMON: readonly SymbolId[] = [
  { exchange: "KRX", ticker: "069500" }, { exchange: "KRX", ticker: "005930" }, { exchange: "KRX", ticker: "000660" },
  { exchange: "AMEX", ticker: "SPY" }, { exchange: "NASDAQ", ticker: "QQQ" }, { exchange: "NASDAQ", ticker: "AAPL" }, { exchange: "NASDAQ", ticker: "NVDA" },
];

/** An empty strategy only needs its stock. */
export function BlankStart({ onStart }: { onStart: (symbol: SymbolId, name: string) => void }) {
  const t = useCopy();
  const ko = useI18n().locale === "ko";
  const { account } = useTrading();
  const held = "data" in account && account.data ? account.data.positions.map(({ symbol }) => symbol) : [];
  const common = COMMON.filter((symbol) => !held.some((other) => symbolKey(other) === symbolKey(symbol)));
  const names = useSymbolNames([...held, ...common]);

  const list = (title: string, symbols: readonly SymbolId[]) => symbols.length > 0 && (
    <section>
      <h2 className="mb-1 text-xs text-muted-foreground">{title}</h2>
      <ul className="flex flex-wrap gap-1.5">
        {symbols.map((symbol) => (
          <li key={symbolKey(symbol)}><button type="button" data-testid={`blank-${symbol.ticker}`} title={symbolCode(symbol, ko ? "ko" : "en")} onClick={() => onStart(symbol, symbolText(symbol, names, ko))}
            className="h-8 rounded-md border border-border-strong px-2.5 text-sm hover:bg-surface-elevated focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring max-[759px]:h-10">{symbolText(symbol, names, ko)}</button></li>
        ))}
      </ul>
    </section>
  );

  return (
    <div className="space-y-4 p-3">
      <div>
        <p className="mb-1 text-xs text-muted-foreground">{t("어떤 종목으로 시작할까요? 나중에 바꿀 수 있습니다", "Which stock? You can change it later")}</p>
        <SymbolSearch label={t("시작할 종목", "Stock to start with")} placeholder={t("이름, 초성 또는 코드", "Name or ticker")}
          onSelect={(symbol, name) => { if (name !== symbol.ticker) rememberSymbolName(symbol, { ko: name, en: name }); onStart(symbol, name); }} />
      </div>
      {list(t("보유 종목", "Holdings"), held)}
      {list(t("많이 쓰는 종목", "Common choices"), common)}
    </div>
  );
}
