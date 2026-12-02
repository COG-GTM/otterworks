export interface TextStats {
  words: number;
  characters: number;
}

export function getTextStats(text: string): TextStats {
  const trimmed = text.trim();
  return {
    words: trimmed ? trimmed.split(/\s+/).length : 0,
    characters: Array.from(text.replace(/[\r\n]/g, "")).length,
  };
}

function pluralize(count: number, singular: string): string {
  return `${count.toLocaleString()} ${count === 1 ? singular : `${singular}s`}`;
}

export function formatTextStats({ words, characters }: TextStats): string {
  return `${pluralize(words, "word")} · ${pluralize(characters, "character")}`;
}
