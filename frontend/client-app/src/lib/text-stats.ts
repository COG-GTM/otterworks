export interface TextStats {
  words: number;
  characters: number;
}

const graphemes =
  typeof Intl.Segmenter === "function" ? new Intl.Segmenter(undefined, { granularity: "grapheme" }) : null;

function* characterSegments(text: string): Iterable<string> {
  if (!graphemes) {
    yield* text;
    return;
  }
  for (const { segment } of graphemes.segment(text)) yield segment;
}

export function getTextStats(text: string): TextStats {
  let words = 0;
  for (const _ of text.matchAll(/\S+/g)) words++;

  let characters = 0;
  for (const segment of characterSegments(text)) {
    if (segment !== "\n" && segment !== "\r" && segment !== "\r\n") characters++;
  }

  return { words, characters };
}

function pluralize(count: number, singular: string): string {
  return `${count.toLocaleString()} ${count === 1 ? singular : `${singular}s`}`;
}

export function formatTextStats({ words, characters }: TextStats): string {
  return `${pluralize(words, "word")} · ${pluralize(characters, "character")}`;
}
