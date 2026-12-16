"""Query-side text helpers for the Pinecone backend: fusion, highlights, suggest."""

from __future__ import annotations

import html
import re
from collections.abc import Iterable, Sequence

RRF_K = 60
SNIPPET_CHARS = 200
EM_OPEN = "<em>"
EM_CLOSE = "</em>"

_WORD_RE = re.compile(r"\w+", re.UNICODE)
_SUFFIXES = ("ing", "ed", "es", "ly", "s")
_STOP_WORDS = frozenset({
    "a", "an", "and", "are", "as", "at", "be", "but", "by", "do", "for", "from", "how",
    "i", "in", "is", "it", "my", "of", "on", "or", "that", "the", "this", "to", "was",
    "what", "when", "where", "which", "who", "why", "with",
})
_REGEX_SPECIALS = re.compile(r"([.?+*|{}\[\]()\"\\#@&<>~/^$-])")


def tokens(text: str) -> list[str]:
    """Lowercased word tokens, in order."""
    return [match.group(0).lower() for match in _WORD_RE.finditer(text or "")]


def light_stem(word: str) -> str:
    """Strip one common English suffix, so ``reviewed`` highlights for ``review``."""
    word = word.lower()
    for suffix in _SUFFIXES:
        if word.endswith(suffix) and len(word) - len(suffix) >= 3:
            return word[: -len(suffix)]
    return word


def query_terms(query: str) -> set[str]:
    """Stems to highlight. Stop words are skipped unless the query is only stop words."""
    words = tokens(query)
    meaningful = [word for word in words if word not in _STOP_WORDS]
    return {light_stem(word) for word in (meaningful or words)}


def _match_spans(text: str, terms: set[str]) -> list[tuple[int, int]]:
    if not terms:
        return []
    return [
        match.span()
        for match in _WORD_RE.finditer(text)
        if light_stem(match.group(0)) in terms
    ]


def highlight(text: str, terms: set[str]) -> str | None:
    """Wrap every word matching ``terms`` in ``<em>``; None when nothing matches."""
    spans = _match_spans(text, terms)
    if not spans:
        return None
    parts: list[str] = []
    cursor = 0
    for start, end in spans:
        parts.extend((text[cursor:start], EM_OPEN, text[start:end], EM_CLOSE))
        cursor = end
    parts.append(text[cursor:])
    return "".join(parts)


def snippet(body: str, terms: set[str], length: int = SNIPPET_CHARS) -> tuple[str, bool]:
    """Crop ``body`` to ``length`` characters around its first match and highlight it.

    Returns ``(snippet, matched)``. Without a match the snippet is the plain
    start of the body.
    """
    body = " ".join((body or "").split())
    if not body:
        return "", False
    spans = _match_spans(body, terms)
    if not spans:
        return body[:length], False
    start = max(0, spans[0][0] - length // 4)
    if start:
        # Start on a word boundary.
        boundary = body.find(" ", start)
        if 0 <= boundary < spans[0][0]:
            start = boundary + 1
    window = body[start : start + length]
    return highlight(window, terms) or window, True


def term_coverage(text: str, terms: set[str]) -> float:
    """Share of ``terms`` (stems from ``query_terms``) that occur in ``text``."""
    if not terms:
        return 0.0
    present = {light_stem(word) for word in tokens(text)}
    present = {_fold(word) for word in present}
    return sum(_fold(term) in present for term in terms) / len(terms)


def _fold(stem: str) -> str:
    """Fold a light stem towards what Pinecone's stemmer matches.

    Pinecone stems ``text`` properly, so it matches ``policy`` to ``policies`` and
    ``run`` to ``running`` where ``light_stem`` leaves ``polici`` and ``runn``.
    Numbers are left alone, so ``2025`` never stands in for ``2026``.
    """
    if not stem.isalpha() or len(stem) < 4:
        return stem
    if stem[-1] == stem[-2] or stem[-1] == "e":  # runn -> run, save -> sav (saved)
        return stem[:-1]
    if stem[-1] == "i":
        return stem[:-1] + "y"
    return stem


def rrf_fuse(
    rankings: Iterable[Sequence[str]],
    k: int = RRF_K,
    weights: Sequence[float] | None = None,
) -> list[tuple[str, float]]:
    """Reciprocal rank fusion of ranked key lists, optionally weighted per list.

    Ties keep first-seen order.
    """
    scores: dict[str, float] = {}
    for position, ranking in enumerate(rankings):
        weight = weights[position] if weights else 1.0
        for rank, key in enumerate(ranking, start=1):
            scores[key] = scores.get(key, 0.0) + weight / (k + rank)
    return sorted(scores.items(), key=lambda item: -item[1])


def suggest_query(prefix: str, field: str = "title") -> str | None:
    """Lucene ``query_string`` matching titles that contain ``prefix``.

    The last word is a prefix, earlier words must precede it as a phrase.
    One word uses a token regex because single-term wildcards are unsupported.
    """
    words = tokens(html.unescape(prefix or ""))
    if not words:
        return None
    if len(words) == 1:
        escaped = _REGEX_SPECIALS.sub(r"\\\1", words[0])
        return f"{field}:/{escaped}.*/"
    return f'{field}:("{" ".join(words)}"*)'
