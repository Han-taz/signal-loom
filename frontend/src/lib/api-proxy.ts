const SAFE_SEGMENT_RE = /^[A-Za-z0-9._:@-]+$/;

export interface ProxyOptions {
  backendBaseUrl?: string;
  fetchImpl?: typeof fetch;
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

  const method = request.method.toUpperCase();
  const body =
    method === "GET" || method === "HEAD" || method === "DELETE"
      ? undefined
      : await request.text();

  const fetchImpl = options?.fetchImpl ?? fetch;
  let upstream: Response;
  try {
    upstream = await fetchImpl(targetUrl, {
      method,
      headers,
      body,
      cache: "no-store",
    });
  } catch {
    return jsonError(
      502,
      "backend_unreachable",
      "Unable to reach SignalLoom backend.",
    );
  }

  if (upstream.status === 204) {
    return new Response(null, {
      status: 204,
      headers: { "cache-control": "no-store" },
    });
  }

  const upstreamBody = await upstream.text();
  const responseHeaders = new Headers();
  responseHeaders.set(
    "content-type",
    upstream.headers.get("content-type") ?? "application/json",
  );
  responseHeaders.set("cache-control", "no-store");

  return new Response(upstreamBody, {
    status: upstream.status,
    headers: responseHeaders,
  });
}
