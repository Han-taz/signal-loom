import { describe, expect, it } from "vitest";

import { plainFormula } from "@/lib/plain-formula";

describe("plainFormula", () => {
  it.each([
    ["volume >= 2 * sma(volume, 20)[1]", "거래량이 직전 20일 평균의 2배 이상이면", "거래량이 직전 20일 평균의 2배 미만이면"],
    ["close * volume >= 3 * sma(close * volume, 20)[1]", "거래대금이 직전 20일 평균의 3배 이상이면", "거래대금이 직전 20일 평균의 3배 미만이면"],
    ["close * volume >= 50000000000", "거래대금이 500억 이상이면", "거래대금이 500억 미만이면"],
    ["close <= 70000", "종가가 70,000 이하면", "종가가 70,000 초과면"],
    ["open >= 1.03 * close[1]", "시가가 전날 종가보다 3% 이상 높으면", "시가가 전날 종가보다 3% 넘게 높지 않으면"],
    ["close <= 0.975 * close[1]", "종가가 전날보다 2.5% 이상 내렸으면", "종가가 전날보다 2.5% 넘게 내리지 않았으면"],
    ["close > close[1]", "종가가 전날 종가 초과면", "종가가 전날 종가 이하면"],
    ["close < close[1] and close[1] < close[2] and close[2] < close[3]", "종가가 3거래일 연속 떨어졌으면", "종가가 3거래일 연속 떨어지지 않았으면"],
    ["not (close > close[1] and close[1] > close[2])", "종가가 2거래일 연속 오르지 않았으면", "종가가 2거래일 연속 올랐으면"],
  ])("%s", (expression, pass, fail) => {
    expect(plainFormula(expression, true, "pass")).toBe(pass);
    expect(plainFormula(expression, true, "fail")).toBe(fail);
  });

  it("leaves any other formula alone", () => {
    for (const other of ["close < close[1] and close[2] < close[3]", "close > sma(volume, 20)[1]", "high > 2", ""]) {
      expect(plainFormula(other, true, "pass")).toBeNull();
    }
  });
});
