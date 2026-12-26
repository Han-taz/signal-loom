import { z } from "zod";

import { requestJson, sendJson } from "@/lib/http";
import { WireDecimalSchema } from "@/lib/radar-schemas";
import { SymbolSchema, type SymbolId } from "@/lib/schemas";

export const RANK_FACTORS = ["momentum", "low_volatility", "drawdown", "trend_distance"] as const;
export type RankFactorKind = (typeof RANK_FACTORS)[number];
export const RANK_SIZE = { min: 3, max: 50 } as const;

/** Mirrors `UniverseRankConfig` on the server. Weights must sum to exactly 1. */
export interface RankConfig {
  symbols: SymbolId[];
  factors: { kind: RankFactorKind; lookback: number; skip_recent: number; weight: string }[];
  top_n: number;
  keep_rank: number;
  cadence: "weekly" | "monthly" | "quarterly";
  weighting: "equal" | "inverse_volatility";
  require_positive_momentum: boolean;
  order_kind: "market" | "limit";
}

export const RankPreviewSchema = z.object({
  period_start: z.string(),
  ranked_on: z.string().nullable(),
  symbols: z.array(z.object({
    symbol: SymbolSchema,
    rank: z.number().int().nullable(),
    score: WireDecimalSchema.nullable(),
    /** In the order of `config.factors`. Empty when the symbol could not be scored. */
    values: z.array(WireDecimalSchema),
    target_weight: WireDecimalSchema.nullable(),
    excluded: z.enum(["no_bars", "short_history", "negative_momentum"]).nullable(),
  })),
});
export type RankPreview = z.infer<typeof RankPreviewSchema>;
export type RankedSymbol = RankPreview["symbols"][number];

export const previewRank = (config: RankConfig, signal?: AbortSignal): Promise<RankPreview> =>
  requestJson("/quant/rank/preview", RankPreviewSchema, sendJson("POST", { config }, signal));

/** Equal shares with two decimals. The first takes the rest, so they always sum to 1. */
export function equalWeights(count: number): string[] {
  const share = Math.floor(100 / count);
  return Array.from({ length: count }, (_, index) => {
    const percent = index === 0 ? 100 - share * (count - 1) : share;
    return percent === 100 ? "1" : `0.${String(percent).padStart(2, "0")}`;
  });
}
