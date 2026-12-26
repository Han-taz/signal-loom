"use client";

import { useState } from "react";

import { SymbolLabel } from "@/components/frame/symbol-name";
import { useTrading } from "@/components/frame/trading";
import { Button, ConfirmDialog, Input } from "@/components/ui";
import { useCopy } from "@/design-system/i18n";
import { ApiRequestError } from "@/lib/api";
import { compareDecimal, decimalSign, subtractDecimal } from "@/lib/format";
import { stateOwnShares, type StockShares } from "@/lib/ownership";

interface OwnSharesDialogProps {
  workflowId: string;
  strategyName: string;
  stock: StockShares;
  /** Shares that other strategies surely own. */
  others: string;
  /** The strategy runs and sends orders. */
  sells: boolean;
  onClose: () => void;
  /** Reads the shares again. */
  onRefresh: () => Promise<void>;
  onDone: (shares: string) => void;
}

/** The owner says how many shares of a stock the strategy has. It shows what follows before anything is sent. */
export function OwnSharesDialog({ workflowId, strategyName, stock, others, sells, onClose, onRefresh, onDone }: OwnSharesDialogProps) {
  const { client } = useTrading();
  const t = useCopy();
  const [text, setText] = useState("");
  // The numbers stay as they were read until the server says that they changed, or a refresh in the
  // background would put another state under the answer.
  const [shown, setShown] = useState(stock);
  const [outdated, setOutdated] = useState(false);
  if (outdated && stock.state !== shown.state) {
    setShown(stock);
    setOutdated(false);
    setText("");
  }
  const { symbol, held, bought, guarded, state } = shown;
  const most = held && (compareDecimal(held, others) > 0 ? subtractDecimal(held, others) : "0");
  const shares = /^\d{1,12}$/.test(text.trim()) ? String(Number(text.trim())) : null;
  const tooMany = shares !== null && most !== null && compareDecimal(shares, most) > 0;
  const choices = [...new Set([guarded, bought])].filter((value) => most === null || compareDecimal(value, most) <= 0);
  return (
    <ConfirmDialog open onOpenChange={(open) => { if (!open) onClose(); }} confirmDisabled={shares === null || tooMany}
      title={t("이 전략의 주식이 몇 주 남았나요?", "How many shares does this strategy still have?")}
      confirmLabel={shares === null || tooMany ? t("알려주기", "State it") : t(`${shares}주라고 알려주기`, `State ${shares} shares`)}
      onConfirm={async () => {
        if (shares === null) return;
        try {
          await stateOwnShares(client, workflowId, symbol, shares, state);
        } catch (failure) {
          // Somebody traded meanwhile. The dialog stays open with the new numbers.
          if (failure instanceof ApiRequestError && failure.code === "changed_since_shown") {
            setOutdated(true);
            await onRefresh();
          }
          throw failure;
        }
        await onRefresh();
        onDone(shares);
      }}
      description={(
        <div className="space-y-1.5">
          <p className="text-foreground"><SymbolLabel symbol={symbol} /></p>
          <p>{t(`‘${strategyName}’ 전략이 산 것은 ${bought}주이고, 지금 확실한 것은 ${guarded}주입니다. 계좌에는 ${held ?? "?"}주가 있습니다.`,
            `“${strategyName}” bought ${bought} and ${guarded} are surely its own. The account holds ${held ?? "?"}.`)}</p>
          <p>{t("앱 밖에서 팔린 것이 다른 주식이었다면 산 수 그대로, 이 전략의 주식이었다면 판 만큼 빼고 적으세요.",
            "If the shares sold outside the app were others, state what it bought. If they were this strategy's, subtract them.")}</p>
        </div>
      )}>
      <div className="mt-3 space-y-3 text-sm">
        <div className="flex flex-wrap items-end gap-2">
          <label className="w-32 space-y-1 text-xs text-muted-foreground">{t("남은 주식 수", "Shares left")}
            <Input inputMode="numeric" autoComplete="off" value={text} aria-invalid={tooMany || (text !== "" && shares === null)} onChange={({ target }) => setText(target.value)} />
          </label>
          {choices.map((value) => <Button key={value} size="sm" variant="outline" onClick={() => setText(value)}>{value === bought ? t(`산 수 그대로 ${value}주`, `All it bought, ${value}`) : t(`확실한 ${value}주만`, `Only the sure ${value}`)}</Button>)}
        </div>
        {text !== "" && shares === null && <p role="alert" className="text-xs text-warning-text">{t("0 이상의 정수로 적으세요.", "Enter a whole number, 0 or more.")}</p>}
        {tooMany && <p role="alert" className="text-xs text-warning-text">{decimalSign(others) > 0
          ? t(`계좌의 ${held}주 중 ${others}주는 다른 전략이 산 주식이라 ${most}주까지 적을 수 있습니다.`, `${others} of the ${held} shares belong to other strategies, so at most ${most}.`)
          : t(`계좌에 ${held}주만 있습니다.`, `The account holds only ${held}.`)}</p>}
        {shares !== null && !tooMany && (
          <div className="rounded-md bg-surface-elevated px-3 py-2" data-testid="own-shares-effect">
            <p className="text-xs font-medium">{t("알려주면 이렇게 됩니다", "What follows")}</p>
            <ul className="mt-1 list-disc space-y-1 pl-4 text-xs text-muted-foreground">
              {shares === "0"
                ? <li>{t("이 전략은 이 종목을 더 팔지 않습니다. 사는 조건이 맞으면 다시 살 수 있습니다.", "The strategy sells none of this stock any more. It can buy again when its rule says so.")}</li>
                : <li>{t(`이 전략은 ${shares}주를 자기 주식으로 보고, 매도와 손절에서 ${shares}주까지 팝니다.`, `The strategy takes ${shares} shares for its own and sells up to ${shares}, also at its stop.`)}</li>}
              {held !== null && compareDecimal(held, shares) > 0 && <li>{t(`계좌의 나머지 ${subtractDecimal(held, shares)}주는 이 전략이 팔지도 지키지도 않습니다.`, `It neither sells nor protects the other ${subtractDecimal(held, shares)} shares.`)}</li>}
              {sells && shares !== "0" && <li>{t("지금 손절이나 파는 조건에 이미 닿아 있으면 다음 확인 때 바로 팔 수 있습니다.", "If a stop or its selling rule is already met, it can sell at the next check.")}</li>}
              {compareDecimal(shares, bought) > 0 && <li className="text-warning-text">{t(`산 수(${bought}주)보다 많습니다. 주식 분할이 아니라면 직접 산 주식까지 팔 수 있습니다.`, `That is more than the ${bought} it bought. Unless the stock was split, it can sell shares you bought.`)}</li>}
              <li>{t("앱 밖에서 또 팔면 다시 알 수 없게 됩니다.", "Another sale outside the app makes it unclear again.")}</li>
            </ul>
          </div>
        )}
      </div>
    </ConfirmDialog>
  );
}
