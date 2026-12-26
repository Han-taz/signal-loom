import { cleanup, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ReactElement } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { ConfirmDialog, DataTable, ResourceView, Sparkline, Stat, type DataColumn } from "@/components/ui";
import { I18nProvider } from "@/design-system/i18n";
import { changeFraction, compareDecimal, formatAmount, multiplyDecimal, signedPercent, subtractDecimal } from "@/lib/format";
import type { Resource } from "@/lib/trading/resource";

afterEach(cleanup);
const show = (ui: ReactElement) => render(<I18nProvider>{ui}</I18nProvider>);

describe("ResourceView", () => {
  const view = (resource: Resource<string[]>, onRetry?: () => void) =>
    show(<ResourceView resource={resource} label="주문" onRetry={onRetry}>{(rows) => <p>rows: {rows.length}</p>}</ResourceView>);

  it("keeps loading, failure, old data and good data apart", async () => {
    const retry = vi.fn();
    view({ kind: "loading" });
    expect(screen.getByRole("status")).toHaveTextContent("주문 불러오는 중");
    cleanup();
    view({ kind: "error", error: "timeout" }, retry);
    expect(screen.getByRole("alert")).toHaveTextContent("timeout");
    expect(screen.queryByText(/rows/)).toBeNull();
    await userEvent.click(screen.getByRole("button", { name: "다시 시도" }));
    expect(retry).toHaveBeenCalledOnce();
    cleanup();
    view({ kind: "stale", data: ["a"], loadedAt: 0, error: "timeout" });
    expect(screen.getByRole("status")).toHaveTextContent("새로 읽지 못했습니다");
    expect(screen.getByText("rows: 1")).toBeInTheDocument();
    cleanup();
    view({ kind: "ready", data: [], loadedAt: 0 });
    expect(screen.queryByRole("status")).toBeNull();
    expect(screen.getByText("rows: 0")).toBeInTheDocument();
  });
});

describe("DataTable", () => {
  interface Row { id: string; amount: string }
  const columns: DataColumn<Row>[] = [
    { id: "id", header: "이름", cell: ({ id }) => id },
    { id: "amount", header: "금액", align: "end", cell: ({ amount }) => amount, compare: (a, b) => compareDecimal(a.amount, b.amount) },
    { id: "go", header: "동작", actions: true, cell: () => <button>실행</button> },
  ];
  const rows = [{ id: "a", amount: "9.5" }, { id: "b", amount: "-100" }, { id: "c", amount: "20.05" }];
  const order = () => screen.getAllByRole("row").slice(1).map((row) => within(row).getAllByRole("cell")[0]?.textContent);

  it("sorts by value, says which way, and leaves other columns alone", async () => {
    show(<DataTable label="표" rows={rows} columns={columns} rowKey={({ id }) => id} defaultSort={{ id: "amount", direction: "asc" }} />);
    expect(order()).toEqual(["b", "a", "c"]);
    expect(screen.getByRole("columnheader", { name: "금액" })).toHaveAttribute("aria-sort", "ascending");
    await userEvent.click(screen.getByRole("button", { name: "금액" }));
    expect(order()).toEqual(["c", "a", "b"]);
    expect(screen.queryByRole("button", { name: "이름" })).toBeNull();
  });

  it("opens a row by mouse or Enter, but not from its action button", async () => {
    const open = vi.fn();
    show(<DataTable label="표" rows={rows} columns={columns} rowKey={({ id }) => id} onRowOpen={open} />);
    await userEvent.click(screen.getAllByRole("button", { name: "실행" })[0]!);
    expect(open).not.toHaveBeenCalled();
    await userEvent.click(screen.getByText("a"));
    screen.getAllByRole("row")[2]!.focus();
    await userEvent.keyboard("{Enter}");
    expect(open.mock.calls.map(([row]) => row.id)).toEqual(["a", "b"]);
  });
});

describe("ConfirmDialog", () => {
  it("stays open with the reason when the action fails", async () => {
    const change = vi.fn();
    show(<ConfirmDialog open onOpenChange={change} title="지울까요?" description="되돌릴 수 없습니다" confirmLabel="지우기" onConfirm={async () => { throw new Error("서버 오류"); }} />);
    await userEvent.click(screen.getByRole("button", { name: "지우기" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("서버 오류");
    expect(change).not.toHaveBeenCalled();
  });
});

describe("small pieces", () => {
  it("shows why a number is missing", () => {
    show(<Stat label="샤프" value={{ kind: "missing", reason: "거래 12회로 부족" }} sample="거래 12회" />);
    expect(screen.getByText(/거래 12회로 부족/)).toBeInTheDocument();
  });

  it("draws a sparkline only from two or more real values", () => {
    show(<Sparkline values={["1"]} label="하루" />);
    expect(screen.queryByRole("img")).toBeNull();
    cleanup();
    show(<Sparkline values={["100", "90", "110"]} label="3일" />);
    expect(screen.getByRole("img", { name: "3일" }).querySelector("polyline")).toHaveAttribute("stroke", "var(--sl-profit)");
  });
});

describe("exact decimals", () => {
  it("compares, multiplies and subtracts without floats", () => {
    expect(compareDecimal("0.3", "0.30")).toBe(0);
    expect(compareDecimal("-2", "-10")).toBe(1);
    expect(multiplyDecimal("0.1", "0.2")).toBe("0.02");
    expect(subtractDecimal("0.3", "0.1")).toBe("0.2");
    expect(multiplyDecimal("90071992547409931", "3")).toBe("270215977642229793");
  });
  it("gives no percentage for a base that cannot divide", () => {
    expect(changeFraction("1", "0")).toBeNull();
    expect(signedPercent(changeFraction("212.1", "210")!)).toBe("+1.00%");
    expect(signedPercent("-0.00001")).toBe("0.00%");
  });
  it("writes money the way each currency is read", () => {
    expect(formatAmount("1234567.5", "KRW")).toBe("1,234,568원");
    expect(formatAmount("-12.3", "USD")).toBe("-$12.30");
    expect(formatAmount("1000", "KRW", "en")).toBe("₩1,000");
  });
});
