/** The formulas that a sentence is compiled into, in words. The forms: backend/app/workflow/formula_rules.py. */
type When = "pass" | "fail";
const NUMBER = "(\\d+(?:\\.\\d+)?)";
const SIGN = "(>=?|<=?)";
const form = (text: string): RegExp => new RegExp(`^${text}$`);

type Sign = ">" | ">=" | "<" | "<=";
const OPPOSITE: Readonly<Record<Sign, Sign>> = { ">": "<=", ">=": "<", "<": ">=", "<=": ">" };
const KO: Readonly<Record<Sign, string>> = { ">": "초과면", ">=": "이상이면", "<": "미만이면", "<=": "이하면" };
const EN: Readonly<Record<Sign, string>> = { ">": "above", ">=": "at least", "<": "below", "<=": "at most" };

const grouped = (raw: string): string => {
  const [whole = "", part] = raw.split(".");
  return whole.replace(/\B(?=(\d{3})+(?!\d))/g, ",") + (part ? `.${part}` : "");
};
function money(raw: string): string {
  if (!/^\d+$/.test(raw)) return grouped(raw);
  let rest = BigInt(raw);
  const said: string[] = [];
  for (const [size, unit] of [[1_000_000_000_000n, "조"], [100_000_000n, "억"], [10_000n, "만"]] as const) {
    if (rest >= size) said.push(`${grouped(String(rest / size))}${unit}`);
    rest %= size;
  }
  if (rest > 0n || said.length === 0) said.push(grouped(String(rest)));
  return said.join(" ");
}
/** "1.03" is 3, "0.95" is -5. Works on digits, so no amount passes through a binary float. */
function percentOver(factor: string): { size: string; up: boolean } {
  const [whole = "0", part = ""] = factor.split(".");
  const scale = 10n ** BigInt(part.length);
  const over = (BigInt(whole + part) - scale) * 100n;
  const size = over < 0n ? -over : over;
  const digits = (size % scale).toString().padStart(part.length, "0").replace(/0+$/, "");
  return { size: `${size / scale}${digits ? `.${digits}` : ""}`, up: over > 0n };
}

/** Null for a formula that is not one of these forms. */
export function plainFormula(expression: string, ko: boolean, when: When): string | null {
  const text = expression.trim().replace(/\s+/g, " ");
  // The patterns above let only these four signs through.
  const flip = (sign: string) => (when === "pass" ? sign as Sign : OPPOSITE[sign as Sign]);

  const average = form(`(volume|close \\* volume) ${SIGN} (?:${NUMBER} \\* )?sma\\(\\1, (\\d+)\\)\\[1\\]`).exec(text);
  if (average) {
    const [, what, sign = ">", times = "1", days] = average;
    const now = flip(sign);
    return ko
      ? `${what === "volume" ? "거래량" : "거래대금"}이 직전 ${days}일 평균의 ${times}배 ${KO[now]}`
      : `${what === "volume" ? "volume" : "traded value"} is ${EN[now]} ${times} times its average of the ${days} days before`;
  }
  const level = form(`(close \\* volume|close) ${SIGN} ${NUMBER}`).exec(text);
  if (level) {
    const [, what, sign = ">", amount = "0"] = level;
    const now = flip(sign);
    if (what === "close") return ko ? `종가가 ${grouped(amount)} ${KO[now]}` : `the close is ${EN[now]} ${grouped(amount)}`;
    return ko ? `거래대금이 ${money(amount)} ${KO[now]}` : `traded value is ${EN[now]} ${grouped(amount)}`;
  }
  const move = form(`(close|open) ${SIGN} (?:${NUMBER} \\* )?close\\[1\\]`).exec(text);
  if (move) {
    const [, what, sign = ">", factor = "1"] = move;
    const now = flip(sign);
    const { size, up } = percentOver(factor);
    const gap = what === "open";
    if (size === "0") {
      if (!ko) return `the ${gap ? "open" : "close"} is ${EN[now]} the close before`;
      return `${gap ? "시가" : "종가"}가 전날 종가 ${KO[now]}`;
    }
    const away = up ? now.startsWith(">") : now.startsWith("<");
    if (!ko) return `the ${gap ? "open" : "close"} is ${away ? "" : "not "}${size}% or more ${up ? "above" : "below"} the close before`;
    const word = gap ? (up ? ["높으면", "높지 않으면"] : ["낮으면", "낮지 않으면"]) : (up ? ["올랐으면", "오르지 않았으면"] : ["내렸으면", "내리지 않았으면"]);
    return `${gap ? "시가가 전날 종가보다" : "종가가 전날보다"} ${size}% ${now.length === 2 && away ? "이상" : "넘게"} ${word[away ? 0 : 1]}`;
  }
  const negated = /^not \((.*)\)$/.exec(text);
  const parts = (negated?.[1] ?? text).split(" and ");
  const days = parts.length;
  const close = (ago: number) => (ago === 0 ? "close" : `close[${ago}]`);
  const run = ["<", ">"].find((sign) => days > 1 && parts.every((part, index) => part === `${close(index)} ${sign} ${close(index + 1)}`));
  if (run) {
    const holds = (when === "pass") === (negated === null);
    const down = run === "<";
    if (!ko) return `the close has ${holds ? "" : "not "}${down ? "fallen" : "risen"} ${days} days in a row`;
    return `종가가 ${days}거래일 연속 ${down ? (holds ? "떨어졌으면" : "떨어지지 않았으면") : (holds ? "올랐으면" : "오르지 않았으면")}`;
  }
  return null;
}
