import { describe, expect, it } from "vitest";

import cases from "@/lib/fixtures/verdict-checks.json";
import type { QuantCheck } from "@/lib/quant";
import { checkText, concentrationSentence, triesText, unseenUsage } from "@/lib/quant-text";

/** Checks made by the server's own functions, on both sides of every cut-off (`test_verdict_sentences.py`). */
const checks = cases as unknown as (QuantCheck & { code: string })[];
const ko = (text: string) => text;
const en = (_: string, text: string) => text;

type Numbers = Readonly<Record<string, number | undefined>>;
const numbers = (check: QuantCheck): Numbers => Object.fromEntries(Object.entries(check.numbers).map(([key, raw]) => [key, Number(raw)]));
const num = (value: number | undefined) => value ?? Number.NaN;
const PERIODS = ["", "unseen_"] as const;
const more = (n: Numbers, p: string) => num(n[`${p}cagr`]) > num(n[`${p}held_cagr`]);
const steadier = (n: Numbers, p: string) => num(n[`${p}sharpe`]) > 0 && num(n[`${p}sharpe`]) >= num(n[`${p}held_sharpe`]) * 1.2 - 1e-9;
const shallower = (n: Numbers, p: string) => num(n[`${p}max_drawdown`]) <= num(n[`${p}held_max_drawdown`]) * 0.8 + 1e-9;
const deeper = (n: Numbers, p: string) => !(num(n[`${p}max_drawdown`]) <= num(n[`${p}held_max_drawdown`]) * 1.25 + 1e-9);

/** What a sentence claims, and when that is true. Every sentence has to match at least one row of its check. */
const CLAIMS: Record<string, [claim: RegExp, english: RegExp, holds: (n: Numbers) => boolean][]> = {
  sample: [
    [/충분합니다/, /Enough to judge/, (n) => num(n.closed_trades) >= 100 && num(n.days) >= 5 * 365],
    [/함께 채우지는 못했습니다/, /short of 100 trades/, (n) => num(n.closed_trades) < 100 || num(n.days) < 5 * 365],
    [/되어야 판단할 수 있습니다/, /It takes 30 trades/, (n) => !(num(n.closed_trades) >= 30 && num(n.days) >= 730) && !(num(n.closed_trades) >= 10 && num(n.days) >= 2920)],
  ],
  luck: [
    [/보다 나았습니다.*20번에 1번을 넘지 않습니다/, /^Better than random/, (n) => num(n.p_value) <= 0.05],
    [/나은지 확실하지 않습니다/, /Not clearly better/, (n) => num(n.p_value) > 0.05 && num(n.p_value) <= 0.2],
    [/운과 구별되지 않습니다.*자주 나옵니다/, /Not distinguishable/, (n) => num(n.p_value) > 0.2],
    // The server grades hindsight: nine of ten ahead happens 1.1% of the time by a fair coin.
    [/결과를 알고 고른/, /outcome known/, (n) => num(n.members_ahead) / num(n.members) >= 0.9],
    [/정한 비중으로 늘 들고 가는/, /keeps a fixed mix/, (n) => n.p_value === undefined],
    [/자료가 부족합니다/, /Too little data/, (n) => n.p_value === undefined],
  ],
  concentration: [
    [/^이익의 .*가 거래 1건에서 나왔습니다/, /of the profit came from one trade/, (n) => num(n.net_profit) > 0 && num(n.best_trade_share) < 1 && num(n.return_without_best_trade) > 0],
    [/^거래 1건을 빼면 이익이 없습니다/, /^Without one trade there is no profit/, (n) => num(n.net_profit) > 0 && num(n.return_without_best_trade) <= 0],
    [/남은 이익이 없습니다/, /There is no profit/, (n) => num(n.net_profit) <= 0],
    [/건이 이익 전부이고/, /trades made all of it/, (n) => num(n.trades_behind_profit) > 1 && num(n.trades_behind_profit) < num(n.trades)],
    [/추세를 따라가는 이런 규칙은/, /which follows a trend/, (n) => num(n.best_trade_share) > 0.5],
    [/정한 비중을 늘 들고/, /always keeps its mix/, (n) => n.net_profit === undefined],
  ],
  holding: [
    [/두 기간 모두 보유보다 더 벌었고/, /In both periods it earned more/, (n) => PERIODS.every((p) => more(n, p) && steadier(n, p) && !deeper(n, p))],
    [/나은 점은 있지만/, /beats holding in some way/, (n) => PERIODS.every((p) => more(n, p) || steadier(n, p) || shallower(n, p)) && !PERIODS.every((p) => more(n, p) && steadier(n, p) && !deeper(n, p))],
    [/^전체 기간에 보유보다 덜 벌었고/, /^In the full period it earned less/, (n) => !more(n, "") && !steadier(n, "") && !shallower(n, "") && (more(n, "unseen_") || steadier(n, "unseen_") || shallower(n, "unseen_"))],
    [/^안 본 기간에 보유보다 덜 벌었고/, /^In the unseen period it earned less/, (n) => !more(n, "unseen_") && !steadier(n, "unseen_") && !shallower(n, "unseen_") && (more(n, "") || steadier(n, "") || shallower(n, ""))],
  ],
  unseen: [
    [/절반 이상을 지켰습니다/, /kept at least half/, (n) => num(n.seen_sharpe) > 0 && num(n.unseen_sharpe) >= num(n.seen_sharpe) / 2],
    [/절반에 못 미칩니다/, /under half/, (n) => num(n.unseen_sharpe) > 0 && num(n.unseen_sharpe) < num(n.seen_sharpe) / 2],
    [/앞 기간에 번 것이 없어/, /earlier one earned nothing/, (n) => num(n.unseen_sharpe) > 0 && !(num(n.seen_sharpe) > 0)],
    [/얻은 것이 없습니다/, /the risk earned nothing/, (n) => num(n.unseen_sharpe) <= 0],
    [/움직이지 않아/, /did not move/, (n) => n.unseen_sharpe === undefined],
  ],
  costs: [
    [/2배여도 이익이 남습니다/, /still leave a profit/, (n) => num(n.return_2x) > 0],
    [/2배면 이익이 남지 않습니다/, /Double costs leave no profit/, (n) => num(n.return_1x) > 0 && num(n.return_2x) <= 0],
    [/지금 비용으로도 이익이 없습니다/, /Even today's costs/, (n) => num(n.return_1x) <= 0],
    [/비용을 올려도 결과가 같아/, /Higher costs change nothing/, (n) => n.return_1x === n.return_2x],
  ],
  reshuffle: [
    [/다섯에 넷 이상은 손실이 아니었습니다/, /at least four of five/, (n) => num(n.losing_share) <= 0.2],
    [/손실이었을 수 있습니다/, /could well have lost/, (n) => num(n.losing_share) > 0.2],
  ],
  sensitivity: [
    [/이 값에서만 나온 결과로 보이지는 않습니다/, /does not look like/, (n) => num(n.neighbour_ratio) >= 0.7],
    [/이 값에서만 좋은 결과일 수 있습니다/, /only work at this exact/, (n) => num(n.neighbour_ratio) < 0.7],
    [/성과가 0 이하라/, /made nothing/, (n) => n.neighbour_ratio === undefined],
    [/아직 해 보지 않았습니다|바꿔 볼 숫자 값이 없는/, /Not run yet|no number to vary/, (n) => Object.keys(n).length === 0],
  ],
  attempts: [
    [/시험은 지금까지 \d+번입니다/, /calculated \d+ time/, (n) => num(n.attempts) >= 1],
    [/10번부터는/, /From 10 on/, (n) => num(n.attempts) < 10],
    [/실제로 나을 확률이/, /really beats the best/, (n) => num(n.attempts) >= 10 && num(n.probability) <= 1],
    [/다른 버전 \d+개는 여기에 넣지 않았습니다/, /are not counted/, (n) => num(n.previewed) > 0],
  ],
};

describe("every sentence of the verdict", () => {
  it.each(checks.map((check, index) => [`${check.code} #${index}`, check] as const))("%s claims only what its numbers show", (_, check) => {
    for (const [text, column] of [[checkText(check, ko, true), 0], [checkText(check, en, true), 1]] as const) {
      const made = CLAIMS[check.name]!.filter((row) => row[column].test(text));
      expect(made.length, `no known claim in: ${text}`).toBeGreaterThan(0);
      for (const row of made) expect(row[2](numbers(check)), `${row[column]} is not true of ${JSON.stringify(check.numbers)}: ${text}`).toBe(true);
      expect(text).not.toMatch(/undefined|NaN/);
    }
  });

  it("uses every claim, so that no row of the table is dead", () => {
    const texts = checks.map((check) => [check.name, checkText(check, ko, true)] as const);
    for (const [name, rows] of Object.entries(CLAIMS)) for (const [claim] of rows) {
      expect(texts.some(([of, text]) => of === name && claim.test(text)), `${name}: ${claim}`).toBe(true);
    }
  });

  it("says a passed check differently from a failed one", () => {
    for (const name of Object.keys(CLAIMS)) {
      const said = (status: string) => new Set(checks.filter((check) => check.name === name && check.status === status).map((check) => checkText(check, ko)));
      for (const text of said("pass")) expect(said("fail").has(text)).toBe(false);
    }
  });
});

describe("the case of the first user test", () => {
  const spread = checks.find(({ name, numbers: n }) => name === "concentration" && n.best_trade_share === "0.88")!;
  it("names the one trade, what is left without it, and why that is normal, for a trend only", () => {
    expect(concentrationSentence(spread, ko)?.answer).toBe("이익의 88%가 거래 1건에서 나왔습니다");
    expect(checkText(spread, ko)).toContain("가장 좋은 2건이 이익 전부이고, 나머지 1건은 합쳐서 이익을 더하지 못했습니다.");
    expect(checkText(spread, ko, true)).toContain("추세를 따라가는 이런 규칙은");
    expect(checkText(spread, ko)).not.toContain("추세");
    expect(checkText(spread, en)).not.toMatch(/trend/i);
  });
  it("counts tries and previews in sentences that fit together", () => {
    const usage = { unseen_period: "used" as const, earlier_versions: 0, previewed_versions: 2 };
    expect(triesText("1", 2, ko)).toBe("이 전략의 수익을 계산한 시험은 지금까지 1번입니다. 수익 없이 신호만 미리 본 다른 버전 2개는 여기에 넣지 않았습니다.");
    expect(unseenUsage(usage, ko)).toBe("이 기간에서 다른 버전 2개의 신호를 먼저 본 적이 있습니다. 그것을 보고 규칙을 고쳤다면 완전히 새로운 자료는 아닙니다.");
    expect(unseenUsage({ ...usage, earlier_versions: 1 }, ko)).toContain("다른 버전 1개의 수익과 다른 버전 2개의 신호를 먼저 본");
    expect(unseenUsage({ ...usage, previewed_versions: 0 }, ko)).toContain("가정만 바꾼 시험으로");
    expect(unseenUsage(null, ko)).not.toContain("없는");
  });
});
