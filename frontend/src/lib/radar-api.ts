import { requestJson, sendJson } from "@/lib/http";
import {
  EvidenceSnapshotSchema, RadarBriefingDeliveryResultSchema, RadarBriefingResponseSchema, RadarScanTriggerResponseSchema,
  type EvidenceSnapshot, type RadarBriefingDeliveryResult, type RadarBriefingResponse, type RadarScanScope, type RadarScanTriggerResponse,
} from "@/lib/radar-schemas";

/** The most the server returns in one answer. Filters run in the browser over this list. */
export const RADAR_LIMIT = 100;

export const getRadarBriefing = (signal?: AbortSignal): Promise<RadarBriefingResponse> =>
  requestJson(`/radar/briefing?limit=${RADAR_LIMIT}`, RadarBriefingResponseSchema, { signal });

export const triggerRadarScan = (scope: RadarScanScope, signal?: AbortSignal): Promise<RadarScanTriggerResponse> =>
  requestJson("/radar/scan", RadarScanTriggerResponseSchema, sendJson("POST", { scope, refresh: false }, signal));

export const getEvidenceSnapshot = (hash: string, signal?: AbortSignal): Promise<EvidenceSnapshot> =>
  requestJson(`/radar/evidence/${encodeURIComponent(hash)}`, EvidenceSnapshotSchema, { signal });

export const sendTestRadarBriefing = (): Promise<RadarBriefingDeliveryResult> =>
  requestJson("/radar/briefing/send-test", RadarBriefingDeliveryResultSchema, sendJson("POST"));
