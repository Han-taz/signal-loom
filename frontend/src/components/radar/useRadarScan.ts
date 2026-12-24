import { useCallback, useEffect, useRef, useState } from "react";

import { useI18n } from "@/design-system/i18n";
import type { FetchLike } from "@/lib/api";
import { getRadarBriefing, triggerRadarScan } from "@/lib/radar-api";
import type { RadarBriefingResponse } from "@/lib/radar-schemas";

const POLL_INTERVAL_MS = 2_000;
/** Tier-1 scans take from 20 seconds with warm caches to about 90 seconds. */
const MAX_FOLLOW_MS = 300_000;

interface RadarScanOptions {
  briefing: RadarBriefingResponse | null;
  /** Must be referentially stable. A new identity restarts the time limit. */
  onBriefing: (next: RadarBriefingResponse) => void;
  limit?: number;
  fetchImpl?: FetchLike;
  baseUrl?: string;
}

/**
 * Trigger a background radar scan and re-read the briefing until the server reports it finished.
 * Also follows a scan that was already running when the briefing was first loaded.
 */
export function useRadarScan({ briefing, onBriefing, limit, fetchImpl, baseUrl }: RadarScanOptions) {
  const { locale } = useI18n();
  const ko = locale === "ko";
  const [requesting, setRequesting] = useState(false);
  /** The server accepted a scan and no later briefing has reported it finished. */
  const [accepted, setAccepted] = useState(false);
  const [failure, setFailure] = useState<"trigger" | "timeout" | null>(null);
  const requestRef = useRef<AbortController | null>(null);
  useEffect(() => () => requestRef.current?.abort(), []);

  const following = (accepted || briefing?.is_scanning === true) && failure !== "timeout";

  useEffect(() => {
    if (!following) return;
    const controller = new AbortController();
    const { signal } = controller;
    let timer = window.setTimeout(poll, POLL_INTERVAL_MS);
    const deadline = window.setTimeout(() => {
      setAccepted(false);
      setFailure("timeout");
    }, MAX_FOLLOW_MS);
    async function poll() {
      try {
        const next = await getRadarBriefing({ limit, fetchImpl, baseUrl, signal });
        if (signal.aborted) return;
        onBriefing(next);
        if (!next.is_scanning) {
          setAccepted(false);
          return;
        }
      } catch {
        // One failed read does not end the scan. The deadline bounds repeated failures.
        if (signal.aborted) return;
      }
      timer = window.setTimeout(poll, POLL_INTERVAL_MS);
    }
    return () => {
      window.clearTimeout(timer);
      window.clearTimeout(deadline);
      controller.abort();
    };
  }, [baseUrl, fetchImpl, following, limit, onBriefing]);

  const startScan = useCallback(async () => {
    if (requestRef.current) return;
    const controller = new AbortController();
    const { signal } = controller;
    requestRef.current = controller;
    setRequesting(true);
    setFailure(null);
    try {
      await triggerRadarScan({ scope: "tier1", fetchImpl, baseUrl, signal });
      if (!signal.aborted) setAccepted(true);
    } catch {
      if (!signal.aborted) setFailure("trigger");
    } finally {
      requestRef.current = null;
      if (!signal.aborted) setRequesting(false);
    }
  }, [baseUrl, fetchImpl]);

  const scanError =
    failure === "trigger"
      ? ko
        ? "시장 스캔 요청에 실패했어요. 잠시 후 다시 시도해 주세요."
        : "The market scan request failed. Try again shortly."
      : failure === "timeout"
        ? ko
          ? "스캔이 예상보다 오래 걸리고 있어요. 잠시 후 다시 확인해 주세요."
          : "The scan is taking longer than expected. Check back shortly."
        : null;

  return { scanning: requesting || following, scanError, startScan };
}
