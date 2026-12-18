import { describe, expect, it } from "vitest";
import { nearestIndex, paddedExtent, runs } from "./chart";
import { int, micros, millis, num, pct, signed } from "./format";

describe("chart helpers", () => {
  it("finds the nearest point", () => {
    expect(nearestIndex([0, 10, 20], 4)).toBe(0);
    expect(nearestIndex([0, 10, 20], 16)).toBe(2);
    expect(nearestIndex([], 1)).toBe(-1);
  });
  it("pads extents and handles flat series", () => {
    const [lo, hi] = paddedExtent([10, 20]);
    expect(lo).toBeLessThan(10); expect(hi).toBeGreaterThan(20);
    const [a, b] = paddedExtent([5, 5]);
    expect(b).toBeGreaterThan(a);
    expect(paddedExtent([])).toEqual([0, 1]);
    expect(paddedExtent([0.1, 1], 0.5, 0)[0]).toBe(0);
  });
  it("splits runs at gaps", () => {
    expect(runs([1, 2, null, 3, null, null, 4, 5])).toEqual([[1, 2], [3], [4, 5]]);
  });
});

describe("number formatting", () => {
  it("never prints NaN or null as a number", () => {
    expect(num(null)).toBe("–"); expect(num(NaN)).toBe("–"); expect(micros(undefined)).toBe("–");
  });
  it("uses real minus signs and explicit plus", () => {
    expect(num(-1.5)).toBe("−1.50"); expect(signed(2)).toBe("+2.00"); expect(signed(0)).toBe("0.00"); expect(pct(-0.25)).toBe("−0.25%");
  });
  it("picks sensible latency units", () => {
    expect(micros(12.34)).toBe("12.3 µs"); expect(micros(250)).toBe("250 µs"); expect(micros(2500)).toBe("2.50 ms");
    expect(micros(25000)).toBe("25.0 ms"); expect(millis(0.5)).toBe("0.5 ms"); expect(int(1234567)).toBe("1,234,567");
  });
});
