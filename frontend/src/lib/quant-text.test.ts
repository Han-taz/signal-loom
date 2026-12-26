import { describe, expect, it } from "vitest";

import { ApiRequestError } from "@/lib/api";
import { checkText, failureText, fallText, luckSentence, nextStep, points } from "@/lib/quant-text";
import type { QuantCheck } from "@/lib/quant";

const ko = (text: string) => text;
const check = (name: string, status: QuantCheck["status"], numbers: Record<string, string> = {}, reasons: string[] = []): QuantCheck => ({ name, status, numbers, reasons });

describe("luckSentence", () => {
  it("answers first and gives the rank behind it", () => {
    expect(luckSentence(check("luck", "pass", { p_value: "0.0125", draws: "2000" }), ko)).toEqual({ answer: "무작위로 산 것보다 나았습니다", why: "같은 거래를 날짜만 무작위로 옮긴 2,000번과 비교해 상위 1.3%입니다. 무작위로 해서 이만큼 나오는 일은 20번에 1번을 넘지 않습니다." });
    expect(luckSentence(check("luck", "fail", { p_value: "0.5", draws: "2000" }), ko).answer).toBe("운과 구별되지 않습니다");
  });
  it("compares a ranking with random picks from its own universe", () => {
    const why = luckSentence(check("luck", "weak", { p_value: "0.1", draws: "2000", members: "16", members_ahead: "4" }), ko).why;
    expect(why).toContain("같은 후보에서 무작위로 고른 2,000번");
    expect(nextStep(check("luck", "fail", { members: "16" }), false, ko)?.text).toContain("순위를 매기는 기준");
  });
  it("calls out a universe that was chosen knowing the outcome", () => {
    const found = check("luck", "fail", { p_value: "0.01", draws: "2000", members: "10", members_ahead: "9" }, ["hindsight_universe"]);
    expect(luckSentence(found, ko).answer).toBe("결과를 알고 고른 종목 묶음으로 보입니다");
    expect(luckSentence(found, ko).why).toContain("후보 10개 중 9개가 시장 지수보다 올랐습니다");
    expect(nextStep(found, false, ko)?.text).toContain("기준이 분명한 묶음");
  });
  it("claims nothing without a result", () => {
    expect(luckSentence(undefined, ko).answer).toBe("확인하는 중입니다");
    expect(luckSentence(check("luck", "not_enough_data", {}, ["luck_untested"]), ko).answer).toBe("운인지 판단할 자료가 부족합니다");
  });
});

describe("checkText", () => {
  it("names the period in which holding was better", () => {
    const numbers = { exposure: "0.05", cagr: "0.02", held_cagr: "0.01", unseen_cagr: "0.01", unseen_held_cagr: "0.03" };
    expect(checkText(check("holding", "fail", numbers), ko)).toMatch(/^안 본 기간에 보유보다 덜 벌었고, 위험도 뚜렷하게 작지 않았습니다\. 전체 기간 연 \+2\.00%\(보유 \+1\.00%\).*안 본 기간 연 \+1\.00%\(보유 \+3\.00%\)/);
  });
  it("explains free trading instead of blaming randomness", () => {
    expect(checkText(check("costs", "not_enough_data", {}, ["degenerate_baseline"]), ko)).toContain("비용을 0으로 두었을 때");
  });
});

describe("nextStep", () => {
  it("offers older prices only when the broker has them", () => {
    expect(nextStep(check("sample", "fail"), true, ko)?.step).toBe("history");
    expect(nextStep(check("sample", "fail"), false, ko)?.step).toBe("rule");
    expect(nextStep(check("costs", "pass"), true, ko)).toBeNull();
  });
});

describe("numbers", () => {
  it("never writes a minus before zero, and calls rate differences points", () => {
    expect([fallText("0"), fallText("0.0004"), fallText("0.123")]).toEqual(["0%", "0%", "-12.3%"]);
    expect([points("0.0029"), points("-0.0697")]).toEqual(["+0.29%p", "-6.97%p"]);
  });
  it("never shows an unknown code or the English message of the server", () => {
    expect(failureText(new ApiRequestError(422, "history_too_short", "x"), ko)).toContain("시작일을 앞당기세요");
    expect(failureText(new ApiRequestError(500, "new_code", "disk full"), ko)).toBe("서버에서 문제가 생겼습니다 (오류 500).");
  });
});
