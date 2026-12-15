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

export function formatMoney(raw: string, currency: Currency): string {
  const decimals = currency === "KRW" ? 0 : 2;
  const formatted = formatScaled(parseScaled(raw), decimals);
  return currency === "KRW" ? `${formatted} KRW` : `$${formatted}`;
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
