/** What the validation numbers mean, in sentences a person without a statistics course can use. */
import { compareDecimal, decimalSign, multiplyDecimal, percent, roundDecimal, signedPercent, subtractDecimal } from "@/lib/format";
import { describeFailure } from "@/lib/plain-error";
import type { CheckName, Overall, QuantCheck, QuantStat } from "@/lib/quant";

export type Copy = (ko: string, en: string) => string;

export const OVERALL = {
  paper_ready: { ko: "모의투자 가능", en: "Ready for paper" },
  review: { ko: "재검토", en: "Needs work" },
  not_enough_evidence: { ko: "근거 부족", en: "Not enough evidence" },
  holding_plan: { ko: "보유 계획", en: "Holding plan" },
  checking: { ko: "확인 중", en: "Checking" },
  unknown: { ko: "판정을 읽을 수 없음", en: "Unknown verdict" },
} satisfies Record<Overall, { ko: string; en: string }>;

export const CHECK_TITLES: Record<CheckName, { ko: string; en: string }> = {
  sample: { ko: "거래 횟수와 기간", en: "Trades and years" },
  luck: { ko: "우연 대비", en: "Against luck" },
  concentration: { ko: "이익이 몰린 정도", en: "Where the profit came from" },
  holding: { ko: "그냥 보유한 것과 비교", en: "Against holding" },
  unseen: { ko: "안 본 기간", en: "Unseen period" },
  costs: { ko: "비용", en: "Costs" },
  reshuffle: { ko: "다시 섞어 보기", en: "Reshuffled history" },
  sensitivity: { ko: "값 민감도", en: "Sensitivity to settings" },
  attempts: { ko: "시도 횟수", en: "Number of attempts" },
};

export const checkTitle = (name: string, t: Copy): string => {
  const known = Object.entries(CHECK_TITLES).find(([id]) => id === name)?.[1];
  return known ? t(known.ko, known.en) : t("새 검사", "New check");
};

const MISSING: Record<string, [ko: string, en: string]> = {
  too_few_returns: ["거래일이 60일보다 적습니다", "Fewer than 60 trading days"],
  non_positive_value: ["평가액이 0 이하인 날이 있습니다", "Equity reached zero"],
  zero_variance: ["수익률이 한 번도 움직이지 않았습니다", "Returns never moved"],
  no_downside: ["손실이 난 날이 없습니다", "No losing day"],
  no_drawdown: ["고점에서 내려온 적이 없습니다", "Never fell from a high"],
  no_benchmark: ["비교 대상이 없습니다", "Nothing to compare with"],
  no_fills: ["체결이 없습니다", "No fills"],
  no_closed_trades: ["끝난 거래가 없습니다", "No closed trades"],
  no_winning_trades: ["이익이 난 거래가 없습니다", "No winning trades"],
  no_losing_trades: ["손실이 난 거래가 없습니다", "No losing trades"],
  not_finite: ["계산할 수 없는 값입니다", "Cannot be calculated"],
  non_positive_base: ["원래 성과가 0 이하라 비율을 낼 수 없습니다", "The original result is zero or below, so there is no ratio"],
  above_tested_range: ["비용 3배에서도 손익분기점에 닿지 않습니다", "Still above zero at triple costs"],
  below_tested_range: ["지금 비용에서 이미 손실입니다", "Already a loss at today's costs"],
  too_few_trades: ["끝난 거래가 너무 적습니다", "Too few closed trades"],
  short_history: ["기간이 너무 짧습니다", "The period is too short"],
  too_few_trials: ["시도가 10번보다 적습니다", "Fewer than 10 attempts"],
  too_few_placements: ["무작위로 바꿔 볼 자리가 부족합니다", "Too few ways to place the trades at random"],
  too_few_neighbours: ["비교할 이웃 값이 부족합니다", "Too few neighbouring values"],
  degenerate_baseline: ["무작위 결과가 모두 같아 비교할 수 없습니다", "Every random result is the same"],
  no_holding_runs: ["보유한 기간이 없습니다", "The strategy never held anything"],
  no_folds: ["나눌 수 있는 기간이 없습니다", "The history is too short to split"],
  luck_untested: ["여러 종목의 때를 함께 재는 전략이라 무작위로 비교할 방법이 아직 없습니다", "It times several symbols at once, and there is no random comparison for that yet"],
  no_profit: ["남은 이익이 없습니다", "There is no profit"],
  hindsight_universe: ["고른 종목 묶음 자체가 이미 많이 오른 종목들입니다", "The chosen universe is made of symbols that already did well"],
  no_eligible_cell: ["고를 수 있는 값이 없었습니다", "No setting qualified"],
};
export const missingText = (reason: string | null | undefined, t: Copy): string => {
  const known = reason ? MISSING[reason] : undefined;
  return known ? t(...known) : reason ?? t("값이 없습니다", "No value");
};

/** A fall from a high, which the server sends as a positive fraction. */
export const fallText = (fraction: string, decimals = 1): string => {
  const text = percent(fraction, decimals);
  return text === "0%" ? text : `-${text}`;
};
/** Percentage points, for a difference between two rates. */
export const points = (fraction: string): string => `${signedPercent(fraction).slice(0, -1)}%p`;
const ratioText = (raw: string): string => roundDecimal(raw, 2);
export const rangeText = ({ low, high }: QuantStat, format: (raw: string) => string): string | undefined =>
  low !== null && high !== null ? `${format(low)} ~ ${format(high)}` : undefined;

const rate = (raw: string | undefined): string => raw === undefined ? "—" : signedPercent(raw);
const plain = (raw: string | undefined): string => raw === undefined ? "—" : ratioText(raw);
const fall = (raw: string | undefined): string => raw === undefined ? "—" : fallText(raw);
const share = (raw: string | undefined): string => raw === undefined ? "—" : percent(raw, 1);

/** The one sentence about luck, first the answer and then the number behind it. */
export function luckSentence(check: QuantCheck | undefined, t: Copy): { answer: string; why: string } {
  const p = check?.numbers.p_value;
  const draws = Number(check?.numbers.draws ?? "0").toLocaleString("en-US");
  const picked = check?.numbers.members !== undefined;
  const hindsight = check?.reasons.includes("hindsight_universe")
    ? t(` 후보 ${check.numbers.members ?? "—"}개 중 ${check.numbers.members_ahead ?? "—"}개가 시장 지수보다 올랐습니다. 우연히 고르면 이렇게 되는 일은 20번에 1번을 넘지 않으므로, 무작위와의 비교를 믿을 수 없습니다.`, ` ${check.numbers.members_ahead ?? "—"} of the ${check.numbers.members ?? "—"} candidates beat the market fund. A choice without hindsight does that at most once in 20 times, so the comparison cannot be trusted.`) : "";
  const place = p === undefined ? "" : picked ? t(
    `같은 후보에서 무작위로 고른 ${draws}번과 비교해 상위 ${share(p)}입니다.`,
    `It ranks in the top ${share(p)} of ${draws} runs that picked at random from the same candidates.`,
  ) : t(
    `같은 거래를 날짜만 무작위로 옮긴 ${draws}번과 비교해 상위 ${share(p)}입니다.`,
    `It ranks in the top ${share(p)} of ${draws} runs that made the same trades on random dates.`,
  );
  switch (check?.status) {
    case "pass":
      return {
        answer: picked ? t("무작위로 고른 것보다 나았습니다", "Better than random picks") : t("무작위로 산 것보다 나았습니다", "Better than random dates"),
        why: `${place} ${t("무작위로 해서 이만큼 나오는 일은 20번에 1번을 넘지 않습니다.", "Doing it at random gives this at most once in 20 times.")}`,
      };
    case "weak":
      return { answer: t("운보다 나은지 확실하지 않습니다", "Not clearly better than luck"), why: `${place} ${t("상위 5% 안에 들어야 통과입니다.", "It takes the top 5% to pass.")}` };
    case "fail":
      if (hindsight) return { answer: t("결과를 알고 고른 종목 묶음으로 보입니다", "The symbols look chosen with the outcome known"), why: `${place}${hindsight}` };
      return { answer: t("운과 구별되지 않습니다", "Not distinguishable from luck"), why: `${place} ${picked ? t("아무 종목이나 골라도 이 정도는 자주 나옵니다.", "Picking any of them does this often.") : t("아무 때나 사도 이 정도는 자주 나옵니다.", "Buying on random days does this often.")}` };
    case "not_applicable":
      return { answer: t("운이나 실력을 가릴 것이 없습니다", "There is no skill here to tell from luck"), why: t(
        "정한 비중으로 늘 들고 가는 계획이라 살 때도 종목도 고르지 않습니다. 감당할 위험인지, 비용이 얼마인지를 보세요.",
        "It always keeps a fixed mix and picks neither days nor symbols. Look at whether you can bear its risk and what it costs.") };
    case "not_enough_data":
      return { answer: t("운인지 판단할 자료가 부족합니다", "Too little data to rule out luck"), why: check.reasons.length ? `${check.reasons.map((reason) => missingText(reason, t)).join(". ")}.` : "" };
    default:
      return { answer: t("확인하는 중입니다", "Still checking"), why: "" };
  }
}

/** The cut-offs of `cutoffs.py`. `verdict_sentences.json` holds real checks that would expose a difference. */
const CLEARLY_STEADIER = "1.2";
const CLEARLY_SHALLOWER = "0.8";

type HoldingPeriod = "" | "unseen_";
/** How one period compares with holding, by the rule that graded it. */
function against(n: QuantCheck["numbers"], period: HoldingPeriod) {
  const own = (key: string) => n[`${period}${key}`];
  const held = (key: string) => n[`${period}held_${key}`];
  const pair = (key: string, test: (own: string, held: string) => boolean): boolean => {
    const [mine, other] = [own(key), held(key)];
    return mine !== undefined && other !== undefined && test(mine, other);
  };
  return {
    more: pair("cagr", (mine, other) => compareDecimal(mine, other) > 0),
    steadier: pair("sharpe", (mine, other) => decimalSign(mine) > 0 && compareDecimal(mine, multiplyDecimal(other, CLEARLY_STEADIER)) >= 0),
    shallower: pair("max_drawdown", (mine, other) => compareDecimal(mine, other) < 0 && compareDecimal(mine, multiplyDecimal(other, CLEARLY_SHALLOWER)) <= 0),
  };
}

function holdingText({ status, numbers: n }: QuantCheck, t: Copy): string {
  const periods = ([["", t("전체 기간", "the full period")], ["unseen_", t("안 본 기간", "the unseen period")]] as const).map(([prefix, name]) => ({ prefix, name, ...against(n, prefix) }));
  const beaten = periods.filter(({ more, steadier, shallower }) => !more && !steadier && !shallower).map(({ name }) => name).join(t("과 ", " and "));
  const facts = periods.map(({ prefix, name }) => t(
    `${name} 연 ${rate(n[`${prefix}cagr`])}(보유 ${rate(n[`${prefix}held_cagr`])}), 샤프 ${plain(n[`${prefix}sharpe`])}(${plain(n[`${prefix}held_sharpe`])}), 최대 낙폭 ${fall(n[`${prefix}max_drawdown`])}(${fall(n[`${prefix}held_max_drawdown`])}).`,
    `${name[0]!.toUpperCase()}${name.slice(1)}: ${rate(n[`${prefix}cagr`])} a year (holding ${rate(n[`${prefix}held_cagr`])}), Sharpe ${plain(n[`${prefix}sharpe`])} (${plain(n[`${prefix}held_sharpe`])}), largest fall ${fall(n[`${prefix}max_drawdown`])} (${fall(n[`${prefix}held_max_drawdown`])}).`)).join(" ");
  const verdict = status === "pass" ? t("두 기간 모두 보유보다 더 벌었고, 위험 대비 수익은 1.2배 이상이며, 낙폭이 뚜렷하게 더 깊지는 않았습니다.", "In both periods it earned more than holding, with at least 1.2 times the return per risk and no clearly deeper fall.")
    : status === "weak" ? t("보유보다 나은 점은 있지만, 더 벌면서 위험도 작다고 할 만큼 분명하지는 않습니다.", "It beats holding in some way, but not clearly in both return and risk.")
      : t(`${beaten || "한 기간"}에 보유보다 덜 벌었고, 위험도 뚜렷하게 작지 않았습니다.`, `In ${beaten || "one period"} it earned less than holding, without clearly less risk.`);
  return `${verdict} ${facts} ${t(`보유는 평소 투자 비중 ${share(n.exposure)}로 계산했습니다.`, `Holding is counted at the usual ${share(n.exposure)} exposure.`)}`;
}

/**
 * Where the profit came from, in one sentence for the headline and the reading behind it. `trend`
 * says that the tested rule follows a trend, which is why such a profit can be normal for it.
 */
export function concentrationSentence(check: QuantCheck | undefined, t: Copy, trend = false): { answer: string; why: string } | null {
  const n = check?.numbers ?? {};
  if (!check || n.return_without_best_trade === undefined || n.net_profit === undefined) return null;
  if (decimalSign(n.net_profit) <= 0) {
    return { answer: t("남은 이익이 없습니다", "There is no profit"), why: t("모든 거래를 더하면 이익이 없어서, 이익이 어디에 몰렸는지 볼 것도 없습니다.", "All trades together made nothing, so there is no profit to look into.") };
  }
  const best = share(n.best_trade_share);
  const answer = check.status === "fail" ? t("거래 1건을 빼면 이익이 없습니다", "Without one trade there is no profit") : t(`이익의 ${best}가 거래 1건에서 나왔습니다`, `${best} of the profit came from one trade`);
  const count = Number(n.trades_behind_profit ?? "0");
  const rest = Number(n.trades ?? "0") - count;
  const facts = [
    t(`가장 좋은 거래 1건을 빼면 총수익은 ${rate(n.return_without_best_trade)}입니다.`, `Without the best trade the total return is ${rate(n.return_without_best_trade)}.`),
    count > 1 && rest > 0 ? t(`가장 좋은 ${count}건이 이익 전부이고, 나머지 ${rest}건은 합쳐서 이익을 더하지 못했습니다.`, `The best ${count} trades made all of it. The other ${rest} together added nothing.`) : "",
    n.return_without_best_days === undefined ? "" : t(`가장 좋았던 ${n.best_days ?? "—"}일을 빼면 ${rate(n.return_without_best_days)}입니다.`, `Without the best ${n.best_days ?? "—"} days it is ${rate(n.return_without_best_days)}.`),
    check.status === "pass" || !trend ? "" : t("추세를 따라가는 이런 규칙은 원래 작은 손실 여러 번과 큰 이익 몇 번으로 법니다. 그래서 틀린 규칙이라는 뜻은 아니지만, 그런 거래가 또 나올지는 이 기록만으로 알 수 없습니다.", "A rule like this one, which follows a trend, normally has many small losses and a few large gains. So the rule need not be wrong, but this record cannot tell whether such a trade will come again."),
  ];
  return { answer, why: facts.filter(Boolean).join(" ") };
}

/** How often this strategy was tried, said the same way wherever it is said. */
export function triesText(attempts: string | undefined, previewed: string | number | undefined, t: Copy): string {
  const looks = Number(previewed ?? "0");
  return `${t(`이 전략의 수익을 계산한 시험은 지금까지 ${attempts ?? "1"}번입니다.`, `The return of this strategy has been calculated ${attempts ?? "1"} time(s).`)}${
    looks > 0 ? ` ${t(`수익 없이 신호만 미리 본 다른 버전 ${looks}개는 여기에 넣지 않았습니다.`, `${looks} other version(s) whose signals were only previewed are not counted.`)}` : ""}`;
}

/** What was already seen of the last 30% before this test. */
export function unseenUsage(usage: { unseen_period: "fresh" | "used"; earlier_versions: number; previewed_versions: number } | null, t: Copy): string {
  if (!usage) return t("시험 기간의 마지막 30%입니다. 앞의 성적이 뒤에서도 이어지는지 봅니다.", "The last 30% of the test. It shows whether the early result carries on.");
  if (usage.unseen_period !== "used") return t("이 전략을 시험하면서 아직 보여 준 적이 없는 마지막 30%입니다. 앞의 성적이 뒤에서도 이어지는지 봅니다.", "The last 30%, which no earlier test of this strategy had shown. It shows whether the early result carries on.");
  const seen = [
    usage.earlier_versions > 0 ? t(`다른 버전 ${usage.earlier_versions}개의 수익`, `the return of ${usage.earlier_versions} other version(s)`) : null,
    usage.previewed_versions > 0 ? t(`다른 버전 ${usage.previewed_versions}개의 신호`, `the signals of ${usage.previewed_versions} other version(s)`) : null,
  ].filter((part) => part !== null).join(t("과 ", " and "));
  return `${seen ? t(`이 기간에서 ${seen}${usage.previewed_versions > 0 ? "를" : "을"} 먼저 본 적이 있습니다.`, `In this period ${seen} had been shown before.`) : t("가정만 바꾼 시험으로 이 기간의 결과를 먼저 본 적이 있습니다.", "A test with other assumptions had shown this period before.")} ${t("그것을 보고 규칙을 고쳤다면 완전히 새로운 자료는 아닙니다.", "If you changed the rule after seeing it, the period is not entirely new.")}`;
}

/** What one check found. Every number in it comes from the check itself. For `trend` see `concentrationSentence`. */
export function checkText(check: QuantCheck, t: Copy, trend = false): string {
  const { name, status, numbers: n } = check;
  if (status === "unknown") return t("이 화면이 모르는 결과입니다. 앱을 새로 고치세요.", "This screen does not know this result. Reload the app.");
  if (status === "running") return t("계산하고 있습니다.", "Running now.");
  if (name === "costs" && check.reasons.includes("degenerate_baseline")) return t("비용을 올려도 결과가 같아 시험할 수 없습니다. 비용을 0으로 두었을 때 이렇습니다.", "Higher costs change nothing, so there is nothing to test. This happens when costs are set to zero.");
  if (status === "not_enough_data") return `${t("판단할 자료가 부족합니다", "Too little data to judge")}: ${check.reasons.map((reason) => missingText(reason, t)).join(", ")}.`;
  switch (name) {
    case "sample": {
      const years = n.days === undefined ? "—" : (Number(n.days) / 365.25).toFixed(1);
      const counted = t(`${years}년 동안 거래 ${n.closed_trades ?? "—"}회가 끝났습니다.`, `${n.closed_trades ?? "—"} closed trades in ${years} years.`);
      return `${counted} ${status === "pass" ? t("판단하기에 충분합니다.", "Enough to judge.")
        : status === "weak" ? t("판단은 할 수 있지만 100회와 5년을 함께 채우지는 못했습니다.", "Usable, but short of 100 trades and 5 years together.")
          : t("30회·2년 또는 10회·8년이 되어야 판단할 수 있습니다.", "It takes 30 trades and 2 years, or 10 trades and 8 years.")}`;
    }
    case "luck": {
      const { answer, why } = luckSentence(check, t);
      return `${answer}. ${why}`;
    }
    case "concentration": {
      if (status === "not_applicable") return t("정한 비중을 늘 들고 있어서 나눠 볼 거래가 없습니다.", "It always keeps its mix, so there are no separate trades to compare.");
      const found = concentrationSentence(check, t, trend);
      return found ? `${found.answer}. ${found.why}` : t("아직 이 검사를 하지 않았습니다.", "This check has not run yet.");
    }
    case "holding": return holdingText(check, t);
    case "unseen":
      return `${t(`위험 대비 수익(샤프)이 본 기간 ${plain(n.seen_sharpe)}, 안 본 기간 ${plain(n.unseen_sharpe)}입니다.`, `Return per unit of risk (Sharpe) was ${plain(n.seen_sharpe)} seen and ${plain(n.unseen_sharpe)} unseen.`)} ${
        status === "pass" ? t("뒤 기간에서도 앞의 절반 이상을 지켰습니다.", "The later period kept at least half of it.")
          : status === "weak" ? n.seen_sharpe === undefined || decimalSign(n.seen_sharpe) <= 0
            ? t("뒤 기간은 플러스지만 앞 기간에 번 것이 없어, 이어졌다고 할 것이 없습니다.", "The later period is positive, but the earlier one earned nothing that could carry on.")
            : t("플러스지만 본 기간의 절반에 못 미칩니다.", "Positive, but under half of the seen period.")
            : n.unseen_sharpe === undefined ? t("뒤 기간에는 평가액이 움직이지 않아 번 것이 없습니다.", "Its value did not move in the later period, so it earned nothing.")
              : t("뒤 기간에는 위험을 감수하고도 얻은 것이 없습니다.", "In the later period the risk earned nothing.")}`;
    case "costs":
      return `${t(`수수료와 슬리피지를 뺀 총수익 ${rate(n.return_1x)}, 비용이 2배면 ${rate(n.return_2x)}입니다.`, `Total return after costs ${rate(n.return_1x)}, and ${rate(n.return_2x)} at double costs.`)}${
        ` ${status === "pass" ? t("비용이 2배여도 이익이 남습니다.", "Double costs still leave a profit.") : status === "weak" ? t("비용이 2배면 이익이 남지 않습니다.", "Double costs leave no profit.") : t("지금 비용으로도 이익이 없습니다.", "Even today's costs leave no profit.")}`}${
        n.break_even_multiple === undefined ? "" : ` ${t(`비용이 ${plain(n.break_even_multiple)}배가 되면 0이 됩니다.`, `It reaches zero at ${plain(n.break_even_multiple)} times the costs.`)}`}`;
    case "reshuffle":
      return `${t(`실제 날들을 다시 뽑아 이어 붙인 기록 ${Number(n.draws ?? "0").toLocaleString("en-US")}개 중 ${share(n.losing_share)}가 손실로 끝납니다.`, `Of ${Number(n.draws ?? "0").toLocaleString("en-US")} histories rebuilt from its own days, ${share(n.losing_share)} end in a loss.`)} ${
        status === "pass" ? t("같은 날들이 다르게 이어졌어도 다섯에 넷 이상은 손실이 아니었습니다. 이익이 몇 번에 몰렸는지는 따로 봅니다.", "In at least four of five the same days in another order did not lose. Whether a few trades made the profit is a separate check.")
          : t("20%를 넘으면, 같은 날들이 조금만 다르게 이어졌어도 손실이었을 수 있습니다.", "Above 20%, the same days in another order could well have lost money.")}`;
    case "sensitivity":
      if (status === "not_applicable") return t("바꿔 볼 숫자 값이 없는 규칙입니다.", "This rule has no number to vary.");
      if (status === "not_run") return t("아직 해 보지 않았습니다. 값을 조금 바꿔도 결과가 버티는지 봅니다.", "Not run yet. It asks whether nearby settings work too.");
      if (n.neighbour_ratio === undefined) return t("지금 값의 성과가 0 이하라, 이웃한 값과 비교해 볼 이익이 없습니다.", "This setting made nothing, so there is no profit to compare with its neighbours.");
      return `${t(`이웃한 값 ${n.neighbours ?? "—"}개의 성과(가운데 값)가 지금 값의 ${share(n.neighbour_ratio)}입니다.`, `The middle result of ${n.neighbours ?? "—"} nearby settings is ${share(n.neighbour_ratio)} of this one.`)} ${
        status === "pass" ? t("70% 이상이라, 이 값에서만 나온 결과로 보이지는 않습니다.", "At 70% or more, it does not look like a result of this one setting.") : t("이 값에서만 좋은 결과일 수 있습니다.", "It may only work at this exact setting.")}`;
    case "attempts":
      if (status === "not_applicable") return `${triesText(n.attempts, n.previewed, t)} ${t("10번부터는 많이 시도해서 좋아 보이는 효과를 빼고 봅니다.", "From 10 on, the effect of trying many is taken out.")}`;
      return `${triesText(n.attempts, n.previewed, t)} ${t(`그만큼 시도하면 우연히 나올 만한 최고 성과보다 실제로 나을 확률이 ${share(n.probability)}입니다.`, `The chance that it really beats the best result that so many tries give by luck is ${share(n.probability)}.`)}`;
    default: return t("이 화면이 모르는 검사입니다. 앱을 새로 고치세요.", "This screen does not know this check. Reload the app.");
  }
}

export type NextStep = "rule" | "map" | "walk" | "history" | "race";

/** What to do about a check that did not pass. `step` is the button that does it. */
export function nextStep(check: QuantCheck, canLoadMore: boolean, t: Copy): { text: string; step: NextStep } | null {
  if (check.status !== "fail" && check.status !== "weak" && check.status !== "not_enough_data") return null;
  if (check.reasons.includes("luck_untested")) return { text: t("한 종목만 거래하는 규칙으로 나누면 비교할 수 있습니다.", "Split it into rules that trade one symbol each to compare them."), step: "rule" };
  switch (check.name) {
    case "sample":
      return canLoadMore ? { text: t("더 오래된 시세를 불러와 기간을 늘리세요.", "Load older prices to lengthen the period."), step: "history" }
        : { text: t("조건을 느슨하게 하거나 종목을 늘려 거래가 더 나오게 하세요.", "Loosen the conditions or add symbols so that it trades more."), step: "rule" };
    case "luck": if (check.reasons.includes("hindsight_universe")) return { text: t("오른 종목만 골라 담지 말고, 업종이나 시장 전체처럼 기준이 분명한 묶음으로 바꾸세요.", "Use a universe with a plain rule, such as a whole sector or market, not the winners."), step: "rule" };
      if (check.numbers.members !== undefined) return { text: t("순위를 매기는 기준이 종목을 잘 골랐다는 증거가 없습니다. 요인이나 기간을 바꾸거나, 순위 없이 나눠 담으세요.", "Nothing shows that the ranking picked better symbols. Change its factors or periods, or hold the universe without a ranking."), step: "rule" };
      if (check.status === "weak") return { text: t("사는 때를 고른 효과가 있는지 아직 분명하지 않습니다. 거르는 조건을 더하거나, 모의투자로 새 자료를 모으세요.", "Whether the timing helps is not clear yet. Add a condition that filters the entry, or collect new data on paper."), step: "rule" };
      return { text: t("언제 사는지가 도움이 됐다는 증거가 없습니다. 진입 조건을 바꾸거나 거르는 조건을 더하세요.", "Nothing shows that the timing helped. Change the entry, or add a condition that filters it."), step: "rule" };
    case "concentration": return check.reasons.includes("no_profit") ? null
      : { text: t("큰 거래 하나 없이도 버는지 알려면 거래가 더 필요합니다. 같은 규칙을 다른 종목에도 시험하거나, 모의투자로 거래를 더 모으세요.", "It takes more trades to know whether it earns without the big one. Test the same rule on other symbols, or collect more trades on paper."), step: "rule" };
    case "holding": if (check.status === "weak") return { text: t("더 번 것이 더 큰 위험의 대가인지 낙폭을 보세요. 손절이나 시장 필터를 더해 낙폭이 줄어드는지 비교하세요.", "See whether the extra return only pays for a deeper fall. Add a stop or a market filter and compare the fall."), step: "rule" };
      return { text: t("너무 일찍 파는지, 오르는 동안 쉬는지 청산 조건을 보세요. 나아지지 않으면 보유가 낫습니다.", "See whether the exit sells too early or sits out rises. If nothing helps, holding is the better choice."), step: "rule" };
    case "unseen": return { text: t("구간을 옮겨 가며 시험해 최근에만 안 맞는지, 원래 안 맞는지 확인하세요.", "Test it over rolling periods to see whether it failed only recently or never worked."), step: "walk" };
    case "costs": return { text: t("거래를 줄이세요. 다시 사기까지 쉬는 날을 두면 비용이 줄어듭니다.", "Trade less often. A waiting period before buying again cuts costs."), step: "rule" };
    case "reshuffle": return { text: t("한 번에 넣는 금액을 줄이거나 손절을 더해 큰 손실을 막으세요.", "Use a smaller size or add a stop to limit large losses."), step: "rule" };
    case "sensitivity": return { text: t("지도에서 주변까지 함께 좋은 값을 고르세요.", "Pick a setting whose neighbours are good too."), step: "map" };
    case "attempts": return { text: t("더 고치지 말고 모의투자나 모의 경주로 새 자료를 모으세요.", "Stop adjusting it, and collect new data in a paper run or a race."), step: "race" };
    default: return null;
  }
}

const WARNINGS: Record<string, [ko: string, en: string]> = {
  survivorship: ["지금 있는 종목으로만 시험했습니다. 그동안 망하거나 상장폐지된 회사가 빠져 결과가 실제보다 좋게 나옵니다.", "Only today's symbols were tested. Companies that failed are missing, so the result looks better than it would have been."],
  dividends_missing: ["국내 시세에는 배당이 빠져 있습니다. 보유 수익도 전략 수익도 실제보다 낮게 나옵니다.", "Korean prices leave out dividends, so holding and the strategy both look lower than they were."],
  zero_cost: ["수수료와 슬리피지를 0으로 두었습니다. 실제로는 이보다 덜 법니다.", "Commission and slippage are set to zero. Real results will be lower."],
  history_incomplete: ["증권사에 더 오래된 시세가 있습니다. 불러오면 더 긴 기간으로 시험합니다.", "The broker has older prices. Load them to test a longer period."],
  data_outdated: ["저장된 시세가 일주일 넘게 지났습니다.", "The stored prices are more than a week old."],
  ai_not_tested: ["과거의 AI 답은 되살릴 수 없습니다. AI 검토는 늘 통과한 것으로 보고 시험했습니다.", "Past AI answers cannot be recreated. The AI review was treated as always agreeing."],
};
export const warningText = (code: string, t: Copy): string => t(...WARNINGS[code] ?? ["이 화면이 모르는 주의점이 있습니다. 앱을 최신 버전으로 맞추세요.", "There is a caveat this screen does not know. Update the app."]);

/** `describeFailure` in the language of `t`. */
export const failureText = (error: unknown, t: Copy): string => describeFailure(error, t("ko", "en") === "ko" ? "ko" : "en");

const REJECTIONS: Record<string, [ko: string, en: string]> = {
  limit_buy_not_touched: ["지정가까지 내려오지 않아 못 샀습니다", "Price never fell to the buy limit"],
  limit_sell_not_touched: ["지정가까지 오르지 않아 못 팔았습니다", "Price never rose to the sell limit"],
  insufficient_cash: ["현금이 부족했습니다", "Not enough cash"],
  insufficient_position: ["팔 수량이 부족했습니다", "Not enough shares to sell"],
  order_notional_exceeds_limit: ["1회 주문 한도를 넘었습니다", "Over the per-order limit"],
  symbol_weight_exceeds_limit: ["한 종목 비중 한도를 넘었습니다", "Over the single-stock limit"],
  daily_loss_limit_reached: ["하루 손실 한도에 닿았습니다", "Daily loss limit reached"],
  max_drawdown_reached: ["낙폭 한도에 닿았습니다", "Drawdown limit reached"],
};
export const rejectionText = (code: string, t: Copy): string => t(...REJECTIONS[code] ?? ["다른 이유", "Another reason"]);

const FIELDS: Record<string, [ko: string, en: string]> = {
  period: ["기간(일)", "period (days)"], threshold: ["기준값", "threshold"], stop_loss_pct: ["손절", "stop loss"], take_profit_pct: ["익절", "take profit"],
  trailing_stop_pct: ["고점 대비 손절", "trailing stop"], drift_threshold: ["비중 이탈 허용", "drift allowed"], top_n: ["보유 종목 수", "symbols held"],
};
export const fieldName = (field: string, t: Copy): string => t(...FIELDS[field] ?? ["값", "value"]);
export const fieldValue = (field: string, raw: string): string => /_pct$|drift_threshold/.test(field) ? percent(raw, 1) : roundDecimal(raw, 4);

export const isAhead = (own: string, other: string): boolean => decimalSign(subtractDecimal(own, other)) > 0;
