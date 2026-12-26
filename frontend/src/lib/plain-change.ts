import { percent } from "@/lib/format";
import { DecimalStringSchema } from "@/lib/schemas";
import { BUILTIN_BLOCKS } from "@/lib/workflow-blocks";

/** Settings a reader meets often. `share` values are fractions and read as percent. */
const SETTINGS: Readonly<Record<string, { ko: string; en: string; share?: true }>> = {
  stop_loss_pct: { ko: "손절", en: "stop loss", share: true },
  take_profit_pct: { ko: "익절", en: "take profit", share: true },
  trailing_stop_pct: { ko: "추적 손절", en: "trailing stop", share: true },
  reentry_cooldown_bars: { ko: "다시 사기까지 봉 수", en: "bars before buying again" },
  equity_fraction: { ko: "자산 비중", en: "share of account", share: true },
  tranche_fraction: { ko: "1회 매수 비중", en: "share per step", share: true },
  max_equity_fraction: { ko: "최대 비중", en: "maximum share", share: true },
  min_drop_from_avg_cost_pct: { ko: "추가 매수 하락폭", en: "drop before adding", share: true },
  fixed_quantity: { ko: "고정 수량", en: "fixed quantity" },
  min_confidence: { ko: "최소 확신도", en: "minimum confidence", share: true },
  indicator: { ko: "지표", en: "indicator" },
  period: { ko: "기간", en: "period" },
  threshold: { ko: "기준값", en: "threshold" },
  operator: { ko: "비교", en: "comparison" },
  order_kind: { ko: "주문 종류", en: "order type" },
  lookback: { ko: "조회 기간", en: "lookback" },
  symbol: { ko: "종목", en: "symbol" },
  sizing_mode: { ko: "크기 방식", en: "sizing" },
  own_shares_only: { ko: "이 전략이 산 주식만 판다", en: "sell only shares this strategy bought" },
  exit_on_bearish: { ko: "매도 신호에 전량 매도", en: "sell all on a sell signal" },
  emit_direction: { ko: "맞으면", en: "when met" },
  else_direction: { ko: "아니면", en: "otherwise" },
  bearish_policy: { ko: "매도 기준", en: "sell when" },
  require_upstream_bullish: { ko: "매수 신호일 때만 검토", en: "review buy signals only" },
  backtest_behavior: { ko: "백테스트에서", en: "in backtests" },
  drift_threshold: { ko: "비중 차이 허용", en: "allowed drift", share: true },
  target_weights: { ko: "목표 비중", en: "target weights" },
  limit_offset_bps: { ko: "지정가 조정(0.01%)", en: "limit offset (bps)" },
  prompt: { ko: "질문", en: "prompt" },
  model: { ko: "모델", en: "model" },
};
const WORDS: Readonly<Record<string, { ko: string; en: string }>> = {
  gt: { ko: "초과", en: "above" }, gte: { ko: "이상", en: "at or above" }, lt: { ko: "미만", en: "below" }, lte: { ko: "이하", en: "at or below" },
  crosses_above: { ko: "위로 넘을 때", en: "crossing above" }, crosses_below: { ko: "아래로 내려갈 때", en: "crossing below" },
  sma: { ko: "이동평균", en: "moving average" }, ema: { ko: "지수이동평균", en: "exponential average" }, rsi: { ko: "RSI", en: "RSI" },
  market: { ko: "시장가", en: "market" }, limit: { ko: "지정가", en: "limit" }, none: { ko: "없음", en: "none" }, None: { ko: "없음", en: "none" }, "-": { ko: "없음", en: "none" },
  bullish: { ko: "매수 신호", en: "buy signal" }, bearish: { ko: "매도 신호", en: "sell signal" }, neutral: { ko: "신호 없음", en: "no signal" },
  True: { ko: "예", en: "yes" }, False: { ko: "아니요", en: "no" }, true: { ko: "예", en: "yes" }, false: { ko: "아니요", en: "no" },
  percent_of_equity: { ko: "자산 비중", en: "share of account" }, fixed_qty: { ko: "고정 수량", en: "fixed quantity" }, tranche_of_equity: { ko: "나눠 사기", en: "in steps" },
  and: { ko: "모두", en: "all" }, or: { ko: "하나라도", en: "any" }, any: { ko: "하나라도", en: "any" }, all: { ko: "모두", en: "all" }, primary: { ko: "기준 신호", en: "main signal" },
  pass_through: { ko: "검토 없이 통과", en: "passes without review" },
  DRY_RUN: { ko: "알림만", en: "alerts only" }, APPROVAL_REQUIRED: { ko: "승인 후 주문", en: "ask first" }, AUTO: { ko: "자동 주문", en: "automatic" },
};

const readable = (key: string, raw: string, ko: boolean): string => {
  const value = raw.trim();
  if (SETTINGS[key]?.share && DecimalStringSchema.safeParse(value).success) return percent(value);
  const word = WORDS[value];
  return word ? (ko ? word.ko : word.en) : value;
};
const settingName = (key: string, ko: boolean): string => {
  const known = SETTINGS[key];
  return known ? (ko ? known.ko : known.en) : key;
};
/** Commas also occur inside values, so a setting starts only where a name follows. */
const parts = (text: string, separator: "=" | ": "): [string, string][] =>
  text.split(new RegExp(`,\\s+(?=[a-z][\\w.]*${separator})`)).map((part) => {
    const at = part.indexOf(separator);
    return at < 0 ? ["", part] : [part.slice(0, at), part.slice(at + separator.length)];
  });

/**
 * Rewrites the server's lines about blocks and settings for a reader who has never seen a block
 * ID. A line in a shape it does not know stays as it is, because hiding a change would be worse.
 */
export function plainChanges(lines: readonly string[], ko: boolean): string[] {
  let rewired = false;
  const plain = lines.flatMap((line): string[] => {
    if (/^[+-] (연결 (추가|해제)|Connect|Disconnect): /.test(line)) {
      rewired = true;
      return [];
    }
    const block = /^([+-]) (?:노드 (?:추가|제거)|(?:Add|Remove) node): \S+ \((\w+)\)(?: · (.*))?$/.exec(line);
    if (block) {
      const label = BUILTIN_BLOCKS.get(block[2]!)?.label;
      const name = label ? (ko ? label.ko : label.en) : block[2]!;
      const settings = block[3] ? parts(block[3], "=").map(([key, value]) => `${settingName(key, ko)} ${readable(key, value, ko)}`).join(", ") : "";
      const verb = block[1] === "+" ? (ko ? "추가" : "Add") : (ko ? "삭제" : "Remove");
      return [`${verb}: ${name}${settings ? ` (${settings})` : ""}`];
    }
    const edit = /^~ (?:노드 수정|Update node): \S+ \((.*)\)$/.exec(line);
    if (edit) {
      return parts(edit[1]!, ": ").flatMap(([key, change]): string[] => {
        // Which block feeds which is the wiring, and the block IDs in it mean nothing to a reader.
        if (/_node_ids?$/.test(key)) {
          rewired = true;
          return [];
        }
        const [before, after] = change.split(" → ");
        const added = before === "-" && after !== undefined;
        return [`${ko ? "변경" : "Change"}: ${settingName(key, ko)} ${after === undefined ? change : added ? readable(key, after, ko) : `${readable(key, before!, ko)} → ${readable(key, after, ko)}`}`];
      });
    }
    const policy = /^~ (?:주문 방식(?: 변경)?|Execution policy): (\w+)(?: (?:→|->) (\w+))?$/.exec(line);
    if (policy) {
      const steps = [policy[1], policy[2]].filter((step) => step !== undefined).map((step) => readable("", step, ko));
      return [`${ko ? "주문 방식" : "Permission"}: ${steps.join(" → ")}`];
    }
    return [line.replace(/^~ /, "")];
  });
  if (rewired) plain.push(ko ? "블록 연결 조정" : "Connections rewired");
  return plain;
}
