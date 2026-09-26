"""Fold names, set codes and collector numbers into forms that compare the way people mean them."""

from __future__ import annotations

import re
import string
import unicodedata


def _strip_accents(text: str) -> str:
    text = unicodedata.normalize("NFKD", text)
    return "".join(c for c in text if not unicodedata.combining(c))


def fold(text: str) -> str:
    """Lowercase with accents and punctuation gone.

    'Pokémon' -> 'pokemon', 'Yu-Gi-Oh!' -> 'yugioh',
    'SV03: Obsidian Flames' -> 'sv03obsidianflames'.
    """
    return re.sub(r"[^a-z0-9]+", "", _strip_accents(text).lower())


def words(text: str) -> list[str]:
    """Folded words: 'Snake-Eyes Poplar' -> ['snake', 'eyes', 'poplar']."""
    return re.findall(r"[a-z0-9]+", _strip_accents(text).lower())


def base_name(name: str) -> str:
    """A product name without TCGplayer's disambiguation suffixes.

    'Goblin Biker Dugg Charger (Quarter Century Secret Rare)' -> 'Goblin Biker Dugg Charger'
    'Charizard ex - 125/197' -> 'Charizard ex'
    """
    name = re.sub(r"\s*\([^()]*\)\s*$", "", name)
    return re.sub(r"\s+-\s+[A-Za-z]*\d+[A-Za-z]*/[A-Za-z]*\d+\s*$", "", name).strip()


_YGO_NUMBER = re.compile(r"([A-Za-z0-9]{2,5})-([A-Za-z]{0,2})(\d{2,4})")


def ygo_set_code(text: str) -> str | None:
    """The set code inside a Yu-Gi-Oh! card number: 'PHNI-EN008' -> 'PHNI'."""
    m = _YGO_NUMBER.fullmatch(text.strip())
    return m.group(1).upper() if m else None


def looks_like_number(text: str) -> bool:
    """True for collector numbers ('PHNI-EN008', 'EN008', '125/197', '84'), not card names."""
    t = text.strip()
    if not any(c.isdigit() for c in t) or " " in t:
        return False
    return bool(
        _YGO_NUMBER.fullmatch(t)
        or re.fullmatch(r"[A-Za-z]{0,4}\d{1,4}[A-Za-z]?(/[A-Za-z]{0,4}\d{1,4})?", t)
    )


def number_matches(query: str, number: str | None) -> bool:
    """Does what someone typed identify this collector number?

    Exact matches always count, and so do the short forms people say out loud:
    'EN008' or '8' for 'PHNI-EN008', '125' for '125/197', '84' for '084'.
    A bare '5' does not match 'TG05/TG30': letters before a Pokémon number are
    part of it, unlike the language code in a Yu-Gi-Oh! one.
    """
    if not number:
        return False
    q = query.strip()
    if fold(q) == fold(number):
        return True
    local = number.split("/")[0]  # '125/197' -> '125', 'TG05/TG30' -> 'TG05'
    short = local.rsplit("-", 1)[-1]  # 'PHNI-EN008' -> 'EN008'
    wanted = q.split("/")[0]
    if fold(wanted) in (fold(local), fold(short)):
        return True
    if not wanted.isdigit():
        return False
    digits = short.lstrip(string.ascii_letters) if "-" in local else short
    return digits.isdigit() and int(digits) == int(wanted)


def number_sort_key(number: str | None) -> tuple:
    """Natural order, so 'PHNI-EN010' follows 'PHNI-EN009' and '99/197' precedes '100/197'."""
    if not number:
        return ((2, ""),)
    parts = re.split(r"(\d+)", number.split("/")[0])
    return tuple((0, int(p)) if p.isdigit() else (1, p.lower()) for p in parts if p)
