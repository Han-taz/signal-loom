// @vitest-environment node
// The proxy runs on the server, where Request and AbortSignal come from Node.
import { describe, expect, it, vi } from "vitest";

import { forwardApiRequest } from "@/lib/api-proxy";

describe("Same-origin API proxy (/api/v1/[...path])", () => {
  it("forwards GET requests with query parameters and preserves status and JSON body", async () => {
    let seenUrl = "";
    let seenMethod = "";
    const fakeFetch: typeof fetch = async (input, init) => {
      seenUrl = String(input);
      seenMethod = init?.method ?? "GET";
      return new Response(JSON.stringify([{ id: "ord-1" }]), {
        status: 200,
        headers: { "content-type": "application/json" },
      });
    };

    const req = new Request("https://macmini.example:8444/api/v1/orders?limit=25", {
      method: "GET",
    });
    const res = await forwardApiRequest(req, ["orders"], {
      backendBaseUrl: "http://backend:8000/",
      fetchImpl: fakeFetch,
    });

    expect(seenMethod).toBe("GET");
    expect(seenUrl).toBe("http://backend:8000/api/v1/orders?limit=25");
    expect(res.status).toBe(200);
    expect(res.headers.get("cache-control")).toBe("no-store");
    expect(await res.json()).toEqual([{ id: "ord-1" }]);
  });

  it("forwards POST bodies and preserves upstream rejection status codes", async () => {
    let seenBody = "";
    const fakeFetch: typeof fetch = async (_input, init) => {
      seenBody = typeof init?.body === "string" ? init.body : "";
      return new Response(
        JSON.stringify({ code: "risk_rejected", message: "limit exceeded", detail: ["max_order"] }),
        { status: 422, headers: { "content-type": "application/json" } },
      );
    };

    const req = new Request("https://macmini.example:8444/api/v1/orders/intents", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ ticker: "005930" }),
    });
    const res = await forwardApiRequest(req, ["orders", "intents"], {
      backendBaseUrl: "http://backend:8000",
      fetchImpl: fakeFetch,
    });

    expect(seenBody).toBe('{"ticker":"005930"}');
    expect(res.status).toBe(422);
    expect(await res.json()).toEqual({
      code: "risk_rejected",
      message: "limit exceeded",
      detail: ["max_order"],
    });
  });

  it("rejects path traversal or empty segments with HTTP 400", async () => {
    const req = new Request("https://macmini.example:8444/api/v1/..");
    const traversal = await forwardApiRequest(req, ["..", "health"], {
      backendBaseUrl: "http://backend:8000",
    });
    expect(traversal.status).toBe(400);
    expect((await traversal.json()).code).toBe("invalid_proxy_path");

    const empty = await forwardApiRequest(req, [], {
      backendBaseUrl: "http://backend:8000",
    });
    expect(empty.status).toBe(400);
  });

  it("returns normalized HTTP 502 JSON when backend is unreachable", async () => {
    const failingFetch: typeof fetch = async () => {
      throw new Error("ECONNREFUSED");
    };
    const req = new Request("https://macmini.example:8444/api/v1/system/status");
    const res = await forwardApiRequest(req, ["system", "status"], {
      backendBaseUrl: "http://backend:8000",
      fetchImpl: failingFetch,
    });

    expect(res.status).toBe(502);
    expect(await res.json()).toEqual({
      code: "backend_unreachable",
      message: "Unable to reach SignalLoom backend.",
      detail: null,
    });
  });

  it("forwards DELETE requests and preserves HTTP 204 No Content without body", async () => {
    let seenMethod = "";
    let seenUrl = "";
    const fakeFetch: typeof fetch = async (input, init) => {
      seenUrl = String(input);
      seenMethod = init?.method ?? "";
      return new Response(null, { status: 204 });
    };

    const req = new Request(
      "https://macmini.example:8444/api/v1/workflows/wf-1",
      { method: "DELETE" },
    );
    const res = await forwardApiRequest(req, ["workflows", "wf-1"], {
      backendBaseUrl: "http://backend:8000",
      fetchImpl: fakeFetch,
    });

    expect(seenMethod).toBe("DELETE");
    expect(seenUrl).toBe("http://backend:8000/api/v1/workflows/wf-1");
    expect(res.status).toBe(204);
    expect(await res.text()).toBe("");
  });

  it("rejects oversized request bodies with HTTP 413 without calling upstream", async () => {
    let called = false;
    const fakeFetch: typeof fetch = async () => {
      called = true;
      return new Response("{}", { status: 200 });
    };
    const req = new Request("https://macmini.example/api/v1/workflows", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: "x".repeat(256),
    });
    const res = await forwardApiRequest(req, ["workflows"], {
      backendBaseUrl: "http://backend:8000",
      fetchImpl: fakeFetch,
      maxBodyBytes: 64,
    });
    expect(res.status).toBe(413);
    expect((await res.json()).code).toBe("payload_too_large");
    expect(called).toBe(false);
  });

  it("returns HTTP 504 when upstream exceeds bounded proxy timeout", async () => {
    const stallingFetch: typeof fetch = (_input, init) =>
      new Promise<Response>((_resolve, reject) => {
        init?.signal?.addEventListener("abort", () => {
          const err = new Error("Aborted");
          err.name = "AbortError";
          reject(err);
        });
      });
    const req = new Request("https://macmini.example/api/v1/system/status");
    const res = await forwardApiRequest(req, ["system", "status"], {
      backendBaseUrl: "http://backend:8000",
      fetchImpl: stallingFetch,
      timeoutMs: 25,
    });
    expect(res.status).toBe(504);
    expect((await res.json()).code).toBe("backend_timeout");
  });

  it.each([
    [["orders", "intents"], 201],
    [["approvals", "a1", "approve"], 201],
    [["schedules", "s1", "run-now"], 201],
    [["quotes", "KRX", "005930"], 504],
  ])("lets %j answer after 60 seconds: %i", async (segments, status) => {
    vi.useFakeTimers();
    try {
      const slowFetch: typeof fetch = (_input, init) =>
        new Promise<Response>((resolve, reject) => {
          setTimeout(() => resolve(new Response("{}", { status: 201 })), 60_000);
          init?.signal?.addEventListener("abort", () => reject(new DOMException("Aborted", "AbortError")));
        });
      const sent = forwardApiRequest(new Request("https://macmini.example/api/v1/x"), segments, {
        backendBaseUrl: "http://backend:8000",
        fetchImpl: slowFetch,
      });
      await vi.advanceTimersByTimeAsync(60_000);
      expect((await sent).status).toBe(status);
    } finally {
      vi.useRealTimers();
    }
  });

  it("cancels a chat turn upstream when the browser stops it, but lets an order finish", async () => {
    async function stopDuring(segments: string[]) {
      const browser = new AbortController();
      let upstreamAborted = false;
      const upstream: typeof fetch = (_input, init) =>
        new Promise<Response>((resolve, reject) => {
          init?.signal?.addEventListener("abort", () => {
            upstreamAborted = true;
            reject(new DOMException("Aborted", "AbortError"));
          });
          setTimeout(() => browser.abort(), 5);
          setTimeout(() => resolve(new Response("{}", { status: 200 })), 40);
        });
      const res = await forwardApiRequest(
        new Request("https://macmini.example/api/v1/x", {
          method: "POST",
          body: "{}",
          signal: browser.signal,
        }),
        segments,
        { backendBaseUrl: "http://backend:8000", fetchImpl: upstream },
      );
      return { status: res.status, upstreamAborted };
    }

    expect(await stopDuring(["copilot", "turn"])).toEqual({ status: 499, upstreamAborted: true });
    expect(await stopDuring(["orders", "intents"])).toEqual({ status: 200, upstreamAborted: false });
  });

  it("preserves x-workflow-revision header from upstream responses", async () => {
    const fakeFetch: typeof fetch = async () =>
      new Response(JSON.stringify({ id: "wf-1" }), {
        status: 201,
        headers: {
          "content-type": "application/json",
          "x-workflow-revision": "4",
        },
      });
    const req = new Request("https://macmini.example/api/v1/workflows", {
      method: "POST",
      body: "{}",
    });
    const res = await forwardApiRequest(req, ["workflows"], {
      backendBaseUrl: "http://backend:8000",
      fetchImpl: fakeFetch,
    });
    expect(res.status).toBe(201);
    expect(res.headers.get("x-workflow-revision")).toBe("4");
  });
});
