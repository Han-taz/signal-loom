import { describe, expect, it } from "vitest";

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
});
