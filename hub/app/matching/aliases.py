"""Explicit title/artist alias groups for cross-language catalog metadata.

Catalog services (Deezer, MusicBrainz...) often use a romanized or official title/artist, while re-upload
platforms (Bilibili) title the same track with its Japanese/Chinese name. The groups below are a small,
hand-curated dictionary: no network requests, deterministic matching. Group order is also the priority order
used by search query builders (short/localized forms first).
"""

from __future__ import annotations

import re
import unicodedata

# Canonical equivalence groups. Keep entries here small and explicit; each group is symmetric.
TITLE_ALIAS_GROUPS: tuple[tuple[str, ...], ...] = (
    (
        "原子崩し",
        "Melt Downer",
        "メルトダウナー",
        "原子崩坏",
        "熔毁者",
    ),
)

ARTIST_ALIAS_GROUPS: tuple[tuple[str, ...], ...] = (
    (
        "岸田教団",
        "KISIDA KYODAN & THE AKEBOSI ROCKETS",
        "KISIDA KYODAN & THE AKEBOSHI ROCKETS",
        "岸田教団&THE明星ロケッツ",
        "岸田教団 & THE 明星ロケッツ",
    ),
)


def alias_key(text: str | None) -> str:
    """Lookup key: NFKC, casefold, `&` -> `and`, then drop whitespace/punctuation.

    This makes "Melt Downer" == "meltdowner" and "岸田教団&THE明星ロケッツ" == "岸田教団 and the 明星ロケッツ"
    without altering the normalized forms returned by `normalize_title` / `normalize_artist`.
    """
    s = unicodedata.normalize("NFKC", text or "").casefold()
    s = s.replace("&", " and ")
    return re.sub(r"[\W_]+", "", s)


def _build_index(groups: tuple[tuple[str, ...], ...]) -> dict[str, tuple[str, ...]]:
    index: dict[str, tuple[str, ...]] = {}
    for group in groups:
        for entry in group:
            if key := alias_key(entry):
                index[key] = group
    return index


_TITLE_INDEX = _build_index(TITLE_ALIAS_GROUPS)
_ARTIST_INDEX = _build_index(ARTIST_ALIAS_GROUPS)


def _aliases(
    text: str | None,
    groups: tuple[tuple[str, ...], ...],
    index: dict[str, tuple[str, ...]],
) -> tuple[str, ...]:
    if not text or not text.strip():
        return ()
    key = alias_key(text)
    if not key:
        return ()
    if (group := index.get(key)) is not None:
        return group
    # A decomposed upload title still names an alias somewhere inside ("【字幕】...「原子崩し」...").
    matched: list[str] = []
    seen: set[str] = set()
    for group in groups:
        if any((entry_key := alias_key(entry)) and entry_key in key for entry in group):
            for entry in group:
                entry_key = alias_key(entry)
                if entry_key and entry_key not in seen:
                    seen.add(entry_key)
                    matched.append(entry)
    if matched:
        return tuple(matched)
    stripped = text.strip()
    return (stripped,) if stripped else ()


def title_aliases(text: str | None) -> tuple[str, ...]:
    """Known title variants for `text` (or `(text,)` when the title has no alias group)."""
    return _aliases(text, TITLE_ALIAS_GROUPS, _TITLE_INDEX)


def artist_aliases(text: str | None) -> tuple[str, ...]:
    """Known artist variants for `text` (or `(text,)` when the artist has no alias group)."""
    return _aliases(text, ARTIST_ALIAS_GROUPS, _ARTIST_INDEX)
