"use client";

import { SymbolLabel } from "@/components/frame/symbol-name";
import { ConfirmDialog } from "@/components/ui";
import { useCopy } from "@/design-system/i18n";
import { strategySaleReason } from "@/lib/order-status";
import type { OrderRecord } from "@/lib/schemas";

interface CancelSaleDialogProps {
  order: OrderRecord;
  onClose: () => void;
  onConfirm: () => Promise<void>;
}

/** Asks before a sale of a strategy is cancelled, because the strategy then respects that for the session. */
export function CancelSaleDialog({ order, onClose, onConfirm }: CancelSaleDialogProps) {
  const t = useCopy();
  const reason = strategySaleReason(order);
  const names = {
    stop_loss: t("손절", "stop-loss"), trailing_stop: t("추적 손절", "trailing stop"),
    take_profit: t("익절", "take-profit"), rule: t("규칙에 따른 매도", "sale by its rule"),
  };
  return (
    <ConfirmDialog open onOpenChange={(open) => { if (!open) onClose(); }} onConfirm={onConfirm}
      title={reason === "stop_loss" ? t("손절을 취소할까요?", "Cancel this stop-loss?") : t("전략의 매도를 취소할까요?", "Cancel this sale?")}
      confirmLabel={t("매도 취소하기", "Cancel the sale")} dismissLabel={t("그대로 두기", "Keep it")}
      description={(
        <div className="space-y-2">
          <p><SymbolLabel symbol={order.symbol} /> {order.quantity}{t("주", " sh")} · {names[reason ?? "rule"]}</p>
          {reason === "stop_loss" ? (
            <p className="font-medium text-warning-text">{t(
              "취소하면 다음 정규장까지 이 주식을 지키는 것이 없습니다. 더 떨어져도 전략이 팔지 않습니다. 그 전에 팔려면 전략의 운용 탭에서 ‘지금 한 번 실행’을 누르거나 직접 파세요.",
              "Nothing then protects these shares until the next session. The strategy does not sell them however far they fall. To sell before that, press “Run once now” in its Run tab or sell them yourself.")}</p>
          ) : (
            <p>{reason === "trailing_stop"
              ? t("취소하면 이번 장에서는 다시 내지 않습니다. 더 급한 이유인 손절에 닿으면 그때는 팝니다.", "It is not sent again in this session, unless the more urgent stop-loss is reached.")
              : reason === "take_profit"
                ? t("취소하면 이번 장에서는 다시 내지 않습니다. 더 급한 이유인 손절이나 추적 손절에 닿으면 그때는 팝니다.", "It is not sent again in this session, unless a more urgent stop-loss or trailing stop is reached.")
                : t("취소하면 이번 장에서는 다시 내지 않습니다. 더 급한 이유인 손절, 추적 손절, 익절에 닿으면 그때는 팝니다.", "It is not sent again in this session, unless a more urgent stop-loss, trailing stop or take-profit is reached.")}{" "}
              {t("다음 정규장부터는 평소대로 판단합니다.", "From the next session on the strategy decides as usual.")}</p>
          )}
        </div>
      )} />
  );
}
