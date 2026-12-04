export interface TextStats {
  words: number;
  characters: number;
}

// Words are runs of non-whitespace. Characters are Unicode code points after NFC
// normalization (so an emoji or accented letter counts once); line breaks don't count.
export function getTextStats(text: string): TextStats {
  const trimmed = text.trim();
  return {
    words: trimmed ? trimmed.split(/\s+/).length : 0,
    characters: Array.from(text.normalize("NFC").replace(/[\r\n]/g, "")).length,
  };
}

export function formatTextStats({ words, characters }: TextStats): string {
  return `${words} ${words === 1 ? "word" : "words"} \u00B7 ${characters} ${
    characters === 1 ? "character" : "characters"
  }`;
}
