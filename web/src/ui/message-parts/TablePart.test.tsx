// @vitest-environment jsdom
import { cleanup, render, screen } from "@testing-library/react";
import { readFileSync } from "node:fs";
import { join } from "node:path";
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

type Fmt = "percent" | "integer" | "points" | null;

function formatted(formats: unknown, cells: (string | number)[], title?: string) {
  return render(
    <PartRenderer
      part={{
        kind: "table",
        payload: { columns: cells.map((_, i) => `C${i}`), rows: [cells], formats, title } as never,
      }}
    />,
  );
}

describe("TablePart formats", () => {
  it("renders a percent column as one-decimal percentages", () => {
    formatted(["percent", "percent", "percent"] as Fmt[], [0.56, 0.047, -0.044]);
    expect(screen.getByText("56.0%")).toBeTruthy();
    expect(screen.getByText("4.7%")).toBeTruthy();
    expect(screen.getByText("-4.4%")).toBeTruthy();
    expect(screen.getByText("56.0%").className).toContain("text-right");
  });

  it("leaves a string cell in a percent column unchanged", () => {
    formatted(["percent", "percent"] as Fmt[], ["new", 0.5]);
    const cell = screen.getByText("new");
    expect(cell.className).not.toContain("text-right");
    expect(screen.getByText("50.0%")).toBeTruthy();
  });

  it("keeps separators on an integer column", () => {
    formatted(["integer"] as Fmt[], [1234567]);
    expect(screen.getByText("1,234,567")).toBeTruthy();
  });

  it("treats a null entry like no format", () => {
    formatted([null, null] as Fmt[], [1234567, 12.5]);
    expect(screen.getByText("1,234,567")).toBeTruthy();
    expect(screen.getByText("12.5")).toBeTruthy();
  });

  it("behaves as before when formats is absent or short", () => {
    formatted(undefined, [1234567, 0.5]);
    expect(screen.getByText("1,234,567")).toBeTruthy();
    expect(screen.getByText("0.5")).toBeTruthy();
    cleanup();
    formatted(["percent"] as Fmt[], [0.25, 1234567]);
    expect(screen.getByText("25.0%")).toBeTruthy();
    expect(screen.getByText("1,234,567")).toBeTruthy();
  });

  it("falls back to default rendering for an unknown format", () => {
    formatted(["currency"], [1234567, 0.5]);
    expect(screen.getByText("1,234,567")).toBeTruthy();
    expect(screen.getByText("0.5")).toBeTruthy();
  });
});

function multi(payload: Record<string, unknown>) {
  return render(<PartRenderer part={{ kind: "table", payload } as never} />);
}

describe("TablePart points and row formats", () => {
  it("renders a points column signed, with flat for zero", () => {
    formatted(["points", "points", "points", "points", "points"], [0.04, -0.02, 0, 0.0004, -0.0004]);
    expect(screen.getByText("+4.0 pts").className).toContain("text-right");
    expect(screen.getByText("-2.0 pts")).toBeTruthy();
    expect(screen.getAllByText("flat")).toHaveLength(3);
  });

  it("applies a row hint when the column has none", () => {
    multi({
      columns: ["Metric", "Value"],
      rows: [
        ["Gross Profit", 204000],
        ["Win Rate", 0.46],
        ["Margin", 98.77],
      ],
      row_formats: [null, "percent", null],
    });
    expect(screen.getByText("204,000")).toBeTruthy();
    expect(screen.getByText("46.0%")).toBeTruthy();
    expect(screen.getByText("98.77")).toBeTruthy();
  });

  it("a non-null column hint beats the row hint; a null one falls through", () => {
    multi({
      columns: ["A", "B"],
      rows: [[0.5, 0.25]],
      formats: ["integer", null],
      row_formats: ["percent"],
    });
    expect(screen.getByText("0.5")).toBeTruthy();
    expect(screen.getByText("25.0%")).toBeTruthy();
  });

  it("share-of-total Win Rate row keeps n/a as text", () => {
    multi({
      columns: ["Metric", "A", "B", "C"],
      rows: [["Win Rate", 0.5, 0.4, "n/a"]],
      row_formats: ["percent"],
    });
    expect(screen.getByText("50.0%")).toBeTruthy();
    expect(screen.getByText("40.0%")).toBeTruthy();
    expect(screen.getByText("n/a").className).not.toContain("text-right");
  });

  it("ignores row_formats when absent or short", () => {
    multi({ columns: ["A"], rows: [[0.5], [0.25]], row_formats: ["percent"] });
    expect(screen.getByText("50.0%")).toBeTruthy();
    expect(screen.getByText("0.25")).toBeTruthy();
  });
});

describe("TablePart title", () => {
  it("renders the title as a muted caption", () => {
    const { container } = formatted(undefined, [1], "Top ports by gross profit");
    const caption = container.querySelector("table > caption");
    expect(caption?.textContent).toBe("Top ports by gross profit");
    expect(caption?.className).toContain("caption-top");
    expect(caption?.className).toContain("text-ink-muted");
  });

  it("renders no caption without a title", () => {
    const { container } = formatted(undefined, [1]);
    expect(container.querySelector("caption")).toBeNull();
  });
});

describe("TablePart golden payload", () => {
  it("renders the metric_query_flagship table with separators", () => {
    const corpus = join(__dirname, "..", "..", "..", "..", "contracts", "turns");
    const golden = JSON.parse(readFileSync(join(corpus, "metric_query_flagship.json"), "utf8")) as {
      parts: { kind: string; payload: unknown }[];
    };
    const part = golden.parts.find((p) => p.kind === "table");
    expect(part).toBeTruthy();
    render(<PartRenderer part={part as never} />);
    expect(screen.getByText("412,000")).toBeTruthy();
    expect(screen.getByText("268,500")).toBeTruthy();
  });
});
