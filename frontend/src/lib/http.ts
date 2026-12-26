import { z } from "zod";

import { ApiRequestError } from "@/lib/api";
import { ApiErrorBodySchema } from "@/lib/schemas";

const PlainDetailSchema = z.object({ detail: z.string().min(1) });

/**
 * One typed call to `/api/v1`. The server answers errors in two shapes, `{code, message}` and
 * `{detail}`. Both become an `ApiRequestError` whose message can be shown.
 */
export async function requestJson<T>(path: string, schema: z.ZodType<T, z.ZodTypeDef, unknown>, init?: RequestInit): Promise<T> {
  const base = (process.env.NEXT_PUBLIC_API_BASE_URL ?? "").replace(/\/+$/, "");
  const response = await fetch(`${base}/api/v1${path}`, { ...init, headers: { "content-type": "application/json", ...init?.headers } });
  const text = await response.text();
  let body: unknown = null;
  if (text) {
    try {
      body = JSON.parse(text);
    } catch {
      throw new ApiRequestError(response.status, "invalid_json", `Backend returned non-JSON response (HTTP ${response.status})`);
    }
  }
  if (!response.ok) {
    const known = ApiErrorBodySchema.safeParse(body).data;
    if (known) throw new ApiRequestError(response.status, known.code, known.message, known.detail ?? null);
    const detail = PlainDetailSchema.safeParse(body).data?.detail ?? null;
    throw new ApiRequestError(response.status, "http_error", detail ?? `Request failed with HTTP ${response.status}`, detail);
  }
  const parsed = schema.safeParse(body);
  if (!parsed.success) {
    throw new ApiRequestError(response.status, "schema_validation_failed",
      `Wire payload validation failed for ${path}: ${parsed.error.issues[0]?.message ?? "invalid shape"}`);
  }
  return parsed.data;
}

/** For answers without a body, such as 204. */
export const NothingSchema = z.unknown().transform(() => undefined);

export function sendJson(method: "POST" | "PUT" | "PATCH" | "DELETE", body?: unknown, signal?: AbortSignal): RequestInit {
  return { method, signal, ...(body === undefined ? {} : { body: JSON.stringify(body) }) };
}
