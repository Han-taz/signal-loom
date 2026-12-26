import { z } from "zod";

import { requestJson } from "@/lib/http";
import { CurrencySchema, DecimalStringSchema, type Currency } from "@/lib/schemas";

const DaySchema = z.string().regex(/^\d{4}-\d{2}-\d{2}$/);

export const AccountHistorySchema = z.object({
  currency: CurrencySchema,
  /** The day the app first read the account. Nothing before it exists. */
  started_on: DaySchema.nullable(),
  points: z.array(z.object({
    date: DaySchema,
    equity: DecimalStringSchema,
    /** False while the value was read before that day's close. */
    is_final: z.boolean(),
  })),
  /** The latest session that has opened. Outside a session a moving balance is not a result of today. */
  last_session: z.object({
    date: DaySchema,
    is_today: z.boolean(),
    /** Close against the close before it. Null when one of them was not read. */
    change: DecimalStringSchema.nullable(),
    change_pct: DecimalStringSchema.nullable(),
  }),
  /** Trading days on which nothing was read. They are gaps, not zeros. */
  missing_dates: z.array(DaySchema),
});
export type AccountHistory = z.infer<typeof AccountHistorySchema>;

export function getAccountHistory(currency: Currency, signal?: AbortSignal): Promise<AccountHistory> {
  return requestJson(`/account/history?currency=${currency}`, AccountHistorySchema, { signal });
}
