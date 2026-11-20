"""Checks for text drawn on the closing card (D-083, D-085).

The card's font (Noto Sans, bundled) covers Latin letters only, and Pillow here has no
complex-script shaping, so a name in Gurmukhi or Devanagari would be drawn as boxes. Until that
is added (R-101), card text is limited to Latin letters, digits, spaces and common punctuation."""

import unicodedata

_PUNCTUATION = set(" .,'’-&()/+·:!?\"")
_PHONE = set("0123456789 +-()")


def clean_card_text(
    value: str | None, field: str, label: str, max_len: int
) -> tuple[str | None, str | None]:
    """(cleaned value or None if empty, error message or None)."""
    text = " ".join((value or "").split())
    if not text:
        return None, None
    if len(text) > max_len:
        return None, f"{label} can be at most {max_len} characters."
    for ch in text:
        if ch.isdigit() or ch in _PUNCTUATION:
            continue
        if ch.isalpha() and unicodedata.name(ch, "").startswith("LATIN"):
            continue
        return None, f"{label} can use English letters, numbers and simple punctuation only."
    return text, None


def clean_phone(value: str | None, max_len: int = 20) -> tuple[str | None, str | None]:
    text = " ".join((value or "").split())
    if not text:
        return None, None
    if len(text) > max_len or not set(text) <= _PHONE or sum(c.isdigit() for c in text) < 6:
        return None, "Enter a phone number using digits, spaces, + - ( ) only."
    return text, None
