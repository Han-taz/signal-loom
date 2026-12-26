import type { Currency, Position } from "@/lib/schemas";

interface ScaledDecimal {
  readonly value: bigint;
  readonly scale: number;
}

export function decimalSign(raw: string): -1 | 0 | 1 {
  if (!/[1-9]/.test(raw)) return 0;
  return raw.startsWith("-") ? -1 : 1;
}

export function parseScaled(raw: string): ScaledDecimal {
  const trimmed = raw.trim();
  const negative = trimmed.startsWith("-");
  const unsigned = negative ? trimmed.slice(1) : trimmed;
  const parts = unsigned.split(".");
  const intPart = parts[0] ?? "0";
  const fracPart = parts[1] ?? "";
  const combined = BigInt(`${intPart}${fracPart}`);
  return {
    value: negative ? -combined : combined,
    scale: fracPart.length,
  };
}

function formatScaled(dec: ScaledDecimal, decimals: number): string {
  const negative = dec.value < 0n;
  const abs = negative ? -dec.value : dec.value;

  let scaled = abs;
  if (dec.scale < decimals) {
    scaled = abs * 10n ** BigInt(decimals - dec.scale);
  } else if (dec.scale > decimals) {
    const divisor = 10n ** BigInt(dec.scale - decimals);
    const half = divisor / 2n;
    scaled = (abs + half) / divisor;
  }

  const digits = scaled.toString().padStart(decimals + 1, "0");
  const intRaw = decimals > 0 ? digits.slice(0, -decimals) : digits;
  const fracRaw = decimals > 0 ? digits.slice(-decimals) : "";
  const intWithCommas = intRaw.replace(/\B(?=(\d{3})+(?!\d))/g, ",");
  const sign = negative && scaled !== 0n ? "-" : "";
  return decimals > 0 ? `${sign}${intWithCommas}.${fracRaw}` : `${sign}${intWithCommas}`;
}

function scaledMoney(amount: ScaledDecimal, currency: Currency): string {
  const decimals = currency === "KRW" ? 0 : 2;
  const formatted = formatScaled(amount, decimals);
  return currency === "KRW" ? `${formatted} KRW` : `$${formatted}`;
}

export function compactDecimal(raw: string): string {
  return raw.includes(".") ? raw.replace(/0+$/, "").replace(/\.$/, "") : raw;
}

export function ratio(numerator: bigint, denominator: bigint): string {
  if (denominator <= 0n) throw new RangeError("Expected a positive divisor");
  const magnitude = numerator < 0n ? -numerator : numerator;
  const units = (magnitude * 100_000_000n + denominator / 2n) / denominator;
  return formatScaled({ value: numerator < 0n ? -units : units, scale: 8 }, 8).replaceAll(",", "");
}

/** Rounds half-up to at most `maxDecimals` places and drops trailing zeros. */
export function roundDecimal(raw: string, maxDecimals: number): string {
  const dec = parseScaled(raw);
  return compactDecimal(formatScaled(dec, Math.min(dec.scale, maxDecimals)));
}

export function percent(fraction: string, maxDecimals = Infinity): string {
  const { value, scale } = parseScaled(fraction);
  return `${compactDecimal(formatScaled({ value: value * 100n, scale }, Math.min(scale, maxDecimals)))}%`;
}

export function productMoney(amount: string, multiplier: string, currency: Currency): string {
  const base = parseScaled(amount);
  const factor = parseScaled(multiplier);
  return scaledMoney({ value: base.value * factor.value, scale: base.scale + factor.scale }, currency);
}

export function differenceMoney(final: string, initial: string, currency: Currency): string {
  const end = parseScaled(final);
  const start = parseScaled(initial);
  const scale = Math.max(end.scale, start.scale);
  const value = end.value * 10n ** BigInt(scale - end.scale) - start.value * 10n ** BigInt(scale - start.scale);
  const amount = scaledMoney({ value: value < 0n ? -value : value, scale }, currency);
  return `${decimalSign(amount) === 0 ? "" : value < 0n ? "-" : "+"}${amount}`;
}

export function computePositionMetrics(pos: Position): {
  marketValue: string;
  unrealizedPnl: string;
  isPositive: boolean;
  isNegative: boolean;
} {
  const qty = parseScaled(pos.quantity);
  const last = parseScaled(pos.last_price);
  const avg = parseScaled(pos.avg_cost);

  const marketScaled: ScaledDecimal = {
    value: qty.value * last.value,
    scale: qty.scale + last.scale,
  };

  const commonPriceScale = Math.max(last.scale, avg.scale);
  const lastNorm = last.value * 10n ** BigInt(commonPriceScale - last.scale);
  const avgNorm = avg.value * 10n ** BigInt(commonPriceScale - avg.scale);
  const pnlScaled: ScaledDecimal = {
    value: (lastNorm - avgNorm) * qty.value,
    scale: commonPriceScale + qty.scale,
  };

  const decimals = pos.currency === "KRW" ? 0 : 2;
  const mvStr = formatScaled(marketScaled, decimals);
  const pnlStr = formatScaled(pnlScaled, decimals);
  return {
    marketValue: pos.currency === "KRW" ? `${mvStr} KRW` : `$${mvStr}`,
    unrealizedPnl:
      pos.currency === "KRW"
        ? `${pnlScaled.value > 0n ? "+" : ""}${pnlStr} KRW`
        : `${pnlScaled.value > 0n ? "+" : ""}$${pnlStr}`,
    isPositive: pnlScaled.value > 0n,
    isNegative: pnlScaled.value < 0n,
  };
}

export function compareDecimal(left: string, right: string): -1 | 0 | 1 {
  const a = parseScaled(left);
  const b = parseScaled(right);
  const scale = Math.max(a.scale, b.scale);
  const x = a.value * 10n ** BigInt(scale - a.scale);
  const y = b.value * 10n ** BigInt(scale - b.scale);
  return x < y ? -1 : x > y ? 1 : 0;
}

export function multiplyDecimal(left: string, right: string): string {
  const a = parseScaled(left);
  const b = parseScaled(right);
  const scale = a.scale + b.scale;
  return formatScaled({ value: a.value * b.value, scale }, scale).replaceAll(",", "");
}

export function subtractDecimal(left: string, right: string): string {
  const a = parseScaled(left);
  const b = parseScaled(right);
  const scale = Math.max(a.scale, b.scale);
  const value = a.value * 10n ** BigInt(scale - a.scale) - b.value * 10n ** BigInt(scale - b.scale);
  return formatScaled({ value, scale }, scale).replaceAll(",", "");
}

export function addDecimal(left: string, right: string): string {
  return subtractDecimal(left, right.trim().startsWith("-") ? right.trim().slice(1) : `-${right.trim()}`);
}

/** Moves the decimal point, exactly. `shiftDecimal("7.5", -2)` is `"0.075"`. */
export function shiftDecimal(raw: string, places: number): string {
  const { value, scale } = parseScaled(raw);
  const shifted = scale - places;
  const decimal = shifted < 0 ? { value: value * 10n ** BigInt(-shifted), scale: 0 } : { value, scale: shifted };
  return compactDecimal(formatScaled(decimal, decimal.scale).replaceAll(",", ""));
}

/** `(value - base) / base` as a fraction, or null when the base cannot divide. */
export function changeFraction(value: string, base: string): string | null {
  if (decimalSign(base) <= 0) return null;
  const difference = parseScaled(subtractDecimal(value, base));
  const divisor = parseScaled(base);
  const scale = Math.max(difference.scale, divisor.scale);
  return ratio(
    difference.value * 10n ** BigInt(scale - difference.scale),
    divisor.value * 10n ** BigInt(scale - divisor.scale),
  );
}

export function signedPercent(fraction: string, decimals = 2): string {
  const { value, scale } = parseScaled(fraction);
  const text = formatScaled({ value: value * 100n, scale }, decimals);
  return `${decimalSign(text) > 0 ? "+" : ""}${text}%`;
}

/** A price without its currency, for columns whose header or row already names the market. */
export function formatPrice(raw: string, currency: Currency): string {
  return formatScaled(parseScaled(raw), currency === "KRW" ? 0 : 2);
}

export function formatAmount(raw: string, currency: Currency, locale: "ko" | "en" = "ko"): string {
  const text = formatPrice(raw, currency);
  if (currency === "KRW") return locale === "ko" ? `${text}원` : `₩${text}`;
  return text.startsWith("-") ? `-$${text.slice(1)}` : `$${text}`;
}

export function signedAmount(raw: string, currency: Currency, locale: "ko" | "en" = "ko"): string {
  const text = formatAmount(raw, currency, locale);
  return `${decimalSign(formatPrice(raw, currency)) > 0 ? "+" : ""}${text}`;
}

/** Text color class for a price direction. Red and blue mean nothing else in this app. */
export function directionClass(raw: string | null | undefined): string {
  const sign = raw ? decimalSign(raw) : 0;
  return sign > 0 ? "text-profit" : sign < 0 ? "text-loss" : "text-muted-foreground";
}
