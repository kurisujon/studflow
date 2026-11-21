from __future__ import annotations

from dataclasses import dataclass
import unicodedata


@dataclass(frozen=True)
class MatchedQuote:
    quote: str
    quote_start: int
    quote_end: int


_PUNCT_TRANSLATION = {
    "\u2018": "'",
    "\u2019": "'",
    "\u201c": '"',
    "\u201d": '"',
    "\u2013": "-",
    "\u2014": "-",
    "\u00a0": " ",
}


def _normalize_with_index_map(text: str) -> tuple[str, list[int]]:
    """Normalize whitespace runs and case while mapping each char back to text."""
    normalized_chars: list[str] = []
    index_map: list[int] = []

    for orig_index, raw_ch in enumerate(text):
        ch = _PUNCT_TRANSLATION.get(raw_ch, raw_ch)
        if ch.isspace() or unicodedata.category(ch) == "Zs":
            if normalized_chars and normalized_chars[-1] != " ":
                normalized_chars.append(" ")
                index_map.append(orig_index)
            continue

        lowered = ch.lower()
        for lower_ch in lowered:
            normalized_chars.append(lower_ch)
            index_map.append(orig_index)

    if normalized_chars and normalized_chars[-1] == " ":
        normalized_chars.pop()
        index_map.pop()

    return "".join(normalized_chars), index_map


def match_quote_in_chunk(
    raw_quote: str | None,
    chunk_content: str | None,
) -> MatchedQuote | None:
    """Validate raw_quote against chunk_content and return exact character offsets.

    Tries an exact substring match first, then falls back to whitespace-,
    punctuation-, and case-tolerant matching. Returns None cleanly if the quote
    is empty, absent, or cannot be located.
    """
    if not raw_quote or not chunk_content:
        return None

    trimmed = raw_quote.strip()
    if not trimmed:
        return None

    exact_start = chunk_content.find(trimmed)
    if exact_start != -1:
        exact_end = exact_start + len(trimmed)
        return MatchedQuote(
            quote=chunk_content[exact_start:exact_end],
            quote_start=exact_start,
            quote_end=exact_end,
        )

    norm_chunk, chunk_index_map = _normalize_with_index_map(chunk_content)
    norm_quote, _ = _normalize_with_index_map(trimmed)
    if not norm_quote or not norm_chunk:
        return None

    norm_start = norm_chunk.find(norm_quote)
    if norm_start == -1:
        return None

    norm_end = norm_start + len(norm_quote)
    orig_start = chunk_index_map[norm_start]
    orig_end = chunk_index_map[norm_end - 1] + 1
    if orig_start < 0 or orig_end <= orig_start or orig_end > len(chunk_content):
        return None

    return MatchedQuote(
        quote=chunk_content[orig_start:orig_end],
        quote_start=orig_start,
        quote_end=orig_end,
    )
