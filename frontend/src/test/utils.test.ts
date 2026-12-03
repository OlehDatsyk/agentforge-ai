import { describe, expect, it } from "vitest";
import { formatCost, formatDuration, humanize, parseJson, toDisplay } from "@/lib/utils";

describe("utils", () => {
  it("marks costs as estimates", () => {
    expect(formatCost(0)).toBe("$0");
    expect(formatCost(0.004)).toBe("~$0.0040");
    expect(formatCost(1.234)).toBe("~$1.23");
  });

  it("formats durations", () => {
    expect(formatDuration(null)).toBe("—");
    expect(formatDuration(0.25)).toBe("250 ms");
    expect(formatDuration(12.34)).toBe("12.3 s");
    expect(formatDuration(125)).toBe("2m 5s");
    expect(formatDuration(7260)).toBe("2h 1m");
  });

  it("parses JSON safely", () => {
    expect(parseJson("")).toEqual([{}, null]);
    expect(parseJson('{"a":1}')).toEqual([{ a: 1 }, null]);
    expect(parseJson("{nope")[1]).toBeTruthy();
  });

  it("displays values", () => {
    expect(toDisplay(undefined)).toBe("");
    expect(toDisplay("x")).toBe("x");
    expect(toDisplay({ a: 1 })).toContain('"a": 1');
    expect(humanize("external_api_change")).toBe("External api change");
  });
});
