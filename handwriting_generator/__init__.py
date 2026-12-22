"""handwriting_generator — personal handwriting capture & synthesis engine.

Renders text into natural-looking handwritten PNGs and print-ready 300-DPI PDFs
using either a captured HandPack (from a 1-page natural word sheet, freeform
photos of existing handwriting, or a character grid) or a bundled handwriting
font — with biomechanical neighbor coarticulation, connected multi-letter
ligatures, anti-repeat allograph selection, and autocorrelated wrist drift.
"""

from .coarticulation import COMMON_LIGATURES, coarticulate
from .fonts import default_font_path
from .hand import HandPack, hands_dir, list_packs
from .ingest import ingest
from .photo_ingest import ingest_photos
from .render import HandwritingRenderer, RenderConfig, render_text

__all__ = [
    "COMMON_LIGATURES",
    "HandPack",
    "HandwritingRenderer",
    "RenderConfig",
    "coarticulate",
    "default_font_path",
    "hands_dir",
    "ingest",
    "ingest_photos",
    "list_packs",
    "render_text",
    "__version__",
]

__version__ = "0.3.0"
