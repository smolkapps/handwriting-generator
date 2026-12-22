# Architecture & Design Notes

## 1. Purpose of `handwriting-generator`

`handwriting-generator` is an **offline personal handwriting capture and synthesis engine**. Its core job is:

1. **Low-friction capture of a real person's handwriting** — either from a 1-page printable natural-word worksheet (`template --mode passage`, ~2 minutes of natural writing on ruled lines rather than hundreds of stiff single-character boxes) or directly from scans/photos of existing handwritten pages (`ingest-photo`).
2. **Authentic offline text-to-handwriting synthesis** — rendering arbitrary text into PNGs or print-ready 300-DPI multi-page PDFs (US Letter, A4, 4×6 postcards, 5×7 greeting cards, or transparent overlays) with realistic neighbor-conditioned letter variation, connected multi-letter ligatures, and smooth biomechanical baseline flow.
3. **Composable output** — usable interactively through the built-in local Web Studio (`handwrite studio`), from the CLI (`handwrite`), as a Python library, or upstream of physical card print-and-mail pipelines.

*(Consolidation of related private prototypes and historical idea notes is tracked in the local ideas index.)*

---

## 2. Biomechanical Coarticulation vs. Naive Trigram Lookup

Real human handwriting modifies each character depending on what precedes and succeeds it (for example, `'t'` in `"math"` vs. `"myth"`, or `'h'` in `"myth"` vs. `"mythical"`). However, modeling raw `(prev_char, char, next_char)` trigrams directly requires `26^3 = 17,576` lowercase combinations alone (`>200,000` with mixed case, digits, and punctuation) — impossible for a person to write manually and `<4%` covered by typical multi-page writing samples.

Instead, `handwriting_generator` factors coarticulation into four orthogonal layers:

1. **Intact Multi-Letter Ligatures (`COMMON_LIGATURES`):**
   High-frequency English digraphs, trigraphs, and double letters (`th`, `ch`, `sh`, `wh`, `ph`, `gh`, `ng`, `ck`, `ed`, `er`, `est`, `ing`, `qu`, `ou`, `ea`, `ai`, `ay`, `ee`, `oo`, `ow`, `aw`, `oi`, `oy`, `he`, `in`, `an`, `nd`, `to`, `st`, `ll`, `tt`, `ss`, `ff`, `the`, `and`) are captured as connected multi-letter strokes and matched greedily (longest-match first) during rendering.
2. **6 × 6 Topological Exit/Entry Motor Classes (`coarticulation.py`):**
   Every glyph exits in one of 6 classes (`OVERHANG` `TVWYFP`, `HIGH` `ovwbr`, `CROSS` `txf`, `DESCENDER` `gjpqy`, `STEM`, `BASE`) and enters in one of 6 classes (`ROUND` `acdegoq`, `ASCENDER` `bdfhklt`, `SMALL`, `DESCENDER`, `PUNCT`, `UPPER`). This drives:
   - **Contextual pair kerning** (tucking `To`, `Wa`, `Ya`, `th`, `fo`, and post-overhang punctuation).
   - **Vertical entry/exit pull** (e.g., short vowels riding slightly higher immediately after high-exit `o, v, w, b, r`, and subtle upward anticipation before ascenders).
   - **Word-boundary envelope dynamics** (firmer, slightly taller word starts; wider, lighter pen release at word ends).
3. **Context-Scored + Anti-Repeat Allograph Selection (`hand.py`):**
   Glyphs extracted from words record their captured `(prev, next, pos)` metadata. At render time, `HandPack.sample_contextual` scores variants against the target transition and enforces a hard anti-repeat rule so back-to-back occurrences of a character (`"book"`, `"letter"`, `"banana"`) never reuse the exact same bitmap when 2+ variants exist.
4. **Single-Pass Affine Elastic Deformation & AR(1) Wrist Drift (`jitter.py`, `render.py`):**
   Anisotropic `(scale_x, scale_y)`, horizontal italic shear, and micro-rotation are composed into a single `Image.AFFINE` matrix around the exact writing baseline origin (eliminating double-resampling blur), paired with a 256-entry alpha LUT for pen-pressure modulation and an AR(1) mean-reverting wrist drift wave along each line.

---

## 3. Capture & Stack Architecture

### Three Handwriting Capture Tiers
1. **Tier 1 — Natural Word Passage Worksheet (`template --mode passage` -> `ingest`):**
   One printed sheet with 4 corner registration marks, a top-center mode fiducial, 7 lines of short natural words covering all `a–z` in varied contexts, all `A–Z` capitals in natural word-initial motion, common connected pairs, and 2 compact rows of digits/symbols. Because each word sits in a known column along a ruled baseline, perspective rectification + DP vertical-valley cutting extract context-tagged letters and connected pairs with zero OCR recognition errors.
2. **Tier 2 — Freeform Photo Ingestion (`ingest-photo` / `photo_ingest.py`):**
   Accepts arbitrary photos of existing handwritten notes on blank or lined paper. Uses separable $O(W \cdot H)$ cumulative-sum box filtering to flatten shadows, suppresses horizontal notebook rules, auto-deskews, aligns transcript words via proportional-width Needleman-Wunsch dynamic programming (or auto-detects word boxes via macOS Apple Vision / Linux Tesseract), and cuts clean letter valleys while rejecting ambiguous mid-stroke cuts.
3. **Tier 3 — Future Optional Extensions:**
   - **iPad / Mobile Vector Stroke Capture (PencilKit):** Capturing live `(x, y, pressure, tilt, t)` trajectories gives exact stroke order and continuous spline ligature interpolation — the one mobile-native surface genuinely superior to mobile web camera upload.
   - **Few-Shot Generative Cursive Backend (`One-DM` / `DiffPen` / `VATr++`):** Optional PyTorch GPU/MPS plugin for synthesizing fully connected cursive words from 1–3 unaligned reference lines without character segmentation.

### Stack Trade-Offs
- **Python (`Pillow` + `NumPy`) for Core CV & Rendering:** Vectorized array operations render a single card in ~55 ms and a 4-page 300-DPI US Letter document in ~660 ms while keeping packaging zero-compile and preserving direct interoperability with OS OCR frameworks and PyTorch.
- **Built-in Local Web Studio (`web.py`):** Zero-dependency `http.server` UI supporting live preview, PNG/PDF export, direct phone-camera upload over LAN/VPN (`<input type="file" accept="image/*">`), OCR transcript review, and visual glyph curation — avoiding unnecessary native scanner app friction.
- **Backend / WASM Boundaries:** If wrapped behind a public multi-tenant fulfillment API (e.g., physical postcard mailing + payments), use a thin stateless Go service for HTTP/webhook orchestration; reserve Rust strictly for compiling a shared deterministic layout core to WebAssembly (`wasm32`) if zero-server browser-only rendering is required.
