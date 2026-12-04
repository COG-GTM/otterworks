import { describe, it, expect } from "vitest";
import { formatTextStats, getTextStats } from "./text-stats";

describe("getTextStats", () => {
  it("returns zero counts for an empty document", () => {
    expect(getTextStats("")).toEqual({ words: 0, characters: 0 });
  });

  it("does not count whitespace-only text as words", () => {
    expect(getTextStats("   \n\n  ").words).toBe(0);
  });

  it("counts a single word", () => {
    expect(getTextStats("Otter")).toEqual({ words: 1, characters: 5 });
  });

  it("ignores extra spaces between, before and after words", () => {
    expect(getTextStats("  hello    otter   world ").words).toBe(3);
  });

  it("treats line breaks and tabs as word separators, not words", () => {
    expect(getTextStats("first paragraph\n\nsecond\tline\r\nthird").words).toBe(5);
  });

  it("counts spaces as characters but not line breaks", () => {
    expect(getTextStats("a b\n\nc").characters).toBe(4);
    expect(getTextStats("line one\r\nline two").characters).toBe(16);
  });

  it("counts an emoji or an accented letter as one character", () => {
    expect(getTextStats("\u{1F642}").characters).toBe(1);
    expect(getTextStats("cafe\u0301").characters).toBe(4);
  });
});

describe("formatTextStats", () => {
  it("formats an empty document", () => {
    expect(formatTextStats(getTextStats(""))).toBe("0 words \u00B7 0 characters");
  });

  it("uses the singular for a single word and character", () => {
    expect(formatTextStats({ words: 1, characters: 1 })).toBe("1 word \u00B7 1 character");
  });

  it("uses the plural for multiple words and characters", () => {
    expect(formatTextStats(getTextStats("Hello otters"))).toBe("2 words \u00B7 12 characters");
  });
});
