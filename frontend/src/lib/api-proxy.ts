const SAFE_SEGMENT_RE = /^[A-Za-z0-9._:@-]+$/;
export const MAX_PROXY_BODY_BYTES = 2 * 1024 * 1024;
const DEFAULT_PROXY_TIMEOUT_MS = 30_000;
const EXTENDED_PROXY_TIMEOUT_MS = 90_000;
const EXTENDED_TIMEOUT_PREFIXES = new Set(["copilot", "ai", "gurus", "radar", "smart-money", "shadow"]);

export interface ProxyOptions {
  backendBaseUrl?: string;
  fetchImpl?: typeof fetch;
  timeoutMs?: number;
  maxBodyBytes?: number;
}

function resolveTimeoutMs(segments: readonly string[], explicit?: number): number {
  if (typeof explicit === "number" && explicit > 0) return explicit;
  const first = segments[0]?.toLowerCase() ?? "";
  if (EXTENDED_TIMEOUT_PREFIXES.has(first) || segments.some((s) => s.toLowerCase().includes("backtest"))) {
    return EXTENDED_PROXY_TIMEOUT_MS;
  }
  return DEFAULT_PROXY_TIMEOUT_MS;
}

function jsonError(status: number, code: string, message: string): Response {
  return new Response(
    JSON.stringify({ code, message, detail: null }),
    {
      status,
      headers: {
        "content-type": "application/json",
        "cache-control": "no-store",
      },
    },
  );
}

export function resolveBackendBaseUrl(explicit?: string): string {
  const candidate = (
    explicit ??
    process.env.BACKEND_INTERNAL_URL ??
    "http://127.0.0.1:8000"
  ).trim();

  if (!/^https?:\/\/[^/\s]+/i.test(candidate)) {
    throw new Error("Invalid BACKEND_INTERNAL_URL scheme");
  }
  return candidate.replace(/\/+$/, "");
}

export async function forwardApiRequest(
  request: Request,
  segments: readonly string[],
  options?: ProxyOptions,
): Promise<Response> {
  if (segments.length === 0) {
    return jsonError(400, "invalid_proxy_path", "Empty API proxy path.");
  }

  for (const segment of segments) {
    if (
      segment.length === 0 ||
      segment === "." ||
      segment === ".." ||
      !SAFE_SEGMENT_RE.test(segment)
    ) {
      return jsonError(
        400,
        "invalid_proxy_path",
        "Rejected unsafe API proxy path segment.",
      );
    }
  }

  let baseUrl: string;
  try {
    baseUrl = resolveBackendBaseUrl(options?.backendBaseUrl);
  } catch {
    return jsonError(
      500,
      "invalid_proxy_config",
      "Backend proxy base URL is misconfigured.",
    );
  }

  const incomingUrl = new URL(request.url);
  const encodedPath = segments.map((seg) => encodeURIComponent(seg)).join("/");
  const targetUrl = `${baseUrl}/api/v1/${encodedPath}${incomingUrl.search}`;

  const headers = new Headers();
  const contentType = request.headers.get("content-type");
  if (contentType) {
    headers.set("content-type", contentType);
  }
  const apiToken = process.env.SIGNALLOOM_API_AUTH_TOKEN?.trim();
  if (apiToken) {
    headers.set("x-signalloom-token", apiToken);
  }

  const maxBytes = options?.maxBodyBytes ?? MAX_PROXY_BODY_BYTES;
  const contentLengthHeader = request.headers.get("content-length");
  if (contentLengthHeader) {
    const declared = Number(contentLengthHeader);
    if (Number.isFinite(declared) && declared > maxBytes) {
      return jsonError(413, "payload_too_large", "Request body exceeds proxy size limit.");
    }
  }

  const method = request.method.toUpperCase();
  const body =
    method === "GET" || method === "HEAD" || method === "DELETE"
      ? undefined
      : await request.text();
  if (body !== undefined && new TextEncoder().encode(body).byteLength > maxBytes) {
    return jsonError(413, "payload_too_large", "Request body exceeds proxy size limit.");
  }

  const fetchImpl = options?.fetchImpl ?? fetch;
  const timeoutMs = resolveTimeoutMs(segments, options?.timeoutMs);
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);

  let upstream: Response;
  try {
    upstream = await fetchImpl(targetUrl, {
      method,
      headers,
      body,
      cache: "no-store",
      signal: controller.signal,
    });
  } catch (err) {
    const isTimeout =
      controller.signal.aborted ||
      (err instanceof Error && err.name === "AbortError");
    if (isTimeout) {
      return jsonError(
        504,
        "backend_timeout",
        "SignalLoom backend request timed out.",
      );
    }
    return jsonError(
      502,
      "backend_unreachable",
      "Unable to reach SignalLoom backend.",
    );
  } finally {
    clearTimeout(timer);
  }

  if (upstream.status === 204) {
    return new Response(null, {
      status: 204,
      headers: { "cache-control": "no-store" },
    });
  }

  const upstreamContentType = upstream.headers.get("content-type") ?? "application/json";
  const responseHeaders = new Headers();
  responseHeaders.set("content-type", upstreamContentType);
  responseHeaders.set("cache-control", "no-store");
  const revisionHeader = upstream.headers.get("x-workflow-revision");
  if (revisionHeader) {
    responseHeaders.set("x-workflow-revision", revisionHeader);
  }

  // Pass NDJSON streams through without buffering the whole payload in memory
  if (upstreamContentType.includes("application/x-ndjson") && upstream.body) {
    return new Response(upstream.body, {
      status: upstream.status,
      headers: responseHeaders,
    });
  }

  const upstreamBody = await upstream.text();
  return new Response(upstreamBody, {
    status: upstream.status,
    headers: responseHeaders,
  });
}
