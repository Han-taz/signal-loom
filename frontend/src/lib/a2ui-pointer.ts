/** Strict RFC 6901 JSON Pointer helpers for SignalLoom A2UI v1.0 surfaces. */

const FORBIDDEN_KEYS = new Set(["__proto__", "constructor", "prototype"]);

export function parseSafePointer(pointer: string): string[] | null {
  if (!pointer.startsWith("/") || pointer === "/") return null;
  if (/~(?![01])/.test(pointer)) return null;
  const segments = pointer
    .slice(1)
    .split("/")
    .map((seg) => seg.replace(/~1/g, "/").replace(/~0/g, "~"));
  if (segments.length === 0 || segments.some((s) => s.length === 0 || FORBIDDEN_KEYS.has(s))) {
    return null;
  }
  if (segments[0] !== "view" && segments[0] !== "form") {
    return null;
  }
  return segments;
}

export function resolvePointer(model: Record<string, unknown>, pointer: string): unknown {
  const segments = parseSafePointer(pointer);
  if (!segments) return undefined;
  let current: unknown = model;
  for (const key of segments) {
    if (typeof current !== "object" || current === null || Array.isArray(current)) {
      return undefined;
    }
    const rec = current as Record<string, unknown>;
    if (!Object.prototype.hasOwnProperty.call(rec, key)) {
      return undefined;
    }
    current = rec[key];
  }
  return current;
}

export function resolvePropValue(model: Record<string, unknown>, raw: unknown): unknown {
  if (
    typeof raw === "object" &&
    raw !== null &&
    !Array.isArray(raw) &&
    "@path" in raw &&
    typeof (raw as { "@path": unknown })["@path"] === "string"
  ) {
    return resolvePointer(model, (raw as { "@path": string })["@path"]);
  }
  return raw;
}

/** Update ONLY declared `/form/*` leaves; refuses `/view/*`, root `/`, or prototype keys. */
export function setFormPointer(
  model: Record<string, unknown>,
  pointer: string,
  value: unknown,
): Record<string, unknown> {
  const segments = parseSafePointer(pointer);
  if (!segments || segments[0] !== "form" || segments.length < 2) {
    return model;
  }
  const clone: Record<string, unknown> = structuredClone(model);
  let cursor: Record<string, unknown> = clone;
  for (let i = 0; i < segments.length - 1; i++) {
    const key = segments[i]!;
    const next = cursor[key];
    if (typeof next !== "object" || next === null || Array.isArray(next)) {
      cursor[key] = {};
    }
    cursor = cursor[key] as Record<string, unknown>;
  }
  const leaf = segments[segments.length - 1]!;
  cursor[leaf] = value;
  return clone;
}
