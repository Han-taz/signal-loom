import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it } from "vitest";

import { CopilotPanel } from "@/components/copilot/CopilotPanel";
import { I18nProvider } from "@/design-system/i18n";
import { ThemeProvider } from "@/design-system/theme-provider";
import { SignalLoomApiClient } from "@/lib/api";

afterEach(cleanup);

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });

/** A backend whose first `stalled` chat turns never answer until they are aborted. */
function renderPanel(stalled: number, stalledReply?: () => Response) {
  const turns: { message: string; aborted: boolean }[] = [];
  const client = new SignalLoomApiClient("http://test", async (input, init) => {
    const url = String(input);
    if (url.includes("/llm/models")) return json({ configured: false, default_model: "", models: [] });
    if (!url.endsWith("/copilot/turn")) return json([]);
    const turn = { message: (JSON.parse(String(init?.body)) as { message: string }).message, aborted: false };
    turns.push(turn);
    if (turns.length > stalled) {
      return json({ turn_id: "t-ok", intent: "general_help", reply_text: "정상 답변", surfaces: [] });
    }
    if (stalledReply) return stalledReply();
    return new Promise<Response>((_resolve, reject) => {
      init?.signal?.addEventListener("abort", () => {
        turn.aborted = true;
        reject(new DOMException("Aborted", "AbortError"));
      });
    });
  });
  render(
    <I18nProvider>
      <ThemeProvider>
        <CopilotPanel client={client} context={{ page: "/" }} />
      </ThemeProvider>
    </I18nProvider>,
  );
  return turns;
}

async function send(text: string) {
  fireEvent.change(screen.getByTestId("copilot-input"), { target: { value: text } });
  await userEvent.click(screen.getByTestId("copilot-send-btn"));
}

describe("stopping a chat answer", () => {
  it("aborts the request, frees the composer, and offers to send the same message again", async () => {
    const turns = renderPanel(1);
    expect(screen.queryByTestId("copilot-stop-btn")).toBeNull();
    await send("손절 5% 추가해줘");

    await userEvent.click(await screen.findByRole("button", { name: "답변 중지" }));
    expect(await screen.findByText(/답변을 중지했어요/)).toBeVisible();
    expect(turns).toEqual([{ message: "손절 5% 추가해줘", aborted: true }]);
    expect(screen.getByTestId("copilot-input")).toBeEnabled();
    expect(screen.queryByRole("alert")).toBeNull();
    expect(screen.queryByText("규칙 엔진")).toBeNull();

    await userEvent.click(screen.getByRole("button", { name: "손절 5% 추가해줘" }));
    expect(await screen.findByText("정상 답변")).toBeVisible();
    expect(screen.queryByTestId("copilot-stop-btn")).toBeNull();
  });

  it("drops the running answer when a new chat starts, without writing into it", async () => {
    const turns = renderPanel(1);
    await send("첫 질문");
    await screen.findByTestId("copilot-stop-btn");
    await userEvent.click(screen.getByRole("button", { name: /새 대화/ }));
    await waitFor(() => expect(turns[0]?.aborted).toBe(true));
    expect(screen.queryByText(/답변을 중지했어요/)).toBeNull();
    expect(screen.queryByText("첫 질문")).toBeNull();
    expect(screen.getByTestId("copilot-input")).toBeEnabled();
  });

  it("explains a model timeout in plain words", async () => {
    renderPanel(1, () => json({ code: "backend_timeout", message: "timed out", detail: null }, 504));
    await send("질문");
    expect(await screen.findByRole("alert")).toHaveTextContent("AI 모델이 제시간에 답하지 않았어요");
    expect(screen.getByTestId("copilot-input")).toBeEnabled();
  });
});
