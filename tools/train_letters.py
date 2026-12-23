"""Train the letter model in ``handwriting_generator/model/letters.npz``.

    pip install torch uharfbuzz freetype-py scikit-image
    python tools/font_catalog.py FONTS_DIR --fetch
    python tools/train_letters.py --fonts FONTS_DIR --nist EMNIST_DIR

EMNIST_DIR holds the two "byclass-test" files of EMNIST, still gzipped. The app
needs none of these packages or files. The shipped model took about ten minutes
on an M5 Max.

Train only on data that leaves the weights unrestricted: rendered OFL/Apache
fonts and NIST public-domain letters. Never add BRUSH, IAM or other
non-commercial sets here, because the weights ship under this project's MIT
license. Use those to measure, if at all.
"""

from __future__ import annotations

import argparse
import json
import multiprocessing as mp
import random
import sys
import time
from pathlib import Path

import numpy as np

sys.path[:0] = [str(Path(__file__).resolve().parent.parent), str(Path(__file__).resolve().parent)]
import letter_data as D  # noqa: E402
from handwriting_generator import letters as L  # noqa: E402

CLASSES = D.CHARSET
_ctx = {}


def held_out(name: str) -> bool:
    """One font family in seven is kept back to measure on."""
    return sum(ord(c) * (i + 3) for i, c in enumerate(name)) % 7 == 0


def _setup(fonts, folder, nist, words):
    _ctx.update(fonts=fonts, folder=folder, texts=D.Texts(words), bank=D.load_nist(nist) if nist else None)
    _ctx["cursive"] = [f for f in fonts if f["joined"] >= 0.5]


def _make(seed_and_count):
    seed, count = seed_and_count
    rng, nrng, out = random.Random(seed), np.random.default_rng(seed), []
    while len(out) < count:
        r = rng.random()
        if _ctx["bank"] is not None and r < 0.22:
            text = _ctx["texts"].pick(rng, letters_only=True)
            made = D.nist_word(_ctx["bank"], text, rng, nrng)
        else:
            text = _ctx["texts"].pick(rng)
            pool = _ctx["cursive"] if r < 0.68 and _ctx["cursive"] else _ctx["fonts"]
            made = D.font_word(rng.choice(pool), _ctx["folder"], text, rng, nrng)
        if made is None:
            continue
        img, cuts = made
        if img.shape[1] < 900 and np.all(np.diff(cuts) > 0.6):
            out.append(((img * 255).astype(np.uint8), cuts, text))
    return out


def make_words(fonts, folder, nist, count, seed):
    words = Path("/usr/share/dict/words").read_text().split()
    jobs = [(seed + i, 250) for i in range(count // 250)]
    with mp.get_context("spawn").Pool(max(2, mp.cpu_count() - 6), _setup, (fonts, folder, nist, words)) as pool:
        return [w for part in pool.imap_unordered(_make, jobs) for w in part]


def batches(data, size, rng, shuffle=True):
    order = list(range(len(data)))
    if shuffle:
        rng.shuffle(order)
    for i in range(0, len(order) - size + 1, size):
        yield [data[k] for k in order[i: i + size]]


def assemble(batch, nrng):
    """Lay words end to end and pick pieces and split points to ask about."""
    gap = 12
    width = sum(im.shape[1] + gap for im, _, _ in batch)
    strip = np.zeros((L.ROWS, width), np.float32)
    a, b, y, cx, cy = [], [], [], [], []
    x = 0
    for im, cuts, text in batch:
        w = im.shape[1]
        strip[:, x: x + w] = im / 255.0
        n = len(text)
        c = cuts + x
        noise = nrng.normal(0, 0.8, (2, n))
        a += list(c[:-1] + noise[0]); b += list(c[1:] + noise[1]); y += [CLASSES.index(t) for t in text]
        m = int(1.6 * n) + 2
        s = nrng.uniform(c[0] - 4, c[-1] + 2, m)
        e = s + np.exp(nrng.normal(np.log(9), 0.55, m)) + 1.5
        # Exact spans of two letters, and halves of one, are the likeliest mistakes.
        k = nrng.integers(0, max(1, n - 1), m)
        two = nrng.random(m) < 0.3
        s[two] = c[k][two]; e[two] = c[np.minimum(k + 2, n)][two]
        half = ~two & (nrng.random(m) < 0.35)
        mid = c[k] + (c[k + 1] - c[k]) * nrng.uniform(0.35, 0.65, m)
        left = nrng.random(m) < 0.5
        s[half & left] = c[k][half & left]; e[half & left] = mid[half & left]
        s[half & ~left] = mid[half & ~left]; e[half & ~left] = c[k + 1][half & ~left]
        near_a = np.abs(s[:, None] - c[None, :-1]) ; near_b = np.abs(e[:, None] - c[None, 1:])
        letter_w = np.diff(c)[None, :]
        good = ((near_a < np.minimum(3.0, 0.28 * letter_w)) & (near_b < np.minimum(3.0, 0.28 * letter_w))).any(1)
        ok = ~good & (e - s > 1.2)
        a += list(s[ok]); b += list(e[ok]); y += [len(CLASSES)] * int(ok.sum())
        p = nrng.uniform(x, x + w, 3 * n)
        d = np.abs(p[:, None] - c[None]).min(1)
        p = p[d > 2.2]
        cx += list(c + nrng.normal(0, 0.45, n + 1)) + list(p); cy += [1.0] * (n + 1) + [0.0] * len(p)
        x += w + gap
    f = lambda v: np.asarray(v, np.float32)
    return strip, f(a), f(b), np.asarray(y, np.int64), f(cx), f(cy)


def build(torch):
    nn, F = torch.nn, torch.nn.functional

    class Net(nn.Module):
        def __init__(self, c1=16, c2=28, hidden=192):
            super().__init__()
            self.c1, self.c2 = nn.Conv2d(1, c1, 5, padding=2), nn.Conv2d(c1, c2, 5, padding=2)
            d = c2 * L.ROW_BINS
            self.n1, self.f1, self.f2 = nn.BatchNorm1d(d * (L.INSIDE + 2) + 1), nn.Linear(d * (L.INSIDE + 2) + 1, hidden), nn.Linear(hidden, len(CLASSES) + 1)
            self.n2, self.h1, self.h2 = nn.BatchNorm1d(d * L.CUT_SLICES), nn.Linear(d * L.CUT_SLICES, 64), nn.Linear(64, 1)
            self.drop = nn.Dropout(0.25)

        def total(self, strip):
            x = F.relu(self.c2(F.relu(self.c1(strip[None, None]))))[0]
            x = x.reshape(x.shape[0], L.ROW_BINS, L.ROWS // L.ROW_BINS, -1).mean(2).flatten(0, 1).T
            return torch.cat([torch.zeros_like(x[:1]), torch.cumsum(x, 0)])

        @staticmethod
        def upto(t, x):
            x = x.clamp(0, len(t) - 1.0)
            i = x.long().clamp(max=len(t) - 2)
            f = (x - i)[..., None]
            return t[i] * (1 - f) + t[i + 1] * f

        def forward(self, strip, a, b, cx):
            t = self.total(strip)
            w = (b - a).clamp(min=1e-3)
            e = a[:, None] + w[:, None] * torch.arange(L.INSIDE + 1, device=a.device) / L.INSIDE
            inside = torch.diff(self.upto(t, e), dim=1) / (w / L.INSIDE)[:, None, None]
            before = (self.upto(t, a) - self.upto(t, a - L.AROUND)) / L.AROUND
            after = (self.upto(t, b + L.AROUND) - self.upto(t, b)) / L.AROUND
            x = torch.cat([torch.cat([before[:, None], inside, after[:, None]], 1).flatten(1), torch.log(w / L.UNIT)[:, None]], 1)
            letters = self.f2(self.drop(F.relu(self.f1(self.drop(self.n1(x))))))
            e = cx[:, None] + (torch.arange(L.CUT_SLICES + 1, device=a.device) - L.CUT_SLICES / 2) * L.CUT_STEP
            c = (torch.diff(self.upto(t, e), dim=1) / L.CUT_STEP).flatten(1)
            return letters, self.h2(F.relu(self.h1(self.drop(self.n2(c)))))[:, 0]

    return Net()


def letter_extents(fonts, folder):
    """Median and spread of each letter's top and bottom, in x-heights."""
    tops, bottoms = (np.full((len(CLASSES), len(fonts)), np.nan) for _ in range(2))
    for j, f in enumerate(fonts):
        for i, ch in enumerate(CLASSES):
            shaped = D._shape(f"{folder}/{f['font']}", ch, 40 / f["xh"])
            if shaped is None or not shaped[0][0][1].size:
                continue
            _, im, _, top = shaped[0][0]
            r = np.nonzero((im > 0.5).any(1))[0]
            if len(r):
                tops[i, j], bottoms[i, j] = (top - r[0]) / 40, (top - r[-1] - 1) / 40
    spread = lambda m: (np.nanpercentile(m, 80, 1) - np.nanpercentile(m, 20, 1)) / 1.68
    return dict(top=np.nanmedian(tops, 1), top_spread=spread(tops),
                bottom=np.nanmedian(bottoms, 1), bottom_spread=spread(bottoms))


def export(net, path, extents):
    g = lambda t: t.detach().cpu().numpy()
    half = lambda v: v.astype(np.float16)
    sd = lambda n: np.sqrt(g(n.running_var) + n.eps)
    # Fold the learned normalisation scale into the next layer.
    f1 = g(net.f1.weight) * g(net.n1.weight)[None]
    g1 = g(net.f1.bias) + g(net.f1.weight) @ g(net.n1.bias)
    h1 = g(net.h1.weight) * g(net.n2.weight)[None]
    k1 = g(net.h1.bias) + g(net.h1.weight) @ g(net.n2.bias)
    path.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(
        path, classes=np.array(CLASSES), **{k: half(v) for k, v in extents.items()},
        c1=half(g(net.c1.weight)), b1=half(g(net.c1.bias)), c2=half(g(net.c2.weight)), b2=half(g(net.c2.bias)),
        mu=g(net.n1.running_mean).astype(np.float32), sd=sd(net.n1).astype(np.float32),
        f1=half(f1.T), g1=half(g1), f2=half(g(net.f2.weight).T), g2=half(g(net.f2.bias)),
        cmu=g(net.n2.running_mean).astype(np.float32), csd=sd(net.n2).astype(np.float32),
        h1=half(h1.T), k1=half(k1), h2=half(g(net.h2.weight).T), k2=half(g(net.h2.bias)),
    )


def main():
    import torch

    p = argparse.ArgumentParser()
    p.add_argument("--fonts", required=True)
    p.add_argument("--catalog", default=Path(__file__).with_name("fonts.json"))
    p.add_argument("--nist")
    p.add_argument("--words", type=int, default=160_000)
    p.add_argument("--epochs", type=int, default=12)
    p.add_argument("--all-fonts", action="store_true", help="final fit: train on held-out fonts too")
    p.add_argument("--out", type=Path, default=L._MODEL)
    a = p.parse_args()
    fonts = json.loads(Path(a.catalog).read_text())
    kept = [f for f in fonts if held_out(f["font"])]
    train_fonts = fonts if a.all_fonts else [f for f in fonts if not held_out(f["font"])]
    t = time.time()
    train = make_words(train_fonts, a.fonts, a.nist, a.words, 1000)
    test = make_words(kept, a.fonts, a.nist, 5000, 9_000_000)
    print(f"{len(train)} training words from {len(train_fonts)} fonts, {len(test)} test words from {len(kept)} unseen fonts, {time.time() - t:.0f}s", flush=True)

    device = "mps" if torch.backends.mps.is_available() else "cpu"
    torch.manual_seed(5)
    net, rng, nrng = build(torch).to(device), random.Random(5), np.random.default_rng(5)
    size = 64
    steps = a.epochs * (len(train) // size)
    opt = torch.optim.AdamW(net.parameters(), 2e-3, weight_decay=2e-4)
    sched = torch.optim.lr_scheduler.OneCycleLR(opt, 4e-3, total_steps=steps, pct_start=0.12)
    ce, bce = torch.nn.CrossEntropyLoss(label_smoothing=0.04), torch.nn.BCEWithLogitsLoss()
    put = lambda *v: [torch.from_numpy(x).to(device) for x in v]
    for epoch in range(a.epochs):
        net.train(); t = time.time(); seen = 0.0
        for k, batch in enumerate(batches(train, size, rng)):
            strip, pa, pb, y, cx, cy = put(*assemble(batch, nrng))
            letters, cuts = net(strip, pa, pb, cx)
            loss = ce(letters, y) + 0.6 * bce(cuts, cy)
            opt.zero_grad(); loss.backward()
            torch.nn.utils.clip_grad_norm_(net.parameters(), 2.0)
            opt.step(); sched.step()
            if k % 50 == 0:
                seen = 0.9 * seen + 0.1 * float(loss.detach()) if seen else float(loss.detach())
        net.eval(); hits = np.zeros(4); cut_hits = np.zeros(2)
        with torch.no_grad():
            for batch in batches(test, size, rng, shuffle=False):
                strip, pa, pb, y, cx, cy = put(*assemble(batch, np.random.default_rng(1)))
                letters, cuts = net(strip, pa, pb, cx)
                got, junk = letters.argmax(1), y == len(CLASSES)
                hits += [float((got == y)[~junk].sum()), float((~junk).sum()), float((got == y)[junk].sum()), float(junk.sum())]
                cut_hits += [float(((cuts > 0) == (cy > 0.5)).sum()), len(cy)]
        print(f"epoch {epoch + 1:2d}  loss {seen:.3f}  unseen fonts: letters {hits[0] / hits[1]:.3f}  junk {hits[2] / hits[3]:.3f}  splits {cut_hits[0] / cut_hits[1]:.3f}  {time.time() - t:.0f}s", flush=True)
    export(net.cpu(), a.out, letter_extents(fonts, a.fonts))
    print(f"wrote {a.out} ({a.out.stat().st_size / 1024:.0f} KB)")


if __name__ == "__main__":
    main()
