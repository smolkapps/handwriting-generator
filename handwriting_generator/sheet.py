"""A printable sheet to write on, and reading it back from a photo.

Any paper works for learning; this is for people who like lines to write on. The
four corner marks let a tilted phone photo be squared up, after which the place
of every line is known and the printed text is simply left out.
"""

from __future__ import annotations

import zlib
from typing import List, Optional, Sequence, Tuple

import numpy as np
from PIL import Image
from scipy import ndimage as ndi

from .errors import HandwritingError, UnreadableImage
from .hand import Hand
from .ink import Line, ink_from_photo
from .photo import open_photo
from .prompts import PASSAGES

LINES = PASSAGES[0]

# In 200ths of an inch on US Letter; A4 printers scale it, which the marks undo.
_W, _H = 1700, 2200
_MARK, _MARK_AT = 36, 76
_CORNERS = ((_MARK_AT, _MARK_AT), (_W - _MARK_AT, _MARK_AT), (_W - _MARK_AT, _H - _MARK_AT), (_MARK_AT, _H - _MARK_AT))
_UP_MARK = (_MARK_AT + 90, _MARK_AT)  # a fifth mark that says which way is up
_LEFT, _RIGHT = 110, _W - 110
_TOP, _ROW = 215, 232
_BASE, _X = 158, 44  # baseline within a row, and the guide's x-height


def sheet_pdf(style: str = "print") -> bytes:
    """The sheet as a one-page PDF, all vector."""
    k = 72 / 200
    ops = ["0 g"]
    half = _MARK / 2
    for x, y in _CORNERS:
        ops.append(f"{(x - half) * k:.2f} {(_H - y - half) * k:.2f} {_MARK * k:.2f} {_MARK * k:.2f} re f")
    x, y = _UP_MARK
    ops.append(f"{(x - 11) * k:.2f} {(_H - y - 11) * k:.2f} {22 * k:.2f} {22 * k:.2f} re f")
    how = "Join your letters, the way you normally do." if style == "cursive" else "Write the way you normally do."
    ops.append(_text(_LEFT, 168, 11, f"Copy each line underneath in a dark pen. {how} Then photograph the whole page.", k))
    for i, line in enumerate(LINES):
        y = _TOP + i * _ROW
        ops.append(_text(_LEFT, y + 26, 11, line, k))
        ops.append("0.80 0.86 0.94 RG 0.7 w [] 0 d")
        ops.append(f"{_LEFT * k:.2f} {(_H - y - _BASE) * k:.2f} m {_RIGHT * k:.2f} {(_H - y - _BASE) * k:.2f} l S")
        ops.append("0.86 0.90 0.95 RG 0.5 w [2 3] 0 d")
        ops.append(f"{_LEFT * k:.2f} {(_H - y - _BASE + _X) * k:.2f} m {_RIGHT * k:.2f} {(_H - y - _BASE + _X) * k:.2f} l S")
    body = zlib.compress("\n".join(ops).encode("latin-1"))
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Count 1 /Kids [3 0 R] >>",
        f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {_W * k:.0f} {_H * k:.0f}] /Contents 4 0 R "
        "/Resources << /Font << /F 5 0 R >> >> >>".encode(),
        f"<< /Filter /FlateDecode /Length {len(body)} >>\nstream\n".encode() + body + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
    ]
    out, offsets = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n"), []
    for i, obj in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n".encode() + obj + b"\nendobj\n"
    start = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    out += b"".join(f"{at:010d} 00000 n \n".encode() for at in offsets)
    out += f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{start}\n%%EOF\n".encode()
    return bytes(out)


def _text(x: float, y: float, size: float, text: str, k: float) -> str:
    safe = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    return f"0.25 g BT /F {size} Tf {x * k:.2f} {(_H - y) * k:.2f} Td ({safe}) Tj ET 0 g"


def read_sheet(hand: Hand, image: bytes):
    """Learn from a filled-in sheet."""
    from .learn import LearnReport, read_known_lines

    page = _square_up(np.asarray(open_photo(image)))
    if page is None:
        raise UnreadableImage(
            "The sheet's corner marks weren't found. Photograph the whole page, flat, with all four in view."
        )
    ink = ink_from_photo(page)
    lines = []
    for i in range(len(LINES)):
        y = _TOP + i * _ROW
        band = ink[y + 38: y + _ROW + 22, _LEFT - 40: _RIGHT + 40].copy()
        band[_ROW - 38 + 2:, :] = 0  # the next line's printed text starts here
        lines.append(Line(band, float(_BASE - 38), float(_X), top=y + 38, left=_LEFT - 40))
    written = [ln for ln in lines if (ln.alpha > 0.5).sum() > 200]
    if not written:
        raise HandwritingError("Nothing seems to be written on this sheet yet.")
    texts = [LINES[i] for i, ln in enumerate(lines) if (ln.alpha > 0.5).sum() > 200]
    found, missed = read_known_lines(hand, written, texts)
    if not found:
        raise HandwritingError("The writing on the sheet couldn't be matched to its lines.")
    return LearnReport(
        added=hand.add_words("sheet", found),
        skipped=[{"text": w, "reason": "It couldn't be made out."} for w in missed],
    )


def _square_up(gray: np.ndarray) -> Optional[np.ndarray]:
    """Flatten a photo of the sheet to its printed geometry, whichever way up it is."""
    h, w = gray.shape
    k = min(1.0, 1800 / max(h, w))
    small = np.asarray(Image.fromarray(gray).resize((round(w * k), round(h * k)), Image.BOX), np.float32)
    paper = ndi.maximum_filter(ndi.uniform_filter(small, 5), size=max(9, min(small.shape) // 12))
    dark = small < 0.55 * paper
    labels, count = ndi.label(dark)
    squares = []
    for i, box in enumerate(ndi.find_objects(labels), start=1):
        bh, bw = box[0].stop - box[0].start, box[1].stop - box[1].start
        if not (0.008 * min(small.shape) < bw < 0.06 * max(small.shape) and 0.5 < bw / bh < 2.0):
            continue
        if box[0].start == 0 or box[1].start == 0 or box[0].stop == dark.shape[0] or box[1].stop == dark.shape[1]:
            continue  # the table showing past a corner of the page
        area = int((labels[box] == i).sum())
        if area > 0.72 * bw * bh:
            cy, cx = ndi.center_of_mass(labels[box] == i)
            squares.append((area, box[1].start + cx, box[0].start + cy))
    if len(squares) < 5:
        return None
    # The corner marks are the four largest squares that span the page.
    squares.sort(reverse=True)
    points = np.array([(x, y) for _, x, y in squares[:12]])
    centre = np.array([small.shape[1], small.shape[0]]) / 2
    corners = []
    for sx, sy in ((-1, -1), (1, -1), (1, 1), (-1, 1)):
        side = [(p - centre) @ (sx, sy) if (p[0] - centre[0]) * sx > 0 and (p[1] - centre[1]) * sy > 0 else -1e9 for p in points]
        if max(side) < 0:
            return None
        corners.append(points[int(np.argmax(side))])
    quad = np.array(corners) / k + 0.5 / k
    for turn in range(4):
        source = np.roll(quad, -turn, axis=0)
        flat = Image.fromarray(gray).transform(
            (_W, _H), Image.PERSPECTIVE, _perspective(_CORNERS, source), Image.BICUBIC, fillcolor=255)
        page = np.asarray(flat)
        x, y = _UP_MARK
        mark, beside = page[y - 7: y + 8, x - 7: x + 8].mean(), page[y - 7: y + 8, x + 40: x + 60].mean()
        if mark < 0.6 * beside:
            return page
    return None


def _perspective(target: Sequence[Tuple[float, float]], source: np.ndarray) -> List[float]:
    """Pillow's eight coefficients that map the flat page back onto the photo."""
    rows, values = [], []
    for (x, y), (u, v) in zip(target, source):
        rows += [[x, y, 1, 0, 0, 0, -u * x, -u * y], [0, 0, 0, x, y, 1, -v * x, -v * y]]
        values += [u, v]
    return np.linalg.solve(np.array(rows, float), np.array(values, float)).tolist()


__all__ = ["LINES", "read_sheet", "sheet_pdf"]
