import { NothingSchema, requestJson, sendJson } from "@/lib/http";
import {
  MacroEventSchema, NullableSleepMorningDigestSchema, SleepModeConfigUpdateSchema, SleepModeStatusResponseSchema,
  type MacroEvent, type MacroEventCreateRequest, type SleepModeConfigUpdate, type SleepModeStatusResponse, type SleepMorningDigest,
} from "@/lib/sleep-schemas";

const BASE = "/risk/sleep-mode";

export const getSleepModeStatus = (signal?: AbortSignal): Promise<SleepModeStatusResponse> =>
  requestJson(BASE, SleepModeStatusResponseSchema, { signal });

export const updateSleepModeConfig = async (config: SleepModeConfigUpdate): Promise<SleepModeStatusResponse> =>
  requestJson(BASE, SleepModeStatusResponseSchema, sendJson("POST", SleepModeConfigUpdateSchema.parse(config)));

export const createMacroEvent = (event: MacroEventCreateRequest): Promise<MacroEvent> =>
  requestJson(`${BASE}/events`, MacroEventSchema, sendJson("POST", event));

export const toggleMacroEvent = (event_id: string, enabled: boolean): Promise<MacroEvent> =>
  requestJson(`${BASE}/events`, MacroEventSchema, sendJson("POST", { event_id, enabled }));

export const deleteMacroEvent = (eventId: string): Promise<void> =>
  requestJson(`${BASE}/events/${encodeURIComponent(eventId)}`, NothingSchema, sendJson("DELETE"));

export const getLatestSleepDigest = (signal?: AbortSignal): Promise<SleepMorningDigest | null> =>
  requestJson(`${BASE}/digest/latest`, NullableSleepMorningDigestSchema, { signal });
