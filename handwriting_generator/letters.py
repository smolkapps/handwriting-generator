"""Recognise letters well enough to find where each one starts and ends.

A small network (about 200 KB) looks at a line of writing once. After that,
asking "how much does the ink between here and there look like a g?" costs
almost nothing, so the aligner can try thousands of ways to split a line.

Runs on NumPy alone. ``tools/train_letters.py`` makes the weights.
"""

from __future__ import annotations

import functools
from pathlib import Path
from typing import Dict, Sequence

import numpy as np

UNIT = 10  # pixels per x-height in the model's view of a line
ABOVE, BELOW = 24, 12  # rows above and below the baseline
ROWS = ABOVE + BELOW
ROW_BINS = 9
INSIDE = 6  # slices across a candidate letter
AROUND = 4.0  # pixels of context on each side
CUT_SLICES, CUT_STEP = 8, 2.5
JUNK = -1  # last class: "not one whole letter"

_ALIKE = ("oO0", "cC", "sS5", "vV", "wW", "xX", "zZ2", "uU", "kK", "pP", "lI1|/", "'\",", ".-", "mM", "yY", "jJ",
          "gq9", "B8", "b6", "fF", "tT", "iI", "dD")

_MODEL = Path(__file__).resolve().parent / "model" / "letters.npz"


class LetterModel:
    def __init__(self, path: Path = _MODEL) -> None:
        with np.load(path, allow_pickle=False) as z:
            self.w: Dict[str, np.ndarray] = {
                k: z[k].astype(np.float32) for k in z.files if z[k].dtype.kind == "f"
            }
            self.classes = str(z["classes"])
        self.index = {ch: i for i, ch in enumerate(self.classes)}
        # Pairs that differ only by size or context, like "o" and "O" and "0".
        self.alike = {c: [self.index[o] for g in _ALIKE if c in g for o in g if o in self.index] or [i]
                      for c, i in self.index.items()}

    def looks_like(self, looks: np.ndarray, ch: str) -> np.ndarray:
        """Log-probability that each piece is ``ch`` or something just like it.

        The text is known, so an "0" that could pass for an "O" is no worse for it.
        """
        return np.logaddexp.reduce(looks[:, self.alike[ch]], axis=1)

    def likeness(self, looks: np.ndarray, text: str) -> np.ndarray:
        """0 to 1 for each piece in turn: how much it looks like its letter."""
        return np.array([min(1.0, float(np.exp(self.looks_like(looks[i: i + 1], c)[0]))) if c in self.index else 0.0
                         for i, c in enumerate(text)])

    def read(self, view: np.ndarray) -> "Reading":
        """Take in a ``ROWS``-tall view of a line (ink 1, paper 0)."""
        x = _conv(view[None].astype(np.float32), self.w["c1"], self.w["b1"])
        x = _conv(x, self.w["c2"], self.w["b2"])
        d, h, w = x.shape
        x = x.reshape(d, ROW_BINS, h // ROW_BINS, w).mean(2).reshape(d * ROW_BINS, w)
        return Reading(self, x)


class Reading:
    """What the model saw in one line; query it for letters and splits."""

    def __init__(self, model: LetterModel, columns: np.ndarray) -> None:
        self.model, self.columns = model, columns
        total = np.zeros((columns.shape[1] + 1, columns.shape[0]), np.float64)
        np.cumsum(columns.T, axis=0, dtype=np.float64, out=total[1:])
        self._total = total.astype(np.float32)

    @classmethod
    def joined(cls, readings: "Sequence[Reading]", gap: int) -> "Reading":
        """Several lines end to end, ``gap`` blank columns after each."""
        blank = np.zeros((len(readings[0].columns), gap), np.float32)
        return cls(readings[0].model, np.concatenate([c for r in readings for c in (r.columns, blank)], 1))

    def _sum_to(self, x: np.ndarray) -> np.ndarray:
        x = np.clip(x, 0.0, len(self._total) - 1.0)
        i = np.minimum(x.astype(np.int64), len(self._total) - 2)
        f = (x - i)[..., None].astype(np.float32)
        return self._total[i] * (1.0 - f) + self._total[i + 1] * f

    def pieces(self, a: np.ndarray, b: np.ndarray) -> np.ndarray:
        """Log-probabilities, one row per piece ``a..b``, one column per class."""
        a, b = np.asarray(a, np.float64), np.asarray(b, np.float64)
        # A full page has 100,000 candidate pieces, so work through them in slices.
        parts = [self._pieces(a[i: i + 1024], b[i: i + 1024]) for i in range(0, max(1, len(a)), 1024)]
        return parts[0] if len(parts) == 1 else np.concatenate(parts)

    def _pieces(self, a: np.ndarray, b: np.ndarray) -> np.ndarray:
        width = np.maximum(b - a, 1e-3)
        edges = a[:, None] + width[:, None] * (np.arange(INSIDE + 1) / INSIDE)
        inside = np.diff(self._sum_to(edges), axis=1) / (width / INSIDE)[:, None, None].astype(np.float32)
        before = (self._sum_to(a) - self._sum_to(a - AROUND)) / AROUND
        after = (self._sum_to(b + AROUND) - self._sum_to(b)) / AROUND
        x = np.concatenate([before[:, None], inside, after[:, None]], 1).reshape(len(a), -1)
        x = np.concatenate([x, np.log(width / UNIT)[:, None]], 1).astype(np.float32)
        w = self.model.w
        hidden = np.maximum((x - w["mu"]) / w["sd"] @ w["f1"] + w["g1"], 0.0)
        return _log_softmax(hidden @ w["f2"] + w["g2"])

    def cuts(self, x: np.ndarray) -> np.ndarray:
        """Log-probability that a letter ends at each ``x``."""
        x = np.asarray(x, np.float64)
        return np.concatenate([self._cuts(x[i: i + 1024]) for i in range(0, max(1, len(x)), 1024)])

    def _cuts(self, x: np.ndarray) -> np.ndarray:
        edges = x[:, None] + (np.arange(CUT_SLICES + 1) - CUT_SLICES / 2) * CUT_STEP
        f = (np.diff(self._sum_to(edges), axis=1) / CUT_STEP).reshape(len(x), -1).astype(np.float32)
        w = self.model.w
        hidden = np.maximum((f - w["cmu"]) / w["csd"] @ w["h1"] + w["k1"], 0.0)
        return -np.logaddexp(0.0, -(hidden @ w["h2"] + w["k2"])[:, 0])


@functools.lru_cache(maxsize=1)
def model() -> LetterModel:
    return LetterModel()


def _conv(x: np.ndarray, kernel: np.ndarray, bias: np.ndarray) -> np.ndarray:
    """5x5 convolution plus ReLU, one small matrix product per kernel cell."""
    c, h, w = x.shape
    d = kernel.shape[0]
    padded = np.pad(x, ((0, 0), (2, 2), (2, 2)))
    out = np.zeros((d, h * w), np.float32)
    # Before 2.3, NumPy multiplied matrices ten times slower unless each lay in one block.
    cells = np.ascontiguousarray(kernel.transpose(2, 3, 0, 1))
    for i in range(5):
        for j in range(5):
            out += cells[i, j] @ padded[:, i: i + h, j: j + w].reshape(c, -1)
    out += bias[:, None]
    return np.maximum(out, 0.0, out=out).reshape(d, h, w)


def _log_softmax(x: np.ndarray) -> np.ndarray:
    x = x - x.max(1, keepdims=True)
    return x - np.log(np.exp(x).sum(1, keepdims=True))


__all__ = ["ABOVE", "BELOW", "JUNK", "LetterModel", "ROWS", "Reading", "UNIT", "model"]
