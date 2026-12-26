import { useCallback, useEffect, useRef, useState } from "react";

import { describeFailure } from "@/lib/plain-error";
import { getRadarBriefing, triggerRadarScan } from "@/lib/radar-api";
import type { RadarBriefingResponse, RadarScanScope } from "@/lib/radar-schemas";
import { usePolledResource, type Resource } from "@/lib/trading/resource";

const FOLLOW_MS = 2_000;
/** Without one answer for this long, the page stops saying that a scan is running. */
const MAX_SILENCE_MS = 60_000;

type ScanFailure = { kind: "trigger"; message: string } | { kind: "lost" };

export interface Radar {
  briefing: Resource<RadarBriefingResponse>;
  scanning: boolean;
  failure: ScanFailure | null;
  startScan: (scope: RadarScanScope) => Promise<void>;
  refresh: () => Promise<void>;
}

/** The latest signals, and a scan followed to its end, also when another tab or the schedule started it. */
export function useRadar(): Radar {
  const { resource, refresh } = usePolledResource(getRadarBriefing, 60_000);
  /** Answers read while following a scan. The slow poll overlaps, so the newer answer wins. */
  const [followed, setFollowed] = useState<RadarBriefingResponse | null>(null);
  const [requesting, setRequesting] = useState(false);
  const [accepted, setAccepted] = useState(false);
  const [failure, setFailure] = useState<ScanFailure | null>(null);
  const request = useRef<AbortController | null>(null);
  useEffect(() => () => request.current?.abort(), []);

  const polled = resource.kind === "ready" || resource.kind === "stale" ? resource.data : null;
  const newer = followed && (!polled || Date.parse(followed.generated_at_utc) >= Date.parse(polled.generated_at_utc)) ? followed : null;
  const briefing: Resource<RadarBriefingResponse> = newer ? { kind: "ready", data: newer, loadedAt: Date.parse(newer.generated_at_utc) } : resource;
  const following = (accepted || (newer ?? polled)?.is_scanning === true) && failure?.kind !== "lost";

  useEffect(() => {
    if (!following) return;
    const controller = new AbortController();
    const { signal } = controller;
    let timer = window.setTimeout(poll, FOLLOW_MS);
    const giveUp = () => {
      setAccepted(false);
      setFailure({ kind: "lost" });
    };
    let deadline = window.setTimeout(giveUp, MAX_SILENCE_MS);
    async function poll() {
      try {
        const next = await getRadarBriefing(signal);
        if (signal.aborted) return;
        setFollowed(next);
        window.clearTimeout(deadline);
        deadline = window.setTimeout(giveUp, MAX_SILENCE_MS);
        if (!next.is_scanning) {
          setAccepted(false);
          return;
        }
      } catch {
        // One failed read does not end the scan. The deadline bounds a silent server.
        if (signal.aborted) return;
      }
      timer = window.setTimeout(poll, FOLLOW_MS);
    }
    return () => {
      window.clearTimeout(timer);
      window.clearTimeout(deadline);
      controller.abort();
    };
  }, [following]);

  const startScan = useCallback(async (scope: RadarScanScope) => {
    if (request.current) return;
    const controller = new AbortController();
    request.current = controller;
    setRequesting(true);
    setFailure(null);
    try {
      await triggerRadarScan(scope, controller.signal);
      if (!controller.signal.aborted) setAccepted(true);
    } catch (error) {
      if (!controller.signal.aborted) setFailure({ kind: "trigger", message: describeFailure(error) });
    } finally {
      request.current = null;
      if (!controller.signal.aborted) setRequesting(false);
    }
  }, []);

  return { briefing, scanning: requesting || following, failure, startScan, refresh };
}
