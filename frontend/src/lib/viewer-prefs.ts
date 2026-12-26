import type { z } from "zod";

/** Per-viewer conveniences only. Anything the server must know about never lives here. */
export function readPref<T>(key: string, schema: z.ZodType<T, z.ZodTypeDef, unknown>): T | null {
  try {
    const raw = window.localStorage.getItem(`signalloom.${key}`);
    if (raw === null) return null;
    return schema.safeParse(JSON.parse(raw)).data ?? null;
  } catch {
    return null;
  }
}

export function writePref(key: string, value: unknown): void {
  try {
    window.localStorage.setItem(`signalloom.${key}`, JSON.stringify(value));
  } catch {
    // Private windows and full storage only lose the convenience.
  }
}
