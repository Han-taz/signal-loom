import { act, cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { emitFillOrderDraft } from "@/components/copilot/copilot-events";
import { CopilotDrawerButton } from "@/components/copilot/CopilotDrawerButton";
import { I18nProvider } from "@/design-system/i18n";

vi.mock("@/components/copilot/CopilotPanel", () => ({ CopilotPanel: () => null }));

afterEach(cleanup);

describe("CopilotDrawerButton", () => {
  it.each([
    ["/", null],
    ["/studio", "open"],
  ] as const)("on %s, after filling an order draft the drawer is %s", async (page, expected) => {
    render(
      <I18nProvider>
        <CopilotDrawerButton page={page} />
      </I18nProvider>,
    );
    await userEvent.click(screen.getByTestId("open-copilot-btn"));
    act(() => emitFillOrderDraft({} as Parameters<typeof emitFillOrderDraft>[0]));
    expect(screen.queryByTestId("copilot-drawer") ? "open" : null).toBe(expected);
  });
});
