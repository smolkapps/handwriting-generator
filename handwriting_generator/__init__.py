"""Learn someone's handwriting, print or cursive, and write new text in it."""

from .errors import HandwritingError
from .hand import Hand, HandStore
from .learn import learn_photo, learn_sheet, learn_strokes
from .render import RenderOptions, export_file, preview_png

__version__ = "0.4.0.dev0"

__all__ = [
    "Hand", "HandStore", "HandwritingError", "RenderOptions", "export_file",
    "learn_photo", "learn_sheet", "learn_strokes", "preview_png", "__version__",
]
