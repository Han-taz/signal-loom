import { useCallback, useEffect, useState } from "react";
import { z } from "zod";

import { listWatches } from "@/lib/agent-api";
import type { Watch, WatchList } from "@/lib/agent-schemas";
import type { SignalLoomApiClient } from "@/lib/api";
import { resourceData, usePolledResource, type Resource } from "@/lib/trading/resource";
import { readPref, writePref } from "@/lib/viewer-prefs";

const SEEN = "agent.alerts.seen";
const POLL_MS = 60_000;

export interface Alerts {
  resource: Resource<WatchList>;
  refresh: () => Promise<void>;
  /** Fired since this viewer last looked. The app shows them, because a notification channel is optional. */
  fired: readonly Watch[];
  markSeen: () => void;
}

/** Price and time watches. Read while the pane is closed too, so a fired one is counted on its tab. */
export function useAlerts(client: SignalLoomApiClient): Alerts {
  const load = useCallback((signal: AbortSignal) => listWatches(client, signal), [client]);
  const { resource, refresh } = usePolledResource(load, POLL_MS);
  const [seen, setSeen] = useState("");
  useEffect(() => setSeen(readPref(SEEN, z.string()) ?? ""), []);
  const fired = (resourceData(resource)?.watches ?? []).filter(({ last_triggered_at_utc: at }) => at !== null && Date.parse(at) > (Date.parse(seen) || 0));
  const newest = fired.reduce((latest, { last_triggered_at_utc: at }) => (at !== null && Date.parse(at) > (Date.parse(latest) || 0) ? at : latest), seen);
  const markSeen = useCallback(() => {
    setSeen(newest);
    writePref(SEEN, newest);
  }, [newest]);
  return { resource, refresh, fired, markSeen };
}
