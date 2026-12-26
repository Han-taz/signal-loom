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
import { describeFailure } from "@/lib/plain-error";
import type { OrderRecord } from "@/lib/schemas";
import { symbolCode } from "@/lib/symbols";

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
      setError(whyUnsettled(failure, ko));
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
              ? `${symbolCode(order.symbol, "ko")} ${order.quantity}주 주문이 증권사에 접수됐는지 알 수 없어요. 증권사 앱의 주문 내역에서 확인한 뒤 접수되지 않은 주문으로 정리하세요. 주문을 다시 보내지는 않아요.`
              : `We do not know whether the broker received ${order.quantity} × ${symbolCode(order.symbol, "en")}. Check the order history in your broker's app, then close it here as not placed. Nothing is sent again.`}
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

const EXPLAINED = new Set(["order_may_exist_at_broker", "order_outcome_too_recent", "order_not_awaiting_resolution"]);

function whyUnsettled(failure: unknown, ko: boolean): string {
  const detail = describeFailure(failure, ko ? "ko" : "en");
  if (failure instanceof ApiRequestError && EXPLAINED.has(failure.code)) return detail;
  return ko ? `증권사에서 확인하지 못해 주문을 그대로 뒀습니다. ${detail}` : `The order was left unchanged because the check failed. ${detail}`;
}
