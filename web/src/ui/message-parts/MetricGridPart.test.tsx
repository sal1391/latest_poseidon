// @vitest-environment jsdom
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import { PartRenderer } from "./registry";

afterEach(cleanup);

const periods = {
  a: { start: "2026-05-01", end: "2026-06-01" },
  b: { start: "2026-06-01", end: "2026-07-01" },
};

function grid(name: string, a: number | null, b: number | null, unit: string | null = null) {
  return render(
    <PartRenderer
      part={{ kind: "metric_grid", payload: { periods, metrics: [{ name, friendly: name, a, b, unit }] } }}
    />,
  );
}

describe("MetricGridPart value formatting", () => {
  it("shows WIN_RATE as a percent with one decimal", () => {
    grid("WIN_RATE", 0.56, 0.47);
    expect(screen.getByText("56.0%")).toBeTruthy();
    expect(screen.getByText("47.0%")).toBeTruthy();
  });

  it("shows a dash for a null WIN_RATE", () => {
    grid("WIN_RATE", null, 0.5);
    expect(screen.getByText("—")).toBeTruthy();
    expect(screen.getByText("50.0%")).toBeTruthy();
  });

  it("leaves other metrics as thousands-separated numbers", () => {
    grid("VOLUME", 1234567, 0, "MT");
    expect(screen.getByText("1,234,567")).toBeTruthy();
    expect(screen.getByText("0")).toBeTruthy();
  });

  it("keeps MARGIN a plain number, not a percent", () => {
    grid("MARGIN", 0.42, 0.5);
    expect(screen.getByText("0.42")).toBeTruthy();
    expect(screen.queryByText("42.0%")).toBeNull();
  });
});
