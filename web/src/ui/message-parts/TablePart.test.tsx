// @vitest-environment jsdom
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import { PartRenderer } from "./registry";

afterEach(cleanup);

function table(...cells: (string | number)[]) {
  return render(
    <PartRenderer part={{ kind: "table", payload: { columns: cells.map((_, i) => `C${i}`), rows: [cells] } }} />,
  );
}

describe("TablePart number formatting", () => {
  it("adds thousands separators to integers", () => {
    table(1234567);
    expect(screen.getByText("1,234,567")).toBeTruthy();
  });

  it("handles negative integers and zero", () => {
    table(-1234, 0);
    expect(screen.getByText("-1,234")).toBeTruthy();
    expect(screen.getByText("0")).toBeTruthy();
  });

  it("leaves decimals exactly as they arrive", () => {
    table(12.5);
    expect(screen.getByText("12.5")).toBeTruthy();
  });

  it("leaves strings untouched", () => {
    table("Singapore", "1234567");
    expect(screen.getByText("Singapore")).toBeTruthy();
    expect(screen.getByText("1234567")).toBeTruthy();
  });

  it("keeps numeric alignment on formatted integers", () => {
    table(1234567);
    expect(screen.getByText("1,234,567").className).toContain("text-right");
  });
});
