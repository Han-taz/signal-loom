import { afterEach, describe, expect, it } from "vitest";

import { rawTextIn, takeRawText } from "@/test/plain-korean";

/** The watcher sees these on purpose broken pages too, so they must not fail their own test. */
afterEach(() => { document.body.innerHTML = ""; });
const scan = (html: string) => {
  document.documentElement.lang = "en";
  document.body.innerHTML = html;
  return rawTextIn(document.body);
};

describe("the check that no raw text reaches the Korean UI", () => {
  it.each([
    "needs_user_approval", "limit_buy_not_touched (limit=33255.00000000)", "watch-2fbda4e14cc4", "APPROVAL_REQUIRED", "KRX:005930", "11:10 UTC",
    "2026-12-25T11:10:00Z", "주문 undefined주", "0.2223541666", "US Non-Farm Payrolls were released", "Unable to reach the server now",
  ])("finds %s", (text) => {
    expect(scan(`<p>${text}</p>`)).not.toEqual([]);
    expect(scan(`<button title="${text}">열기</button>`)).not.toEqual([]);
  });

  it.each([
    "삼성전자 005930", "KODEX 200 200일선 위 보유", "AAPL 나스닥", "S&P 500 (SPY)", "RSI14 47.82", "TradingView Lightweight Charts™", "2026-12-24", "<code>crosses_above</code>", "<p data-original>Fed holds rates steady at its meeting</p>",
  ])("lets %s through", (html) => {
    expect(scan(`<div>${html}</div>`)).toEqual([]);
  });

  it("watches every state a test goes through, not only the last one", async () => {
    document.documentElement.lang = "ko";
    document.body.innerHTML = "<p>dry_run_signal</p>";
    await Promise.resolve();
    document.body.innerHTML = "<p>신호만 기록</p>";
    await Promise.resolve();
    expect(takeRawText()).toHaveLength(1);
  });
});
