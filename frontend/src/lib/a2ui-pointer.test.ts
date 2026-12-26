import { describe, expect, it } from "vitest";

import { resolvePointer, setFormPointer } from "@/lib/a2ui-pointer";

describe("pointers from the server", () => {
  const model = { view: { title: "Safe" }, form: { equityFraction: "0.15" }, secrets: { key: "nope" } };

  it("reads only /view and /form", () => {
    expect(resolvePointer(model, "/view/title")).toBe("Safe");
    expect(resolvePointer(model, "/form/equityFraction")).toBe("0.15");
    for (const pointer of ["/secrets/key", "/__proto__/polluted", "/"]) expect(resolvePointer(model, pointer)).toBeUndefined();
  });

  it("writes only to a /form leaf, without touching the original", () => {
    expect(setFormPointer(model, "/view/title", "hacked")).toBe(model);
    expect(setFormPointer(model, "/form/__proto__", "hacked")).toBe(model);
    expect(resolvePointer(setFormPointer(model, "/form/equityFraction", "0.25"), "/form/equityFraction")).toBe("0.25");
    expect(resolvePointer(model, "/form/equityFraction")).toBe("0.15");
  });
});
