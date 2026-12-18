"use client";

import { Badge } from "@astryxdesign/core/Badge";
import { Button } from "@astryxdesign/core/Button";
import { Dialog, DialogHeader } from "@astryxdesign/core/Dialog";
import { HStack } from "@astryxdesign/core/HStack";
import { Layout, LayoutContent, LayoutFooter } from "@astryxdesign/core/Layout";
import { SegmentedControl, SegmentedControlItem } from "@astryxdesign/core/SegmentedControl";
import { Text } from "@astryxdesign/core/Text";
import { VStack } from "@astryxdesign/core/VStack";
import { CheckCircle2, ShieldAlert, XCircle } from "lucide-react";
import { useState } from "react";

import type { PromoteShadowEntryRequest, ShadowEntryView } from "@/lib/shadow-schemas";
import type { ExecutionPolicy } from "@/lib/workflow-schemas";

interface PromotionReviewCardProps {
  entry: ShadowEntryView | null;
  isOpen: boolean;
  isSubmitting: boolean;
  errorMessage: string | null;
  onClose: () => void;
  onConfirmPromote: (entryId: string, req: PromoteShadowEntryRequest) => Promise<void>;
}

export function PromotionReviewCard({
  entry,
  isOpen,
  isSubmitting,
  errorMessage,
  onClose,
  onConfirmPromote,
}: PromotionReviewCardProps) {
  const [targetPolicy, setTargetPolicy] = useState<ExecutionPolicy>("APPROVAL_REQUIRED");

  if (!entry) return null;

  const canPromote =
    entry.graduation.eligible &&
    entry.version_intact &&
    entry.status !== "invalidated_edited" &&
    entry.status !== "promoted";

  const handleConfirm = async () => {
    await onConfirmPromote(entry.entry_id, {
      confirm: true,
      target_policy: targetPolicy,
      interval_seconds: 300,
      market_hours_only: true,
      enable_schedule: true,
    });
  };

  return (
    <Dialog
      isOpen={isOpen}
      onOpenChange={(open) => {
        if (!open && !isSubmitting) onClose();
      }}
      width={560}
      purpose="form"
    >
      <Layout
        header={
          <DialogHeader
            title={`실전 승격 검토 · ${entry.workflow_name}`}
            onOpenChange={(open) => {
              if (!open && !isSubmitting) onClose();
            }}
          />
        }
        content={
          <LayoutContent>
            <VStack gap={4}>
              <div className="rounded-lg border border-warning-border bg-warning-surface p-3">
                <HStack gap={2} align="start">
                  <ShieldAlert className="mt-0.5 h-4 w-4 shrink-0 text-warning-text" />
                  <VStack gap={1}>
                    <Text size="sm" weight="semibold">
                      모의투자 우선 안전 원칙 (Paper-First)
                    </Text>
                    <Text type="supporting">
                      승격은 새 스케줄을 생성할 뿐이며, 현재 거래 모드(모의/실전)를 자동으로
                      전환하지 않습니다. 초기에는 승인 후 실행(APPROVAL_REQUIRED) 정책을 권장합니다.
                    </Text>
                  </VStack>
                </HStack>
              </div>

              <VStack gap={2}>
                <HStack justify="between" align="center">
                  <Text size="sm" weight="semibold">
                    결정론적 5대 승격 관문 체크리스트
                  </Text>
                  <Badge
                    variant={entry.graduation.eligible ? "success" : "warning"}
                    label={`${entry.graduation.required_passed_count} / ${entry.graduation.required_total_count} 통과`}
                  />
                </HStack>

                <div className="space-y-2 rounded-lg border border-border bg-surface p-3">
                  {entry.graduation.checks.map((check) => (
                    <div
                      key={check.gate_id}
                      data-testid={`gate-check-${check.gate_id}`}
                      className="flex items-start justify-between gap-3 border-b border-border pb-2 last:border-b-0 last:pb-0"
                    >
                      <HStack gap={2} align="start">
                        {check.passed ? (
                          <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0 text-success-text" />
                        ) : (
                          <XCircle className="mt-0.5 h-4 w-4 shrink-0 text-danger-text" />
                        )}
                        <VStack gap={0.5}>
                          <HStack gap={1.5} align="center">
                            <Text size="sm" weight="medium">
                              {check.label_ko}
                            </Text>
                            <Badge
                              variant={check.required ? "neutral" : "info"}
                              label={check.required ? "필수" : "참고"}
                            />
                          </HStack>
                          <Text type="supporting">
                            {check.detail}
                          </Text>
                        </VStack>
                      </HStack>
                      <Badge
                        variant={check.passed ? "success" : check.required ? "error" : "neutral"}
                        label={check.passed ? "통과" : check.required ? "미달" : "참고"}
                      />
                    </div>
                  ))}
                </div>
              </VStack>

              <VStack gap={2}>
                <Text size="sm" weight="semibold">
                  승격 후 실행 정책 선택
                </Text>
                <SegmentedControl
                  size="sm"
                  label="승격 실행 정책"
                  value={targetPolicy}
                  onChange={(val) => {
                    if (val === "APPROVAL_REQUIRED" || val === "AUTO") {
                      setTargetPolicy(val);
                    }
                  }}
                >
                  <SegmentedControlItem
                    value="APPROVAL_REQUIRED"
                    label="승인 후 실행 (권장)"
                  />
                  <SegmentedControlItem value="AUTO" label="자동 실행 (AUTO)" />
                </SegmentedControl>
                <Text type="supporting">
                  {targetPolicy === "APPROVAL_REQUIRED"
                    ? "신호가 발생하면 주문 승인 대기열과 알림으로 전달되며, 운영자 승인 후 주문이 실행됩니다."
                    : "Kill Switch가 꺼져 있을 때만 허용되며, RiskManager 검증을 통과한 주문이 자동 제출됩니다."}
                </Text>
              </VStack>

              {errorMessage && (
                <div
                  role="alert"
                  className="rounded-lg border border-danger-border bg-danger-surface p-3 text-xs text-danger-text"
                >
                  {errorMessage}
                </div>
              )}
            </VStack>
          </LayoutContent>
        }
        footer={
          <LayoutFooter hasDivider>
            <HStack gap={2} justify="end">
              <Button
                variant="secondary"
                label="취소"
                onClick={onClose}
                isDisabled={isSubmitting}
              />
              <Button
                variant="primary"
                label={isSubmitting ? "승격 처리 중..." : "확인하고 승격하기"}
                onClick={() => {
                  void handleConfirm();
                }}
                isDisabled={!canPromote || isSubmitting}
              />
            </HStack>
          </LayoutFooter>
        }
      />
    </Dialog>
  );
}
