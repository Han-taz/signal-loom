import { z } from "zod";

import { requestJson } from "@/lib/http";

const ChannelsSchema = z.object({
  channels: z.array(z.object({ name: z.string(), configured: z.boolean() })),
  /** Alerts that no channel has accepted, and when the oldest of them happened. */
  undelivered: z.number().int().nonnegative(),
  failed_since_utc: z.string().nullable(),
});
export type NotificationChannels = z.infer<typeof ChannelsSchema>;

/** Which channels the server really has. It never sends a token or an address. */
export const listNotificationChannels = (signal?: AbortSignal): Promise<NotificationChannels> =>
  requestJson("/notifications/channels", ChannelsSchema, { signal });
