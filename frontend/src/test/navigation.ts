import { vi } from "vitest";

/** Stands in for the Next.js router. `navigation.path` is what `usePathname` returns. */
export const navigation = { path: "/", push: vi.fn(), replace: vi.fn() };
