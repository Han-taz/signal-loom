"use client";

import { useState } from "react";

import {
  Alert,
  AlertDialog,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
  Button,
  Input,
  Label,
} from "@/components/ui";
import { useI18n } from "@/design-system/i18n";
import { ApiRequestError, type SignalLoomApiClient } from "@/lib/api";
import type { OrderRecord } from "@/lib/schemas";

const NONE = "none";

/** Lets the operator settle an order the broker never confirmed. The server checks the broker first. */
export function ResolveOrderDialog({ order, client, onClose, onResolved }: {
  order: OrderRecord;
  client: SignalLoomApiClient;
  onClose: () => void;
  onResolved: () => Promise<void>;
}) {
  const ko = useI18n().locale === "ko";
  const [reason, setReason] = useState("");
  const [candidates, setCandidates] = useState<string[]>([]);
  const [choice, setChoice] = useState("");
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [foundNumber, setFoundNumber] = useState<string | null>(null);
  const linked = candidates.includes(choice);

  async function confirm() {
    setPending(true);
    setError(null);
    try {
      const settled = await client.resolveOrder(order.idempotency_key, {
        reason: reason.trim(),
        broker_order_id: linked ? choice : null,
        ruled_out_broker_order_ids: choice === NONE ? candidates : [],
      });
      if (!linked && settled.broker_order_id) {
        // The broker proved the order exists, which overrides "not placed". Say so before closing.
        setFoundNumber(settled.broker_order_id);
      } else {
        onClose();
      }
      await onResolved();
    } catch (failure) {
      const listed = failure instanceof ApiRequestError && Array.isArray(failure.detail) ? failure.detail : null;
      if (listed) {
        setCandidates(listed);
        setChoice("");
      }
      setError(describeFailure(failure, ko));
    } finally {
      setPending(false);
    }
  }

  if (foundNumber) {
    return (
      <AlertDialog open onOpenChange={(open) => { if (!open) onClose(); }}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>
              {ko ? "접수된 주문이었어요" : "This order was placed"}
            </AlertDialogTitle>
            <AlertDialogDescription>
              {ko
                ? `증권사 기록에서 이 주문을 찾았어요 (주문번호 ${foundNumber}). 접수되지 않음으로 정리하지 않고 증권사 상태로 연결했어요.`
                : `The broker's records contain this order (number ${foundNumber}). It was linked to the broker's status, not closed as not placed.`}
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <Button type="button" onClick={onClose}>{ko ? "확인" : "OK"}</Button>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    );
  }

  return (
    <AlertDialog open onOpenChange={(open) => { if (!open && !pending) onClose(); }}>
      <AlertDialogContent>
        <AlertDialogHeader>
          <AlertDialogTitle>
            {ko ? "접수 여부를 직접 확인했나요?" : "Did you check whether this order was placed?"}
          </AlertDialogTitle>
          <AlertDialogDescription>
            {ko
              ? `${order.symbol.exchange}:${order.symbol.ticker} ${order.quantity}주 주문이 증권사에 접수됐는지 알 수 없어요. 증권사 앱의 주문 내역에서 확인한 뒤 접수되지 않은 주문으로 정리하세요. 주문을 다시 보내지는 않아요.`
              : `We do not know whether the broker received ${order.quantity} × ${order.symbol.exchange}:${order.symbol.ticker}. Check the order history in your broker's app, then close it here as not placed. Nothing is sent again.`}
          </AlertDialogDescription>
        </AlertDialogHeader>

        {candidates.length > 0 && (
          <fieldset className="mt-3 space-y-2 text-sm">
            <legend className="mb-1 font-medium">
              {ko ? "증권사 주문 중 같은 주문이 있나요?" : "Is one of these broker orders the same order?"}
            </legend>
            {[...candidates, NONE].map((value) => (
              <label key={value} className="flex items-center gap-2">
                <input type="radio" name="broker-order" checked={choice === value} onChange={() => setChoice(value)} />
                {value === NONE ? (ko ? "모두 이 주문이 아니에요" : "None of them is this order") : value}
              </label>
            ))}
          </fieldset>
        )}

        <div className="mt-3 space-y-1.5">
          <Label htmlFor="resolve-order-reason">{ko ? "확인한 내용" : "What you checked"}</Label>
          <Input id="resolve-order-reason" value={reason} maxLength={256}
            placeholder={ko ? "예: 증권사 앱 주문 내역에 없음" : "e.g. Not in the broker app's order history"}
            onChange={(event) => setReason(event.target.value)} />
        </div>

        {error && <Alert role="alert" tone="error" className="mt-3">{error}</Alert>}

        <AlertDialogFooter>
          <Button type="button" variant="outline" disabled={pending} onClick={onClose}>
            {ko ? "닫기" : "Close"}
          </Button>
          <Button type="button" variant="danger" data-testid="resolve-order-confirm"
            disabled={pending || !reason.trim() || (candidates.length > 0 && !choice)}
            onClick={() => void confirm()}>
            {pending ? (ko ? "증권사 확인 중…" : "Checking the broker…")
              : linked ? (ko ? "이 주문으로 연결" : "Link this order")
                : (ko ? "접수되지 않음으로 정리" : "Close as not placed")}
          </Button>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  );
}

function describeFailure(failure: unknown, ko: boolean): string {
  switch (failure instanceof ApiRequestError ? failure.code : "") {
    case "order_may_exist_at_broker":
      return ko ? "증권사에 같은 주문일 수 있는 내역이 있어요. 아래에서 골라 주세요."
        : "The broker lists an order that may be this one. Choose below.";
    case "order_outcome_too_recent":
      return ko ? "방금 보낸 주문이라 아직 증권사에 나타날 수 있어요. 2분 뒤 다시 시도하세요."
        : "This order is so recent that the broker may still list it. Try again in two minutes.";
    case "order_not_awaiting_resolution":
      return ko ? "이미 상태가 확인된 주문이에요. 화면을 새로고침해 주세요."
        : "This order is already settled. Refresh the page.";
    default: {
      const detail = failure instanceof Error ? failure.message : String(failure);
      return ko ? `증권사에서 확인하지 못해 주문을 그대로 뒀어요. (${detail})`
        : `The order was left unchanged because the check failed. (${detail})`;
    }
  }
}
