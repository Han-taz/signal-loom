import { describe, expect, it } from "vitest";

import { ApiRequestError } from "@/lib/api";
import { humanizeRiskReasons, riskRejectionMessage } from "@/lib/risk-reason";

const KO_USD = { locale: "ko", currency: "USD" } as const;
const KO_KRW = { locale: "ko", currency: "KRW" } as const;
const EN_USD = { locale: "en", currency: "USD" } as const;

describe("humanizeRiskReasons", () => {
  it.each([
    "kill_switch_active",
    "kill_switch_active (halt)",
    "kill_switch_active_pre_submit (halt)",
    "kill_switch_active_pre_post (halt)",
    "symbol_blocked:KRX:005930",
    "symbol_not_whitelisted:KRX:005930",
    "market_closed:NASDAQ",
    "order_notional_exceeds_limit:1500.5>1000",
    "missing_balance:USD",
    "daily_loss_limit_reached:0.0312>=0.03",
    "max_drawdown_reached:0.151>=0.15",
    "insufficient_cash:500>20.129",
    "non_positive_total_equity",
    "symbol_weight_exceeds_limit:0.2223541666666666666666666667>0.20",
    "insufficient_position:5>2",
    "practice_order_blocked_in_live_mode",
    "unresolved_unknown_submit_for_symbol:NASDAQ:AAPL",
    "market_order_quote_unavailable:BrokerUnavailableError",
    "macro_blackout:fomc:fomc-2026-12",
    "sleep_mode_block_all",
    "sleep_mode_capped_to_zero",
    "order_previously_rejected",
    "order_previously_cancelled",
    "order_partly_filled_then_cancelled:3",
    "limit_buy_not_touched (limit=33255.00000000, bar_low=33270)",
    "reconcile_qty_mismatch (3 != 4)",
  ])("translates the backend code %s in both languages", (raw) => {
    const [ko] = humanizeRiskReasons(raw, KO_USD);
    const [en] = humanizeRiskReasons(raw, EN_USD);
    expect(ko).toMatch(/[가-힣]/);
    expect(en).not.toMatch(/[가-힣]/);
    for (const text of [ko, en]) expect(text).not.toMatch(/[a-z]_[a-z]/);
  });

  it("rounds percentages and money exactly, in the currency of the order", () => {
    expect(humanizeRiskReasons("symbol_weight_exceeds_limit:0.2223541666666666666666666667>0.20", EN_USD)).toEqual([
      "This stock would be 22.24% of your account, over the 20% single-stock limit.",
    ]);
    expect(humanizeRiskReasons("order_notional_exceeds_limit:1770000.0>1000000", KO_KRW)).toEqual([
      "1회 매수 한도를 넘어요 (주문 1,770,000원, 한도 1,000,000원).",
    ]);
    expect(humanizeRiskReasons("insufficient_cash:90071992547409931.005>20.129", EN_USD)).toEqual([
      "Order value $90,071,992,547,409,931.01 is more than your available cash of $20.13.",
    ]);
  });

  it("splits the joined audit log string but keeps free text whole", () => {
    expect(humanizeRiskReasons("kill_switch_active (halt; call me); market_closed:KRX", EN_USD)).toEqual([
      "Trading is halted, so orders are blocked (halt; call me).",
      "The Korean market is not in its regular session.",
    ]);
  });

  it.each([
    "brand_new_rule:1>2",
    "Broker said no; try later",
    "order_notional_exceeds_limit:garbage",
    "symbol_weight_exceeds_limit:1E+2>0.20",
  ])("never shows an unknown or malformed code in Korean, and keeps it in English: %s", (raw) => {
    const [ko] = humanizeRiskReasons(raw, KO_USD);
    expect(ko).toMatch(/[가-힣]/);
    expect(ko).not.toMatch(/[A-Za-z]/);
    expect(humanizeRiskReasons(raw, EN_USD)).toEqual([raw]);
  });
});

describe("riskRejectionMessage", () => {
  it("translates only risk and Kill Switch rejections", () => {
    const rejected = new ApiRequestError(422, "risk_rejected", "", ["market_closed:NASDAQ", "brand_new_rule"]);
    expect(riskRejectionMessage(rejected, KO_USD)).toBe("지금은 미국 정규장이 열려 있지 않아요. 이유가 기록되지 않았습니다.");
    expect(riskRejectionMessage(new ApiRequestError(423, "kill_switch_active", "x"), EN_USD)).toMatch(/halted/);
    expect(riskRejectionMessage(new ApiRequestError(503, "broker_unavailable", "x"), EN_USD)).toBeNull();
    expect(riskRejectionMessage(new Error("offline"), EN_USD)).toBeNull();
  });
});
