import { act, cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { useTrading } from "@/components/frame/trading";
import { useWorkbench } from "@/components/frame/workbench";
import { fakeClient, json, status, type Handler } from "@/test/fake-server";
import { renderApp } from "@/test/render-app";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.useRealTimers();
});

function RefreshStatus() {
  const { safety, refreshBook } = useTrading();
  return <><button onClick={() => void safety.refresh()}>read status</button><button onClick={() => void refreshBook()}>read book</button></>;
}

function Ask() {
  const { askAgent } = useWorkbench();
  return <button onClick={() => askAgent({ prompt: "왜 거절됐어?", selection: { kind: "order", id: "k1", label: "005930 매수 3" } })}>ask</button>;
}

const halted = (at = "2026-12-18T01:05:00Z") => ({ active: true, reason: "volatility", updated_at_utc: at });
const chip = () => screen.getByTestId("kill-switch-status");

async function confirmHalt(user: ReturnType<typeof userEvent.setup>, reason?: string) {
  await user.click(screen.getByTestId("kill-switch-trigger"));
  if (reason) await user.type(screen.getByLabelText("사유 (기록에 남습니다)"), reason);
  await user.click(screen.getByTestId("kill-switch-confirm"));
}

describe("halting works in every state (X8)", () => {
  const cases: [string, Handler][] = [
    ["the status read fails", (path) => path === "/system/status" ? json({ code: "down", message: "down" }, 503) : undefined],
    ["the first status has not arrived", (path) => path === "/system/status" ? new Promise<Response>(() => {}) : undefined],
    ["every other request fails", (path) => path === "/risk/kill-switch" ? undefined : json({ code: "down", message: "down" }, 503)],
    ["the server says trading is allowed", () => undefined],
  ];
  it.each(cases)("when %s", async (_name, handle) => {
    const user = userEvent.setup();
    const server = fakeClient((path, init) => path === "/risk/kill-switch" ? halted() : handle(path, init));
    renderApp(<p>screen</p>, { client: server.client });
    await confirmHalt(user, "volatility");
    expect(server.sent("/risk/kill-switch").map(({ body }) => body)).toEqual([{ active: true, reason: "volatility" }]);
    await waitFor(() => expect(chip()).toHaveTextContent("전체 정지 중"));
    expect(screen.queryByRole("alertdialog")).toBeNull();
  });

  it("says what a halt also blocks and what it does not cancel", async () => {
    const user = userEvent.setup();
    renderApp(<p>screen</p>, { client: fakeClient().client });
    await user.click(screen.getByTestId("kill-switch-trigger"));
    const dialog = screen.getByRole("alertdialog");
    expect(dialog).toHaveTextContent("손절 매도와 직접 하는 매도도 막히므로");
    expect(dialog).toHaveTextContent("이미 증권사에 접수된 주문은 취소되지 않습니다");
  });
});

describe("the halt state follows the server (F.2)", () => {
  it("does not flip when the server fails, says orders may still go out, and can be tried again", async () => {
    const user = userEvent.setup();
    let fail = true;
    const { client } = fakeClient((path) => {
      if (path !== "/risk/kill-switch") return undefined;
      return fail ? json({ code: "db_error", message: "sqlite busy" }, 500) : halted();
    });
    renderApp(<p>screen</p>, { client });
    await waitFor(() => expect(chip()).toHaveTextContent("정지 꺼짐"));
    await confirmHalt(user);
    const alert = await within(screen.getByRole("alertdialog")).findByRole("alert");
    expect(alert).toHaveTextContent("서버에서 문제가 생겼습니다 (오류 500)");
    expect(alert).toHaveTextContent("아직 주문이 나갈 수 있습니다");
    expect(chip()).toHaveTextContent("정지 여부 모름");
    fail = false;
    await user.click(screen.getByTestId("kill-switch-confirm"));
    await waitFor(() => expect(chip()).toHaveTextContent("전체 정지 중"));
  });

  it("aborts a poll in flight and ignores its late answer after a confirmed halt", async () => {
    const user = userEvent.setup();
    let polls = 0;
    let late!: (response: Response) => void;
    let signal: AbortSignal | null | undefined;
    const { client } = fakeClient((path, init) => {
      if (path === "/risk/kill-switch") return halted();
      if (path !== "/system/status" || ++polls === 1) return undefined;
      signal = init?.signal;
      return new Promise<Response>((resolve) => { late = resolve; });
    });
    renderApp(<RefreshStatus />, { client });
    await waitFor(() => expect(chip()).toHaveTextContent("정지 꺼짐"));
    await user.click(screen.getByText("read status"));
    await confirmHalt(user);
    expect(signal?.aborted).toBe(true);
    await act(async () => late(json(status())));
    expect(chip()).toHaveTextContent("전체 정지 중");
  });

  it("refuses an answer older than the last confirmed one", async () => {
    const user = userEvent.setup();
    let polls = 0;
    const { client } = fakeClient((path) => path === "/system/status"
      ? status(++polls === 1 ? { halted: true, at: "2026-12-18T02:00:00Z" } : { at: "2026-12-18T01:00:00Z" }) : undefined);
    renderApp(<RefreshStatus />, { client });
    await waitFor(() => expect(chip()).toHaveTextContent("전체 정지 중"));
    await user.click(screen.getByText("read status"));
    await waitFor(() => expect(chip()).toHaveTextContent("정지 여부 모름"));
  });

  it("keeps both halting and resuming while a verified halt can no longer be read, each through a dialog", async () => {
    const user = userEvent.setup();
    let down = false;
    const server = fakeClient((path) => {
      if (path === "/system/status") return down ? json({ code: "down", message: "down" }, 503) : status({ halted: true });
      return path === "/risk/kill-switch" ? { active: false, reason: "", updated_at_utc: "2026-12-18T03:00:00Z" } : undefined;
    });
    renderApp(<RefreshStatus />, { client: server.client });
    await waitFor(() => expect(screen.getByTestId("kill-switch-trigger")).toHaveTextContent("거래 재개"));
    down = true;
    await user.click(screen.getByText("read status"));
    await waitFor(() => expect(screen.getByTestId("kill-switch-trigger")).toHaveTextContent("전체 정지"));
    expect(screen.getByTestId("kill-switch-resume")).toBeEnabled();
    down = false;
    await user.click(screen.getByText("read status"));
    await waitFor(() => expect(screen.getByTestId("kill-switch-trigger")).toHaveTextContent("거래 재개"));
    await user.click(screen.getByTestId("kill-switch-trigger"));
    expect(server.sent("/risk/kill-switch")).toHaveLength(0);
    await user.click(screen.getByTestId("kill-switch-confirm"));
    await waitFor(() => expect(chip()).toHaveTextContent("정지 꺼짐"));
    expect(server.sent("/risk/kill-switch")[0]?.body).toEqual({ active: false, reason: "operator-resume" });
  });

  it("treats a status older than 45 seconds as unknown", async () => {
    vi.useFakeTimers();
    let polls = 0;
    const { client } = fakeClient((path) => path === "/system/status" && ++polls > 1 ? new Promise<Response>(() => {}) : undefined);
    renderApp(<p>screen</p>, { client, pollIntervalMs: 15_000 });
    await act(() => vi.advanceTimersByTimeAsync(10));
    expect(chip()).toHaveTextContent("정지 꺼짐");
    await act(() => vi.advanceTimersByTimeAsync(52_000));
    expect(chip()).toHaveTextContent("정지 여부 모름");
    expect(screen.getByTestId("submit-order-intent")).toBeDisabled();
  });
});

describe("regions fail on their own", () => {
  it("keeps halt, dock and ticket when the screen crashes, and recovers that screen alone", async () => {
    vi.spyOn(console, "error").mockImplementation(() => {});
    const user = userEvent.setup();
    let broken = true;
    function Screen() {
      if (broken) throw new Error("chart exploded");
      return <p>recovered</p>;
    }
    const { client } = fakeClient();
    renderApp(<Screen />, { client });
    expect(within(screen.getByRole("main")).getByTestId("panel-error-boundary")).toHaveTextContent("chart exploded");
    expect(screen.getByTestId("kill-switch-trigger")).toBeEnabled();
    expect(screen.getByRole("form", { name: "주문서" })).toBeInTheDocument();
    expect(await screen.findByRole("table", { name: "보유 종목" })).toBeInTheDocument();
    broken = false;
    await user.click(screen.getByTestId("error-boundary-retry-btn"));
    expect(screen.getByText("recovered")).toBeVisible();
  });

  it("shows a failed account as unknown, never as empty or zero, while orders still work", async () => {
    const user = userEvent.setup();
    const { client } = fakeClient((path) => path === "/account/summary" ? json({ code: "broker_unavailable", message: "KIS timeout" }, 503) : undefined);
    renderApp(<p>screen</p>, { client });
    expect(await screen.findByText("보유 종목 정보를 읽지 못했습니다")).toBeVisible();
    expect(screen.queryByText("보유한 종목이 없습니다")).toBeNull();
    expect(screen.getByTestId("broker-state")).toHaveTextContent("응답 없음");
    expect(screen.getByRole("form", { name: "주문서" })).toHaveTextContent("주문 가능 현금확인 안 됨");
    await user.click(screen.getByRole("tab", { name: /^주문 0/ }));
    expect(await screen.findByText("주문이 없습니다")).toBeVisible();
  });

  it("keeps the last good positions when a refresh fails, and says they are old", async () => {
    const user = userEvent.setup();
    let fail = false;
    const { client } = fakeClient((path) => path === "/account/summary" && fail ? json({ code: "x", message: "x" }, 503) : undefined);
    renderApp(<RefreshStatus />, { client });
    await screen.findByRole("table", { name: "보유 종목" });
    fail = true;
    await user.click(screen.getByText("read book"));
    expect(await screen.findByText(/새로 읽지 못했습니다/)).toBeVisible();
    expect(screen.getByRole("table", { name: "보유 종목" })).toHaveTextContent("AAPL");
  });

  it("ignores a slow account answer that a newer one has replaced", async () => {
    const user = userEvent.setup();
    let calls = 0;
    let slow!: (response: Response) => void;
    const withQuantity = (quantity: string) => json({ balances: {}, positions: [{ symbol: { exchange: "NASDAQ", ticker: "AAPL" }, quantity, avg_cost: "1", last_price: "1", currency: "USD" }] });
    const { client } = fakeClient((path) => {
      if (path !== "/account/summary") return undefined;
      return ++calls === 1 ? new Promise<Response>((resolve) => { slow = resolve; }) : withQuantity("99");
    });
    renderApp(<RefreshStatus />, { client });
    await user.click(screen.getByText("read book"));
    expect(await screen.findByRole("cell", { name: "99" })).toBeVisible();
    await act(async () => slow(withQuantity("11")));
    expect(screen.queryByRole("cell", { name: "11" })).toBeNull();
  });

  it("does not report night guard or risk as fine when they cannot be read (Y6)", async () => {
    vi.stubGlobal("fetch", async () => json({ code: "down", message: "down" }, 503));
    renderApp(<p>screen</p>, { client: fakeClient().client });
    await waitFor(() => expect(screen.getByTestId("sleep-mode-pill")).toHaveTextContent("확인 안 됨"));
    await waitFor(() => expect(screen.getByTestId("risk-shield-status")).toHaveTextContent("확인 안 됨"));
    vi.unstubAllGlobals();
  });
});

describe("panels, shortcuts and memory", () => {
  it("toggles the pane, the dock and the assistant from the keyboard", async () => {
    renderApp(<p>screen</p>, { client: fakeClient().client });
    const pane = screen.getByTestId("right-pane");
    expect(pane).toBeVisible();
    fireEvent.keyDown(window, { key: ".", metaKey: true });
    expect(pane).not.toBeVisible();
    fireEvent.keyDown(window, { key: "k", ctrlKey: true });
    expect(await screen.findByText("무엇을 맡길까요?")).toBeVisible();
    fireEvent.keyDown(window, { key: "k", ctrlKey: true });
    expect(pane).not.toBeVisible();
    expect(screen.getByRole("tabpanel", { name: /보유/ })).toBeVisible();
    fireEvent.keyDown(window, { key: "j", metaKey: true });
    expect(screen.queryByRole("tabpanel", { name: /보유/ })).toBeNull();
  });

  it("focuses the symbol search with / but not while typing", async () => {
    const user = userEvent.setup();
    renderApp(<input aria-label="elsewhere" />, { client: fakeClient().client });
    await user.keyboard("/");
    expect(screen.getByTestId("global-symbol-search")).toHaveFocus();
    await user.click(screen.getByLabelText("elsewhere"));
    await user.keyboard("/");
    expect(screen.getByLabelText("elsewhere")).toHaveValue("/");
  });

  it("remembers panel choices for the next visit", async () => {
    const user = userEvent.setup();
    const { client } = fakeClient();
    const first = renderApp(<p>screen</p>, { client });
    await user.click(screen.getByRole("tab", { name: "관심" }));
    fireEvent.keyDown(screen.getByRole("separator", { name: "오른쪽 패널 너비" }), { key: "ArrowLeft" });
    fireEvent.keyDown(window, { key: "j", metaKey: true });
    first.unmount();
    renderApp(<p>screen</p>, { client });
    expect(screen.getByRole("tab", { name: "관심" })).toHaveAttribute("aria-selected", "true");
    expect(screen.getByRole("separator", { name: "오른쪽 패널 너비" })).toHaveAttribute("aria-valuenow", "356");
    expect(screen.queryByRole("separator", { name: "아래 패널 높이" })).toBeNull();
  });

  it("opens the agent on the object a screen asks about, and leaves the question for the user to send", async () => {
    const server = fakeClient();
    renderApp(<Ask />, { client: server.client });
    await userEvent.click(screen.getByRole("button", { name: "ask" }));
    expect(await screen.findByLabelText("AI에게 보낼 말")).toHaveValue("왜 거절됐어?");
    expect(screen.getByLabelText("AI에게 보낼 말")).toHaveFocus();
    expect(screen.getByTestId("agent-selection")).toHaveTextContent("005930 매수 3");
    expect(server.sent("/copilot/stream")).toHaveLength(0);
  });
});

describe("mode and waiting work", () => {
  it.each([["paper", "모의투자"], ["live", "실전매매"], ["backtest", "백테스트"]])("names %s from the server", async (mode, label) => {
    const { client } = fakeClient((path) => path === "/system/status" ? status({ mode }) : undefined);
    renderApp(<p>screen</p>, { client });
    await waitFor(() => expect(screen.getByTestId("trading-mode-badge")).toHaveTextContent(label));
    expect(document.querySelector(".sl-frame")).toHaveAttribute("data-mode", mode);
  });
});
