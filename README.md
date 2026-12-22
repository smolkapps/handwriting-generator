# handwriting-generator

Capture **your real handwriting** (from a 2-minute 1-page natural word sheet, photos of your existing handwritten notes, or a character grid) and render any text into natural handwritten **PNGs** or print-ready **300-DPI multi-page PDFs** (US Letter, A4, 4×6 postcards, 5×7 greeting cards, or transparent overlays).

Includes a built-in **Handwriting Studio** web UI (`handwrite studio`), biomechanical **neighbor coarticulation** (so repeated letters like the `a`s in `"banana"` or `o`s in `"good book"` never look rubber-stamped), **connected multi-letter ligatures** (`th`, `ing`, `oo`, `ll`, `ch`, `er`, etc.), and **autocorrelated wrist baseline drift** — all running **100% offline** with only `Pillow` and `NumPy`.

See [`NOTES.md`](NOTES.md) for project lineage, repository consolidation, and architectural details.

## Install

```bash
pip install .
# or, for development with tests:
pip install -e ".[test]"
```

## Quick Start: Local Web Studio (Desktop + iPhone Camera)

```bash
handwrite studio --open
# Or expose on your LAN / Tailscale IP to snap handwriting photos straight from iPhone Safari:
handwrite studio --host 0.0.0.0 --port 8765
```

From the Web Studio you can:
1. **Write & Export** live previews to PNG or 300-DPI print PDFs (`4×6 Postcard`, `5×7 Greeting Card`, `US Letter`, `A4`, `Warm Blank`, `Cream Card`, `Lined`, or `Transparent`).
2. **Capture Handwriting** either by uploading photos of existing handwritten notes (with 1-click OCR transcript prefill + review) or downloading the 1-page **Two-Minute Natural Word Sheet**.
3. **Inspect & Curate** every captured letter and connected letter-pair in your hand pack, removing any smudged crop in one click.

## Three Ways to Capture Your Own Handwriting

### Option A: Two-Minute Natural Word Sheet (Recommended)

Instead of writing stiff isolated characters inside 250 tiny boxes, print one page of short natural words on ruled lines covering every `a–z` across multiple neighbor contexts, every `A–Z` capital, top connected English pairs (`th`, `ing`, `oo`, `ll`, `ch`, `sh`, `wh`, `qu`, `er`, `ed`), and all digits/punctuation:

```bash
handwrite template --mode passage -o word-sheet.pdf
# Print & write naturally in dark pen, photograph or scan flat, then:
handwrite ingest -t filled-word-sheet.jpg --name me
```

*(The top-center fiducial mark lets `ingest` detect `--mode passage` vs. `--mode grid` automatically, and corner registration marks perspective-correct skewed phone photos.)*

### Option B: Directly From Photos/Scans of Existing Handwritten Notes

Already have handwritten notes on blank or lined notebook paper? Extract a hand pack directly — automatic background shadow normalization and horizontal notebook rule removal are built in:

```bash
# Most accurate (100% offline pure Python + NumPy): provide a transcript
handwrite ingest-photo -p page1.jpg --transcript-file page1.txt --name me

# Or omit --transcript to auto-detect words via macOS Apple Vision / Tesseract:
handwrite ingest-photo -p page1.jpg --name me

# Keep enriching your hand pack over time with more pages:
handwrite ingest-photo -p page2.jpg --transcript-file page2.txt --name me --merge
```

### Option C: Classic Character + Ligature Grid

```bash
handwrite template --mode grid --samples 2 --ligatures default -o grid.pdf
handwrite ingest -t filled-grid.jpg --samples 2 --ligatures default --name me
```

## CLI Rendering Examples

Two equivalent entry points are installed: `handwriting-generator` and `handwrite`.

```bash
# Render a 4x6 cream greeting/postcard PDF at 300 DPI in your own handwriting
handwrite $'Dear Sam,\nThanks again for dinner!\n\nBest,\nAlex' \
  --hand me --paper cream --page card-4x6 -o card.pdf

# Multi-page 300-DPI US Letter lined notebook PDF from a text file
handwrite --input letter.txt --hand me --page letter --paper lined -o letter.pdf

# Quick PNG using the bundled handwriting font
handwrite "Meeting notes" --paper lined --jitter 1.2 --seed 42 -o notes.png

# Transparent ink overlay (for stamping onto existing PDFs/forms)
handwrite "Approved — M.S." --hand me --paper none --color "#1a1a8a" -o stamp.png
```

### Render Flags

| Flag | Default | Meaning |
|------|---------|---------|
| `TEXT` (positional) | — | Text to render (omit when using `--input`). |
| `--input`, `-i` | — | Read text from a file (`-` = stdin). |
| `--output`, `-o` | `handwriting.png` | Output `.png` or multi-page 300-DPI `.pdf`. |
| `--hand` | — | Render in **your** captured handwriting (pack name or directory). |
| `--font` | bundled *Shadows Into Light* | Fallback `.ttf`/`.otf` font for uncaptured characters. |
| `--page` | `auto` | `auto`, `letter`, `a4`, `card-4x6`, `card-5x7`, or `note` (300 DPI). |
| `--paper` | `blank` | `blank`, `cream`, `lined`, or `none` (transparent). |
| `--size` | `48` | Font size in points. |
| `--color` | `#1a1a8a` | Ink color (`#hex`, name, or `rgb(...)`). |
| `--width` | `1000` | Word-wrap column width in px (`0` disables wrapping in `auto` mode). |
| `--jitter` | `1.0` | Natural variation strength (`0` = neat & unseeded-deterministic). |
| `--coarticulation` | `1.0` | Neighbor-conditioned kerning, slant shear, and entry/exit pull. |
| `--no-ligatures` | off | Disable multi-character connected pairs from the HandPack. |
| `--line-spacing` | `1.0` | Line-height multiplier. |
| `--margin` | `40` | Padding around text in px (auto-scaled on print `--page` presets). |
| `--seed` | none | RNG seed; same text + seed + settings ⇒ byte-identical output. |

## How Natural Inter-Letter Variation Works

Real handwriting is not isolated stickers placed on a straight ruler:

1. **Connected multi-letter ligatures:** Common English combinations (`th`, `ing`, `oo`, `ll`, `ch`, `er`, `ed`, `the`, `and`, etc.) captured in your HandPack stamp intact via greedy longest-match tokenization.
2. **Factorized motor coarticulation:** Preceding exit topology (high exits `o, v, w, b, r`, overhangs `T, V, W, Y, F, P`, crossbars `t, x, f`, descenders `g, j, p, q, y`) and succeeding entry topology adjust pair kerning (`To`, `Wa`, `th`), vertical baseline pull, forward slant shear, and word-initial / word-final envelope dynamics.
3. **Context-scored + anti-repeat variant selection:** Glyphs extracted from words remember their `(prev, next, word_pos)` context, prefer matching transitions (e.g. `'t'` in `"myth"` vs. `"math"`), and enforce a hard anti-repeat rule so back-to-back identical letters never reuse the same bitmap.
4. **Single-pass elastic affine transform & AR(1) wrist motion:** Anisotropic x/y aspect micro-stretch, horizontal shear, and rotation execute in one bicubic pass around the true writing baseline origin, paired with pen-pressure alpha modulation and a smooth mean-reverting baseline drift wave across each line.

## Python Library

```python
from handwriting_generator import HandwritingRenderer, RenderConfig, render_text

# One-shot PNG or multi-page PDF
render_text("Hello, world!", "hello.png", hand_path="me", paper="cream", seed=7)
render_text("Long letter...", "letter.pdf", page="letter", paper="lined", seed=7)

# Reusable renderer
cfg = RenderConfig(hand_path="me", size=54, paper="cream", coarticulation=1.0, seed=1)
renderer = HandwritingRenderer(cfg)
pages = renderer.render_pages("Multi-page text...")
```

## Licensing

- **Code:** MIT ([`LICENSE`](LICENSE)).
- **Bundled fallback font:** *Shadows Into Light* by Kimberly Geswein, licensed under the **SIL Open Font License 1.1** ([`handwriting_generator/fonts/OFL.txt`](handwriting_generator/fonts/OFL.txt)).
