"use client";

import { Button } from "@astryxdesign/core/Button";
import { Card } from "@astryxdesign/core/Card";
import { Heading } from "@astryxdesign/core/Heading";
import { HStack } from "@astryxdesign/core/HStack";
import { Text } from "@astryxdesign/core/Text";
import { VStack } from "@astryxdesign/core/VStack";
import { BellRing, Check, Clock, X } from "lucide-react";
import { useState } from "react";

import { Alert, Badge } from "@/components/ui";
import { useI18n } from "@/design-system/i18n";
import { ApiRequestError, type SignalLoomApiClient } from "@/lib/api";
import { formatMoney, productMoney } from "@/lib/format";
import { stockName } from "@/lib/plain-strategy";
import { orderCurrency, riskRejectionMessage } from "@/lib/risk-reason";
import type { PendingApproval } from "@/lib/schemas";

interface PendingApprovalsPanelProps {
  approvals: PendingApproval[];
  blocked: boolean;
  client: SignalLoomApiClient;
  onUpdated: () => Promise<void>;
}

interface ApprovalFailure {
  message: string;
  /** Risk rejections are final for this proposal, so the card offers skipping it. */
  skippable: boolean;
}

export function PendingApprovalsPanel({
  approvals,
  blocked,
  client,
  onUpdated,
}: PendingApprovalsPanelProps) {
  const { locale, messages } = useI18n();
  const ko = locale === "ko";
  const [busyId, setBusyId] = useState<string | null>(null);
  const [failures, setFailures] = useState<Record<string, ApprovalFailure>>({});

  if (!approvals.length) return null;

  async function decide(item: PendingApproval, action: "approve" | "reject") {
    const { approval_id: id, intent } = item;
    if (busyId || (action === "approve" && blocked)) return;
    setBusyId(id);
    setFailures(({ [id]: _cleared, ...others }) => others);
    try {
      if (action === "approve") await client.approvePendingOrder(id, "dashboard_approved");
      else await client.rejectPendingOrder(id, "dashboard_declined");
      await onUpdated();
    } catch (err) {
      const rejection = riskRejectionMessage(err, {
        locale,
        currency: orderCurrency(intent.symbol),
      });
      const failure: ApprovalFailure = {
        message: rejection ?? (err instanceof Error ? err.message : messages.errors.apiReachFailed),
        skippable: err instanceof ApiRequestError && err.code === "risk_rejected",
      };
      setFailures((others) => ({ ...others, [id]: failure }));
      // The server records a rejected order, so the audit log has a new row to show.
      void onUpdated();
    } finally {
      setBusyId(null);
    }
  }

  return (
    <Card padding={5} data-testid="pending-approvals-panel">
      <section aria-label={ko ? "승인 대기 중인 주문" : "Orders awaiting approval"}>
        <VStack gap={4}>
          <HStack align="center" justify="between" wrap="wrap" gap={2}>
            <HStack align="center" gap={2}>
              <span className="sl-icon-pill bg-paper-surface text-paper">
                <BellRing size={17} />
              </span>
              <VStack gap={0}>
                <Heading level={2}>
                  {ko ? "승인 대기 중인 주문" : "Orders awaiting your approval"}
                </Heading>
                <Text size="sm" color="secondary">
                  {ko
                    ? "자동매매 전략이 신호를 포착했어요. 확인 후 승인하면 리스크 검사를 거쳐 주문돼요."
                    : "Your strategy detected a signal. Approving re-runs risk checks before submitting."}
                </Text>
              </VStack>
            </HStack>
            <Badge tone="paper">
              {ko ? `대기 ${approvals.length}건` : `${approvals.length} pending`}
            </Badge>
          </HStack>

          <div className="space-y-3">
            {approvals.map((item) => {
              const { intent } = item;
              const currency = orderCurrency(intent.symbol);
              const failure = failures[item.approval_id];
              const price =
                intent.spec.kind === "limit"
                  ? intent.spec.limit_price
                  : intent.reference_price;
              const estTotal = productMoney(price, intent.quantity, currency);
              const isBuy = intent.side === "buy";
              const isBusy = busyId === item.approval_id;
              const labelName = stockName(intent.symbol, locale);

              return (
                <div
                  key={item.approval_id}
                  data-testid={`pending-approval-${item.approval_id}`}
                  className="rounded-lg border border-paper-border bg-canvas/60 p-4"
                >
                  <HStack align="center" justify="between" wrap="wrap" gap={3}>
                    <VStack gap={1}>
                      <HStack align="center" gap={2} wrap="wrap">
                        <Text weight="semibold">
                          {labelName} ({intent.symbol.exchange}:{intent.symbol.ticker})
                        </Text>
                        <Badge tone={isBuy ? "profit" : "loss"}>
                          {messages.orderSide[intent.side]} · {messages.orderKind[intent.spec.kind]}
                        </Badge>
                        <Text weight="semibold" className="sl-tabular">
                          {ko ? `${intent.quantity}주` : `${intent.quantity} sh`} ·{" "}
                          {intent.spec.kind === "limit"
                            ? formatMoney(intent.spec.limit_price, currency)
                            : ko
                              ? `기준가 ${formatMoney(intent.reference_price, currency)}`
                              : `Ref ${formatMoney(intent.reference_price, currency)}`}
                        </Text>
                      </HStack>
                      <Text size="sm" color="secondary" className="sl-tabular">
                        {item.schedule_name} ·{" "}
                        {ko ? `예상 ${estTotal.replace(" KRW", "원")}` : `Est. ${estTotal}`}
                        {intent.rationale ? ` · ${intent.rationale}` : ""}
                      </Text>
                      <HStack align="center" gap={1}>
                        <Clock size={12} className="text-muted-foreground" />
                        <Text size="sm" color="secondary">
                          {ko ? "만료 시각" : "Expires"}:{" "}
                          <time dateTime={item.expires_at_utc}>
                            {new Date(item.expires_at_utc).toLocaleTimeString(locale)}
                          </time>
                        </Text>
                      </HStack>
                    </VStack>

                    <HStack gap={2} wrap="wrap">
                      <fieldset disabled={blocked || isBusy}>
                        <Button
                          variant="primary"
                          size="sm"
                          icon={<Check size={15} />}
                          data-testid={`approve-order-${item.approval_id}`}
                          isDisabled={blocked || isBusy}
                          label={
                            isBusy
                              ? ko
                                ? "처리 중…"
                                : "Working…"
                              : ko
                                ? "승인하고 주문하기"
                                : "Approve & submit"
                          }
                          onClick={() => void decide(item, "approve")}
                        />
                      </fieldset>
                      <Button
                        variant="secondary"
                        size="sm"
                        icon={<X size={15} />}
                        data-testid={`reject-order-${item.approval_id}`}
                        isDisabled={isBusy}
                        label={ko ? "건너뛰기" : "Decline"}
                        onClick={() => void decide(item, "reject")}
                      />
                    </HStack>
                  </HStack>
                  {failure && (
                    <Alert role="alert" tone="error" className="mt-3">
                      {failure.message}
                      {failure.skippable && (
                        <p className="mt-1">
                          {ko
                            ? "이 주문은 다시 승인해도 거절될 수 있어요. '건너뛰기'를 누르면 목록에서 정리돼요."
                            : "Approving again may be rejected again. Choose Decline to clear it from this list."}
                        </p>
                      )}
                    </Alert>
                  )}
                </div>
              );
            })}
          </div>
        </VStack>
      </section>
    </Card>
  );
}
