"""Biomechanical coarticulation, ligature catalog, and contextual kerning.

Models how real human handwriting adjusts each character based on its preceding
and succeeding neighbors without requiring 26^3 = 17,576 raw trigram templates:

  1. Longest-match multi-letter ligatures (e.g. ``th``, ``ing``, ``oo``, ``ll``)
     when present in a captured HandPack — preserving real connected strokes.
  2. Factorized motor coarticulation over 6 preceding-exit classes and 6
     succeeding-entry classes: contextual pair kerning, vertical entry/exit
     pull, forward/upright slant shear, and word-boundary envelope dynamics.
  3. Deterministic context hashing so neighbor-conditioned variation remains
     reproducible even at ``jitter=0``.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, Sequence, Tuple

# Consolidates the 23 common English digraphs/trigraphs from the 2023
# Generate-Handwriting notes plus top structural bigrams, doubles, and words.
COMMON_LIGATURES: Tuple[str, ...] = (
    # Trigraphs / ultra-common short words
    "ing",
    "est",
    "the",
    "and",
    "tion",
    # 2023 digraph list
    "th",
    "ch",
    "sh",
    "wh",
    "ph",
    "gh",
    "ng",
    "ck",
    "ed",
    "er",
    "qu",
    "ou",
    "ea",
    "ai",
    "ay",
    "ee",
    "oo",
    "ow",
    "aw",
    "oi",
    "oy",
    # High-frequency English connectors & double letters
    "he",
    "in",
    "an",
    "nd",
    "to",
    "en",
    "ti",
    "es",
    "or",
    "te",
    "of",
    "ar",
    "it",
    "ha",
    "se",
    "et",
    "st",
    "on",
    "at",
    "re",
    "is",
    "as",
    "ll",
    "tt",
    "ss",
    "ff",
    "rr",
    "nn",
    "mm",
    "pp",
)

# --- Topological exit / entry motor classes ---------------------------------

_HIGH_EXIT = frozenset("ovwbrOVW")
_CROSS_EXIT = frozenset("txf")
_DESCENDER_EXIT = frozenset("gjpqy")
_OVERHANG_UPPER = frozenset("TVWYFP")
_TALL_STEM_EXIT = frozenset("bdhklmnuHIJKLMN")

_ROUND_LEFT_ENTRY = frozenset("acdegoq")
_ASCENDER_ENTRY = frozenset("bdfhklt")
_LOW_SMALL_ENTRY = frozenset("imnrsuvwxz")
_DESCENDER_ENTRY = frozenset("gjpqy")
_PUNCT_TUCK = frozenset(".,;:'")

# Explicit optical kerning overrides (in em = fraction of font size) for notorious pairs.
_PAIR_KERN_EM: Dict[str, float] = {
    "To": -0.085,
    "Ta": -0.085,
    "Te": -0.080,
    "Ti": -0.045,
    "Tr": -0.065,
    "Tu": -0.070,
    "Tw": -0.070,
    "Ty": -0.075,
    "Wa": -0.075,
    "We": -0.070,
    "Wi": -0.040,
    "Wo": -0.075,
    "Wr": -0.055,
    "Ya": -0.085,
    "Ye": -0.080,
    "Yo": -0.085,
    "Yu": -0.070,
    "Va": -0.080,
    "Ve": -0.075,
    "Vi": -0.045,
    "Vo": -0.080,
    "Av": -0.065,
    "Aw": -0.060,
    "Ay": -0.065,
    "Fa": -0.065,
    "Fe": -0.055,
    "Fo": -0.065,
    "Pa": -0.065,
    "Pe": -0.050,
    "Po": -0.060,
    "lt": -0.030,
    "rt": -0.030,
    "ry": -0.025,
    "fo": -0.035,
    "fa": -0.035,
    "fe": -0.030,
    "th": -0.030,
    "ti": -0.030,
    "te": -0.030,
    "to": -0.030,
    "ta": -0.030,
    "qu": -0.025,
}


def exit_class(ch: str) -> str:
    """Classify how the pen exits ``ch``."""
    if not ch or not ch.strip():
        return "START"
    last = ch[-1]
    if last in _OVERHANG_UPPER:
        return "OVERHANG"
    if last in _HIGH_EXIT:
        return "HIGH"
    if last in _CROSS_EXIT:
        return "CROSS"
    if last in _DESCENDER_EXIT:
        return "DESCENDER"
    if last in _TALL_STEM_EXIT:
        return "STEM"
    return "BASE"


def entry_class(ch: str) -> str:
    """Classify how the pen enters ``ch``."""
    if not ch or not ch.strip():
        return "END"
    first = ch[0]
    if first in _PUNCT_TUCK:
        return "PUNCT"
    if first in _ROUND_LEFT_ENTRY:
        return "ROUND"
    if first in _ASCENDER_ENTRY:
        return "ASCENDER"
    if first in _DESCENDER_ENTRY:
        return "DESCENDER"
    if first in _LOW_SMALL_ENTRY:
        return "SMALL"
    if first.isupper():
        return "UPPER"
    return "OTHER"


def word_position(prev_ch: str, next_ch: str) -> str:
    """Return ``'solo'``, ``'start'``, ``'end'``, or ``'mid'`` within a word."""
    at_start = not prev_ch or not prev_ch.strip()
    at_end = not next_ch or not next_ch.strip()
    if at_start and at_end:
        return "solo"
    if at_start:
        return "start"
    if at_end:
        return "end"
    return "mid"


def context_hash(token: str, prev_ch: str, next_ch: str, index: int) -> int:
    """Stable FNV-1a 32-bit hash of a token's neighbor context (cross-run safe)."""
    h = 2166136261
    for part in (prev_ch or "^", "|", token, "|", next_ch or "$", "|", str(index % 17)):
        for b in part.encode("utf-8"):
            h ^= b
            h = (h * 16777619) & 0xFFFFFFFF
    return h


@dataclass(frozen=True)
class CoarticulationAdjustment:
    """Deterministic neighbor-driven adjustments before stochastic jitter.

    Attributes:
        kern_em: Horizontal spacing delta before/after token (fraction of size).
        dy_em: Vertical baseline pull (fraction of size; negative = higher).
        shear: Horizontal forward lean (x' = x - shear * y).
        scale_x: Horizontal width multiplier.
        scale_y: Vertical height multiplier.
        ink_gain: Ink opacity/pressure multiplier (1.0 = nominal).
    """

    kern_em: float = 0.0
    dy_em: float = 0.0
    shear: float = 0.0
    scale_x: float = 1.0
    scale_y: float = 1.0
    ink_gain: float = 1.0


def coarticulate(
    prev_ch: str,
    token: str,
    next_ch: str,
    strength: float = 1.0,
) -> CoarticulationAdjustment:
    """Compute biomechanical neighbor adjustments for ``token``."""
    if strength <= 0.0 or not token or not token.strip():
        return CoarticulationAdjustment()

    ex = exit_class(prev_ch)
    cur_en = entry_class(token)
    nxt_en = entry_class(next_ch)
    pos = word_position(prev_ch, next_ch)

    # 1. Contextual kerning between prev_ch[-1] and token[0].
    kern = 0.0
    if prev_ch and prev_ch.strip():
        pair = prev_ch[-1] + token[0]
        if pair in _PAIR_KERN_EM:
            kern += _PAIR_KERN_EM[pair]
        elif ex == "OVERHANG" and cur_en in ("ROUND", "SMALL", "DESCENDER"):
            kern -= 0.065
        elif ex == "HIGH" and cur_en in ("ROUND", "SMALL"):
            kern -= 0.032
        elif ex == "CROSS" and cur_en in ("ASCENDER", "ROUND", "SMALL"):
            kern -= 0.028
        elif ex == "DESCENDER":
            kern += 0.022

        if cur_en == "PUNCT" and ex in ("OVERHANG", "HIGH", "DESCENDER"):
            kern -= 0.055

    # Double-letter spacing: repeated identical characters tuck slightly closer.
    if prev_ch and len(token) == 1 and prev_ch[-1] == token and token.isalpha():
        kern -= 0.018

    # 2. Vertical entry/exit coarticulation pull.
    dy = 0.0
    if ex == "HIGH" and cur_en in ("ROUND", "SMALL"):
        # High exit (o, v, w, r, b) pulls following short vowel/nasal slightly up.
        dy -= 0.018
    elif ex == "DESCENDER":
        # Rebound after a deep loop settles slightly lower on entry.
        dy += 0.012
    elif ex == "CROSS" and token[0] in "hieoa":
        dy -= 0.010

    if nxt_en == "ASCENDER":
        # Upward anticipation toward upcoming tall stroke.
        dy -= 0.008
    elif nxt_en == "DESCENDER":
        dy += 0.006

    # 3. Slant shear & word-envelope shape dynamics.
    shear = 0.0
    sx = 1.0
    sy = 1.0
    ink = 1.0

    if pos == "start":
        # Fresh pen landing: slightly taller, firmer ink, slightly more upright.
        sy += 0.022
        ink += 0.03
        shear -= 0.012
    elif pos == "end":
        # Trailing word exit: slightly wider horizontal release, lighter lift-off.
        sx += 0.024
        sy -= 0.010
        ink -= 0.03
        shear += 0.018
    elif pos == "mid":
        shear += 0.012

    if ex == "HIGH":
        shear += 0.020
    if nxt_en == "ASCENDER":
        shear += 0.015

    s = min(max(strength, 0.0), 2.0)
    return CoarticulationAdjustment(
        kern_em=kern * s,
        dy_em=dy * s,
        shear=shear * s,
        scale_x=1.0 + (sx - 1.0) * s,
        scale_y=1.0 + (sy - 1.0) * s,
        ink_gain=1.0 + (ink - 1.0) * min(s, 1.2),
    )


# Canonical relative character width expectations (used for proportional word/char
# alignment when segmenting natural handwriting lines and photos).
_NARROW_CHARS = frozenset("iIl1!|.,;:'`()[]{}")
_MEDIUM_NARROW_CHARS = frozenset("jftJr-\"/\\")
_WIDE_CHARS = frozenset("mwMW@%&QOGD")
_UPPER_MEDIUM = frozenset("ABCEFHKNPRSTUVXYZ#$023456789")


def expected_char_weight(ch: str) -> float:
    """Relative horizontal advance weight of ``ch`` (~1.0 for average lowercase)."""
    if ch in _NARROW_CHARS:
        return 0.44
    if ch in _MEDIUM_NARROW_CHARS:
        return 0.68
    if ch in _WIDE_CHARS:
        return 1.48
    if ch in _UPPER_MEDIUM:
        return 1.18
    if not ch.strip():
        return 0.55
    return 1.0


def expected_word_weight(word: str) -> float:
    """Expected relative width of ``word``."""
    return sum(expected_char_weight(c) for c in word)


def tokenize_with_ligatures(
    text: str,
    available_ligatures: Sequence[str],
) -> Tuple[str, ...]:
    """Split ``text`` using greedy longest-match over ``available_ligatures``.

    Whitespace and characters without matching multi-char ligatures remain
    single-character tokens. Only matches multi-character tokens within words
    (never spanning spaces).
    """
    lig_set = {g for g in available_ligatures if len(g) > 1 and g.strip()}
    if not lig_set:
        return tuple(text)

    max_len = max(len(g) for g in lig_set)
    out = []
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if not ch.strip():
            out.append(ch)
            i += 1
            continue
        matched = None
        upper = min(max_len, n - i)
        for span in range(upper, 1, -1):
            cand = text[i : i + span]
            if any(not c.strip() for c in cand):
                continue
            if cand in lig_set:
                matched = cand
                break
        if matched is not None:
            out.append(matched)
            i += len(matched)
        else:
            out.append(ch)
            i += 1
    return tuple(out)
