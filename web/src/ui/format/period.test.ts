import { describe, expect, it } from "vitest";
import { periodLabel } from "./period";

describe("periodLabel", () => {
  it("labels a calendar month", () => {
    expect(periodLabel("2026-06-01", "2026-07-01")).toBe("June 2026");
  });

  it("rolls the year over for a December month", () => {
    expect(periodLabel("2025-12-01", "2026-01-01")).toBe("December 2025");
  });

  it("labels a calendar quarter", () => {
    expect(periodLabel("2026-04-01", "2026-07-01")).toBe("Q2 2026");
    expect(periodLabel("2026-10-01", "2027-01-01")).toBe("Q4 2026");
  });

  it("labels a calendar year", () => {
    expect(periodLabel("2026-01-01", "2027-01-01")).toBe("2026");
  });

  it("labels a custom range inside one year with the year once", () => {
    expect(periodLabel("2026-04-01", "2026-06-30")).toBe("Apr 1 - Jun 29, 2026");
    expect(periodLabel("2026-04-01", "2026-07-02")).toBe("Apr 1 - Jul 1, 2026");
  });

  it("labels a custom range across a year boundary with both years", () => {
    expect(periodLabel("2025-12-15", "2026-01-15")).toBe("Dec 15, 2025 - Jan 14, 2026");
  });

  it("labels a single day", () => {
    expect(periodLabel("2026-06-05", "2026-06-06")).toBe("Jun 5, 2026");
  });

  it("falls back unchanged on malformed input", () => {
    expect(periodLabel("June", "2026-07-01")).toBe("June - 2026-07-01");
    expect(periodLabel("2026-06-01", "")).toBe("2026-06-01 - ");
  });

  it("falls back unchanged when end is not after start", () => {
    expect(periodLabel("2026-07-01", "2026-06-01")).toBe("2026-07-01 - 2026-06-01");
    expect(periodLabel("2026-06-01", "2026-06-01")).toBe("2026-06-01 - 2026-06-01");
  });
});
