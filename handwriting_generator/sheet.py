"""Printable ruled sheet. (Placeholder; the real engine replaces this.)"""

from __future__ import annotations

import io

from PIL import Image


def sheet_pdf(style: str = "print") -> bytes:
    buf = io.BytesIO()
    Image.new("L", (1700, 2200), 255).save(buf, format="PDF", resolution=200.0)
    return buf.getvalue()
