"""Per-glyph and autocorrelated line-level handwriting perturbation ("jitter").

Real handwriting exhibits two distinct layers of variation:
  1. Smooth, autocorrelated biomechanical wrist motion across a line — mean-
     reverting baseline drift (AR(1) process), subtle line-slope trend, and
     word-coherent slant angle.
  2. Per-glyph allographic micro-variation — horizontal/vertical aspect wobble,
     slant shear, slight rotation, spacing fluctuation, and pen-pressure ink
     density modulation.

All randomness flows through an explicit :class:`random.Random` instance passed
in by the caller so the same seed produces byte-identical renders. When
``jitter == 0.0``, every stochastic offset evaluates to exact neutral values.
"""

from __future__ import annotations

import random
from dataclasses import dataclass


@dataclass(frozen=True)
class GlyphJitter:
    """Perturbation applied to a single glyph relative to its ideal position.

    Attributes:
        dx: Horizontal advance tweak in pixels (applied *after* drawing, so it
            nudges inter-glyph spacing without shifting the first glyph).
        dy: Vertical baseline offset in pixels (positive = down).
        rotation: Counter-clockwise angle in degrees.
        scale: Isotropic size multiplier around 1.0 (kept for API compatibility).
        scale_x: Horizontal width multiplier around 1.0.
        scale_y: Vertical height multiplier around 1.0.
        shear: Horizontal italic shear (x' = x - shear * y).
        ink_gain: Ink opacity/pressure multiplier around 1.0.
    """

    dx: float = 0.0
    dy: float = 0.0
    rotation: float = 0.0
    scale: float = 1.0
    scale_x: float = 1.0
    scale_y: float = 1.0
    shear: float = 0.0
    ink_gain: float = 1.0


# Tuned amplitudes at jitter == 1.0 (for ~48pt text; scaled proportionally).
_BASE_DX = 1.1
_BASE_DY = 1.5
_BASE_ROTATION = 1.5  # degrees
_BASE_SCALE = 0.035  # +/- 3.5%
_BASE_ANISO = 0.032  # +/- 3.2% independent x/y aspect shape change
_BASE_SHEAR = 0.048  # +/- ~2.7 deg slant deformation
_BASE_INK = 0.08  # subtle pen-pressure variation


def glyph_jitter(rng: random.Random, jitter: float) -> GlyphJitter:
    """Sample a single :class:`GlyphJitter` (stateless helper, backward-compat)."""
    r_dx = rng.uniform(-1.0, 1.0)
    r_dy = rng.uniform(-1.0, 1.0)
    r_rot = rng.uniform(-1.0, 1.0)
    r_scale = rng.uniform(-1.0, 1.0)
    r_aniso = rng.uniform(-1.0, 1.0)
    r_shear = rng.uniform(-1.0, 1.0)
    r_ink = rng.uniform(-1.0, 1.0)

    if jitter <= 0.0:
        return GlyphJitter()

    eff = min(jitter, 2.5)
    iso = 1.0 + r_scale * _BASE_SCALE * jitter
    sx = iso * (1.0 + r_aniso * _BASE_ANISO * eff)
    sy = iso * (1.0 - 0.6 * r_aniso * _BASE_ANISO * eff)

    return GlyphJitter(
        dx=r_dx * _BASE_DX * jitter,
        dy=r_dy * _BASE_DY * jitter,
        rotation=r_rot * _BASE_ROTATION * jitter,
        scale=iso,
        scale_x=max(0.75, sx),
        scale_y=max(0.75, sy),
        shear=r_shear * _BASE_SHEAR * eff,
        ink_gain=max(0.72, min(1.12, 1.0 + r_ink * _BASE_INK * eff)),
    )


def line_baseline_offset(rng: random.Random, jitter: float) -> float:
    """Sample a small whole-line vertical drift so lines aren't perfectly level.

    Advances ``rng`` by exactly one draw. Returns 0.0 when ``jitter == 0``.
    """
    r = rng.uniform(-1.0, 1.0)
    if jitter <= 0.0:
        return 0.0
    return r * _BASE_DY * 0.8 * jitter


class LineMotionState:
    """Autocorrelated wrist motion along a single line of handwriting.

    Maintains a smooth AR(1) baseline wave, gentle whole-line slope, and
    word-coherent slant bias so neighboring letters flow naturally instead of
    oscillating with uncorrelated ransom-note white noise.
    """

    def __init__(self, rng: random.Random, jitter: float, font_size: int = 48) -> None:
        self._rng = rng
        self._jitter = jitter
        self._size_scale = max(0.45, font_size / 48.0)

        s_slope = rng.uniform(-1.0, 1.0)
        s_slant = rng.uniform(-1.0, 1.0)
        s_y0 = rng.uniform(-1.0, 1.0)

        if jitter <= 0.0:
            self._drift_y = 0.0
            self._slope_per_char = 0.0
            self._word_slant = 0.0
            self._word_ink = 1.0
        else:
            eff = min(jitter, 2.2)
            self._drift_y = s_y0 * 0.8 * eff * self._size_scale
            # Subtle upward or downward wrist drift across a long line (~ +/- 2-4px).
            self._slope_per_char = s_slope * 0.045 * eff * self._size_scale
            self._word_slant = s_slant * 0.032 * eff
            self._word_ink = 1.0

    def on_word_boundary(self) -> None:
        """Update wrist state when the pen lifts between words."""
        r_hop = self._rng.uniform(-1.0, 1.0)
        r_slant = self._rng.uniform(-1.0, 1.0)
        r_ink = self._rng.uniform(-1.0, 1.0)
        if self._jitter <= 0.0:
            return
        eff = min(self._jitter, 2.2)
        # Pen lift partially resets baseline drift toward the ruled line.
        self._drift_y = (
            0.55 * self._drift_y + r_hop * 1.15 * eff * self._size_scale
        )
        self._word_slant = 0.5 * self._word_slant + r_slant * 0.035 * eff
        self._word_ink = 1.0 + r_ink * 0.045 * eff

    def next_glyph(self) -> GlyphJitter:
        """Advance wrist state by one token and return its combined perturbation."""
        base = glyph_jitter(self._rng, self._jitter)
        r_wave = self._rng.uniform(-1.0, 1.0)
        if self._jitter <= 0.0:
            return GlyphJitter()

        eff = min(self._jitter, 2.2)
        # AR(1) mean-reverting baseline drift + subtle micro-step.
        self._drift_y = (
            0.80 * self._drift_y
            + r_wave * 0.75 * eff * self._size_scale
            + self._slope_per_char
        )
        # Clamp drift so lines never crash into adjacent lines even at high jitter.
        max_drift = 5.5 * eff * self._size_scale
        self._drift_y = max(-max_drift, min(max_drift, self._drift_y))

        return GlyphJitter(
            dx=base.dx * self._size_scale,
            dy=self._drift_y + 0.42 * base.dy * self._size_scale,
            rotation=0.65 * base.rotation,
            scale=base.scale,
            scale_x=base.scale_x,
            scale_y=base.scale_y,
            shear=self._word_slant + 0.75 * base.shear,
            ink_gain=max(0.70, min(1.15, self._word_ink * base.ink_gain)),
        )
