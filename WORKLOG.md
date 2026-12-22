# Worklog

## 2026-12-22 — v0.3.0: Coarticulation Engine, Natural Passage & Photo Ingest, Print PDFs, and Web Studio

- **Goal:** Eliminate tedious single-box handwriting capture, implement authentic neighbor-conditioned letter coarticulation and connected multi-letter ligatures, support freeform handwriting photo ingestion and 300-DPI print PDFs, and ship a local interactive Web Studio.
- **Documentation & Architecture:**
  - Added [`NOTES.md`](NOTES.md) documenting project purpose, factorized coarticulation model, capture tiers, and stack architecture; consolidated historical notes in the local ideas index.
- **Engine & Product Upgrades (`v0.3.0`):**
  - `coarticulation.py`: 50+ common English digraphs/trigraphs/doubles, 6×6 topological exit/entry coarticulation model (optical pair kerning, vertical pull, slant shear, word-boundary envelope), and longest-match ligature tokenizer.
  - `jitter.py` & `render.py`: Autocorrelated AR(1) wrist baseline drift (`LineMotionState`), single-pass `Image.AFFINE` anisotropic scale + shear + rotation around exact baseline origin, 256-entry LUT pen-pressure modulation, `cream` stationery paper, 300-DPI physical page presets (`letter`, `a4`, `card-4x6`, `card-5x7`, `note`), and multi-page `.pdf` output.
  - `hand.py`: v2 context-aware `HandPack` (backward-compatible with v1) with transition scoring, strict anti-repeat tabu on consecutive repeated letters, connected ligature support, and sample deletion.
  - `template.py`, `segment.py`, `ingest.py`: Added 1-page `--mode passage` natural word worksheet covering full `a-z`, `A-Z`, `0-9`, punctuation, and connected pairs with top-center fiducial auto-detection and DP valley character/ligature extraction.
  - `photo_ingest.py`: Added `ingest-photo` for arbitrary shadowed/lined-notebook handwriting photos (separable O(W*H) background normalization, horizontal rule suppression, auto-deskew, Needleman-Wunsch proportional-width transcript alignment, DP valley cutting, and cached macOS Apple Vision / Linux Tesseract word-box OCR).
  - `web.py`: Added zero-dependency local `handwrite studio` HTTP UI (live preview, PNG/PDF export, phone camera photo upload + OCR transcript review, worksheet download, and HandPack glyph curation).
- **Verification & Benchmarks:**
  - `pytest`: **65 passed** (all 55 original tests + 10 new coarticulation, anti-repeat, ligature, passage, shadowed lined-photo, multi-page PDF, and live Web Studio HTTP API tests).
  - Timings: passage worksheet `26.1 ms`, card PNG `54.3 ms`, 2,100-char 4-page 300-DPI US Letter render `660.4 ms`.
- **Next Steps:**
  - Optional future extensions: tablet vector stroke capture client `(x, y, pressure, tilt, t)` or optional few-shot diffusion cursive backend (`One-DM` / `DiffPen`).

## 2026-10-16 — Studio CI migration

Goal: run CI on the local Mac Studio with a simple hosted rollback.
Changed only runner selection; original triggers, job names and test/build steps remain.
Same-repository revisions use the dedicated serial Studio runner; public fork PRs retain free hosted Ubuntu validation.
Set repository variable `STUDIO_CI_UBUNTU_LATEST` to the JSON string `"ubuntu-latest"` to restore hosted execution.
Structural YAML comparison passed. Actual migration run is queued for local validation; final receipts and controller instructions are in `smolkapps/new-app-publisher-agent/tools/studio-ci/`.
Next: inspect the actual CI result; retain existing failures separately from runtime setup failures.
