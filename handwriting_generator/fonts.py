"""The built-in handwriting font, for text nobody has taught the app yet.

"Shadows Into Light" by Kimberly Geswein, under the SIL Open Font License 1.1,
whose text (``fonts/OFL.txt``) has to travel with it.
"""

from __future__ import annotations

from pathlib import Path


def default_font_path() -> Path:
    return Path(__file__).resolve().parent / "fonts" / "ShadowsIntoLight.ttf"
