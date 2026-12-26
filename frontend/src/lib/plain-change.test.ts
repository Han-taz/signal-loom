import { describe, expect, it } from "vitest";

import { plainChanges } from "@/lib/plain-change";

describe("a proposed change in plain words", () => {
  it("names blocks and settings, and folds the wiring into one line", () => {
    expect(plainChanges([
      "+ 노드 추가: guard (position_guard) · stop_loss_pct=0.07",
      "~ 노드 수정: sizer (equity_fraction: 0.10 → 0.20, order_kind: market → limit, signal_node_id: cond → guard, reentry_cooldown_bars: - → 5)",
      "- 노드 제거: ai_1 (ai_signal)",
      "+ 연결 추가: cond->guard",
      "- 연결 해제: cond->sizer",
      "~ 주문 방식 변경: APPROVAL_REQUIRED → DRY_RUN",
    ], true)).toEqual([
      "추가: 손절·익절 가드 (손절 7%)", "변경: 자산 비중 10% → 20%", "변경: 주문 종류 시장가 → 지정가", "변경: 다시 사기까지 봉 수 5", "삭제: AI 신호 검토",
      "주문 방식: 승인 후 주문 → 알림만", "블록 연결 조정",
    ]);
  });

  it("reads the English lines too", () => {
    expect(plainChanges(["+ Add node: guard (position_guard) · stop_loss_pct=0.07", "+ Connect: a->b"], false))
      .toEqual(["Add: Stop-loss / take-profit guard (stop loss 7%)", "Connections rewired"]);
  });

  it("never drops a line it cannot read", () => {
    expect(plainChanges(["? 새로운 변경: x", "~ 노드 수정: n (some_new_key: 1 → 2)", "+ 노드 추가: n (future_block)"], true))
      .toEqual(["? 새로운 변경: x", "변경: some_new_key 1 → 2", "추가: future_block"]);
  });
});
