import { expect, it } from "vitest";
import { practiceDelay } from "./practiceTiming";

it("uses practice tempo for count-in and real seconds for rest", () => {
  const settings = { count_in: 4, bpm: 120, rate: .5, rest: 3 };
  expect(practiceDelay(settings, true)).toBe(4);
  expect(practiceDelay(settings, false)).toBe(7);
  expect(() => practiceDelay({ ...settings, rate: NaN }, true)).toThrow();
});
