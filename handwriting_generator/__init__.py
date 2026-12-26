"""Learn someone's handwriting, print or cursive, and write new text in it."""

import os

# The matrices here are so small that sharing one out over every core takes six times the work and
# saves no time. NumPy looks at these only once, as it loads.
for _name in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "VECLIB_MAXIMUM_THREADS"):
    os.environ.setdefault(_name, "1")

from .errors import HandwritingError
from .hand import Hand, HandStore
from .learn import learn_photo, learn_sheet, learn_strokes
from .render import RenderOptions, export_file, preview_png

__version__ = "0.4.0"

__all__ = [
    "Hand", "HandStore", "HandwritingError", "RenderOptions", "export_file",
    "learn_photo", "learn_sheet", "learn_strokes", "preview_png", "__version__",
]
