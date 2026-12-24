import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui";

function Holdings({ heads, rows }: { heads: string[]; rows: string[][] }) {
  return (
    <Table>
      <TableHeader>
        <TableRow>{heads.map((head) => <TableHead key={head}>{head}</TableHead>)}</TableRow>
      </TableHeader>
      <TableBody>
        {rows.map((row) => (
          <TableRow key={row[0]}>{row.map((value) => <TableCell key={value}>{value}</TableCell>)}</TableRow>
        ))}
      </TableBody>
    </Table>
  );
}

describe("Table column labels for phone cards", () => {
  it("keeps every cell labelled when rows arrive and the language changes", () => {
    const { rerender } = render(<Holdings heads={["종목", "수량"]} rows={[["AAPL", "12"]]} />);
    expect(screen.getByText("12")).toHaveAttribute("data-label", "수량");

    rerender(<Holdings heads={["Symbol", "Qty"]} rows={[["AAPL", "12"], ["NVDA", "25"]]} />);
    expect(screen.getByText("12")).toHaveAttribute("data-label", "Qty");
    expect(screen.getByText("NVDA")).toHaveAttribute("data-label", "Symbol");
    expect(screen.getByText("25")).toHaveAttribute("data-label", "Qty");
  });
});
