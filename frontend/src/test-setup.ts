import "@testing-library/jest-dom/vitest";

import { afterEach, vi } from "vitest";

import { navigation } from "@/test/navigation";
import { takeRawText, watchForRawText } from "@/test/plain-korean";

// Recent Node versions define an unusable global localStorage that hides jsdom's.
const stored = new Map<string, string>();
const storage: Storage = {
  get length() { return stored.size; },
  clear: () => stored.clear(),
  getItem: (key) => stored.get(key) ?? null,
  key: (index) => [...stored.keys()][index] ?? null,
  removeItem: (key) => { stored.delete(key); },
  setItem: (key, value) => { stored.set(key, String(value)); },
};
// Some suites run in the node environment, which has no window.
if (typeof window !== "undefined") Object.defineProperty(window, "localStorage", { configurable: true, value: storage });

vi.mock("next/navigation", () => ({
  usePathname: () => navigation.path,
  useRouter: () => ({ push: navigation.push, replace: navigation.replace }),
}));

if (typeof window !== "undefined") watchForRawText();

afterEach(() => {
  const raw = takeRawText();
  if (raw.length > 0) throw new Error(`Raw codes or English on a Korean screen:\n${raw.join("\n")}`);
});
afterEach(() => {
  if (typeof window !== "undefined") document.documentElement.lang = "ko";
  navigation.path = "/";
  navigation.push.mockReset();
  navigation.replace.mockReset();
  if (typeof window === "undefined") return;
  window.localStorage.clear();
  window.history.replaceState(null, "", "/");
});

if (typeof globalThis.ResizeObserver === "undefined") {
  class ResizeObserverShim {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
  }
  globalThis.ResizeObserver =
    ResizeObserverShim as unknown as typeof ResizeObserver;
}
