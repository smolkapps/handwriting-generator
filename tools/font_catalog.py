"""List the handwriting fonts the letter model trains on, and measure each one.

    python tools/font_catalog.py FONTS_DIR            measures the fonts, writes tools/fonts.json
    python tools/font_catalog.py FONTS_DIR --fetch    downloads them from Google Fonts first

All of them are under the Open Font License or Apache 2.0, which leave rendered
text, and so the trained model, unrestricted. The fonts themselves stay out of
the repository. Needs the same packages as ``train_letters.py``.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
from scipy import ndimage as ndi

sys.path[:0] = [str(Path(__file__).resolve().parent.parent), str(Path(__file__).resolve().parent)]
import letter_data as D  # noqa: E402

CATALOG = Path(__file__).with_name("fonts.json")
# Not English handwriting: other scripts, all-capital faces, outlines and ornaments.
_SKIP = re.compile(
    r"Arabic|Deva|Thai|Hebrew|GDL|TC$|SC$|Yuji|Nanum|Arrows|Dots|Guides|Bpmf|Iansui|Cao$|Cang$|Zheng$|Xing$|Klee|"
    r"Yomogi|Hachi|Dokdo|Gaegu|Gamja|Melody|Slackside|Ballet|Swash|Unicase|Betania|Yuyu|Water Brush|Splash|"
    r"Neonderthaw|Bonbon|Butterfly|Fleur|Kapakana|Sriracha|Itim|Mali$|Comic|Lakki|Chilanka|Mynerve|Permanent|"
    r"Rock Salt|Eagle|Mrs Sheppards|Fondamento|Tapestry|Grechen")


def fetch(folder: Path) -> None:
    """Every Latin family Google Fonts files under handwriting, as plain .ttf."""
    def get(url, agent="Mozilla/4.0"):  # an old browser is sent .ttf rather than .woff2
        return urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": agent}), timeout=60).read()

    listing = get("https://fonts.google.com/metadata/fonts").decode()
    families = [f["family"] for f in json.loads(listing[listing.index("{"):])["familyMetadataList"]
                if f["category"] == "Handwriting" and "latin" in f["subsets"] and not _SKIP.search(f["family"])]
    folder.mkdir(parents=True, exist_ok=True)

    def one(family):
        path = folder / (family.replace(" ", "") + ".ttf")
        if not path.exists():
            css = get("https://fonts.googleapis.com/css?family=" + urllib.parse.quote(family)).decode()
            path.write_bytes(get(re.search(r"url\((https://[^)]+\.ttf)\)", css).group(1)))

    with ThreadPoolExecutor(8) as pool:
        list(pool.map(one, families))
    print(f"{len(families)} families in {folder}")


def _word(path: str, text: str, px: int):
    """One ink image per letter, all the same size, and the baseline's row."""
    glyphs, advance = D._shape(path, text, px)
    left = int(min(0, *(x + l for x, _, l, _ in glyphs))) - 2
    width = int(max(advance, *(x + l + im.shape[1] for x, im, l, _ in glyphs))) - left + 4
    up = int(max(top for *_, top in glyphs)) + 2
    height = up + int(max(im.shape[0] - top for _, im, _, top in glyphs)) + 4
    stack = np.zeros((len(text), height, width), np.float32)
    for i, (x, im, l, top) in enumerate(glyphs):
        r, c = int(round(up - top)), int(round(x + l)) - left
        stack[i, r: r + im.shape[0], c: c + im.shape[1]] = im
    return stack, up


def measure(path: Path):
    """Its size, slant, pen and how many neighbours join; None if it can't be used."""
    pairs = ["".join(p) for p in zip("minutehandsomelovingcurv", "inutehandsomelovingcurve")]
    if any(D._shape(str(path), text, 40) is None for text in [D.LOWER + D.UPPER + D.DIGITS, *pairs]):
        return None  # letters missing, or two of them drawn as one
    px = 200
    heights = {}
    for name, ch in (("xh", "x"), ("cap", "H")):
        stack, base = _word(str(path), ch, px)
        heights[name] = (base - np.nonzero((stack[0] > 0.5).any(1))[0][0]) / px
    if not 0.1 < heights["xh"] < 0.9:
        return None
    # The slant is the one that makes upright strokes stack up into the tallest columns.
    ys, xs = np.nonzero(_word(str(path), "lhinutdbk", px)[0].max(0) > 0.5)
    leans = np.linspace(-0.3, 1.1, 57)
    peaks = [(np.bincount((xs + t * ys - min(0, t) * ys.max()).astype(int)) ** 2.0).sum() for t in leans]
    ink = ndi.distance_transform_edt(_word(str(path), "xzvnou", px)[0].max(0) > 0.5)
    ridge = ink[(ink == ndi.maximum_filter(ink, 3)) & (ink > 1)]
    touching = 0
    for pair in pairs:
        (one, two), _ = _word(str(path), pair, 120)
        touching += bool((ndi.binary_dilation(one > 0.4) & (two > 0.4)).any())
    row = dict(joined=touching / len(pairs), **heights, slant=leans[int(np.argmax(peaks))],
               pen=2 * np.median(ridge) / px if len(ridge) else 0.05)
    return dict(font=path.name, **{k: round(float(v), 3) for k, v in row.items()})


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("folder", type=Path)
    p.add_argument("--fetch", action="store_true")
    a = p.parse_args()
    if a.fetch:
        fetch(a.folder)
    rows = [row for row in map(measure, sorted(a.folder.glob("*.ttf"))) if row]
    CATALOG.write_text("[\n" + ",\n".join(json.dumps(r) for r in rows) + "\n]\n")
    print(f"{len(rows)} usable fonts, {sum(r['joined'] >= 0.75 for r in rows)} of them cursive; wrote {CATALOG}")


if __name__ == "__main__":
    main()
