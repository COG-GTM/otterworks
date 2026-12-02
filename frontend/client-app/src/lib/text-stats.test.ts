import { describe, it, expect } from "vitest";
import { formatTextStats, getTextStats } from "./text-stats";

describe("getTextStats", () => {
  it("counts nothing in an empty document", () => {
    expect(getTextStats("")).toEqual({ words: 0, characters: 0 });
  });

  it("counts no words in whitespace-only text", () => {
    expect(getTextStats("   \n\n  ").words).toBe(0);
  });

  it("counts words and characters, including spaces", () => {
    expect(getTextStats("Otters hold hands")).toEqual({ words: 3, characters: 17 });
  });

  it("ignores extra spaces, tabs and line breaks between words", () => {
    expect(getTextStats("  Otters   hold\thands\n\nwhile\r\nsleeping  ").words).toBe(5);
  });

  it("does not count line breaks as characters", () => {
    expect(getTextStats("Hi\nthere\r\n").characters).toBe(7);
  });

  it("counts an emoji as one character", () => {
    expect(getTextStats("Hi 🦦")).toEqual({ words: 2, characters: 4 });
  });

  it("counts a multi-code-point emoji as one character", () => {
    expect(getTextStats("👩‍💻 🇮🇪").characters).toBe(3);
  });
});

describe("formatTextStats", () => {
  it("shows zero counts for an empty document", () => {
    expect(formatTextStats({ words: 0, characters: 0 })).toBe("0 words · 0 characters");
  });

  it("uses the singular for one word and one character", () => {
    expect(formatTextStats({ words: 1, characters: 1 })).toBe("1 word · 1 character");
  });

  it("uses the plural for more than one", () => {
    expect(formatTextStats({ words: 2, characters: 11 })).toBe("2 words · 11 characters");
  });
});
