# Worklog

## 2026-12-25: Studio and website localization

- Goal: localize Studio, landing, support and privacy in 23 languages, including Arabic, Hebrew, Taiwan Traditional Chinese and Burmese, from the assigned `i18n/20261225-global-localization` worktree.
- Script audit: the letter model has 79 classes for A–Z, digits and a fixed punctuation set. Shadows Into Light covers additional Latin characters but has no Arabic, Hebrew, CJK or Burmese coverage. The Studio distinguishes UI language from handwriting support before input and during preview. Practice prompts, handwriting samples and API values retain their original language and format.
- Implementation: fixed locale registry, bundled catalogs, browser/query/cookie locale selection, logical RTL navigation, localized manifest, reciprocal canonical alternates, XML sitemap, support and privacy routes, privacy revision stamping and public JSON/text mirrors. A configured `--public-url` supplies the canonical origin and enables indexing. Existing Studio and API entry points are retained.
- Catalogs: 23 complete bundles with localized Studio messages, browser chrome, and landing, support and privacy copy. Translation used the approved Nebius endpoint with native-language briefs. Reviewed the script disclosures, data-handling copy and key controls across the locale set, with manual edits for regional terminology and complex-script copy. The shared revision hashes the English web policy and Studio privacy messages.
- Verified so far: `python tools/verify_localization.py`, 3 HTTP localization tests, English shell revalidation, packaged catalog and icon presence, opaque launcher-icon dimensions, and rendering probes for supported Latin letters versus Arabic, Hebrew, Chinese, Japanese, Korean, Cyrillic, Burmese, Thai and Devanagari inputs.
- Browser QA: Playwright 1.60.0 with Chromium revision 1223 and WebKit revision 2287. Exercised English, German, Taiwan Traditional Chinese, Arabic, Hebrew and Burmese through the landing page, Studio, PDF download and saved-draft language switch at 1366×900 and 390×844. Inspected representative light and dark screenshots, corrected Arabic reading order for the digit range, and replayed the affected locales. Existing English journeys also covered drawing, failed uploads, photo recovery, saving and deleting.
- Tests: the full `pytest` run on macOS recorded 790 passed, one failure, four platform-specific skips and one filesystem-sensitive deselection. Fixed the failing phone journey’s singular action label during that run. The focused rerun passed that journey and four RTL cases. The separately run APFS timestamp test passed. Across both runs and the APFS check, 792 distinct tests passed and four were skipped. The final wheel matched every Studio asset and catalog byte for byte. Production hosting and physical devices were outside this source-branch check.
- Scratch storage: used a disposable RAM volume mounted inside the assigned external scratch directory. During a volume-change attempt the device number was reused by a read-only simulator image, and macOS rejected the format request before it began. The succeeding RAM-volume operations verified the image identity, size and mount point. The timestamp-sensitive test used the external APFS volume.

## 2026-12-23: 0.4.0, joined writing, many handwritings, accounts

- **Goal:** learn a person's real handwriting, cursive included; keep several handwritings (print, cursive, left hand,
  other people); serve several people without mixing their things; be good enough to hand to someone.
- **Why a rewrite:** 0.3 learned none of 21 test words from cursive, and filed print letters under the wrong names while
  its 65 tests passed. It cut letters at gaps. The new engine lines the ink up with the text (see NOTES.md).
- **Built:** the letter network and its training tools; matching, splitting and splicing; one folder per handwriting with
  whole words in it; the practice sheet; the studio (`studio/`) with accounts, invitations, device links, limits, worker
  processes and a new web page; the command line; deployment files.
- **Reviewed by three separate reviewers after the first complete version:**
  - Security: no way found into another account. One slow request was fixed by the reviewer, and turns between accounts,
    storage counting and leftovers after it.
  - Engine: splits were being nudged across whole stems, text covering part of a page wasn't found, phone punctuation
    wasn't recognised, and more. All fixed.
  - Five simulated first-time users: what stopped or misled them on the pages was fixed. Of their 11 findings about the
    engine and server, 10 are fixed; words missed on pages with tangled lines are fewer but still there.
- **Checks on the final version:** 564 tests on macOS (one more is for Linux only) and 565 on Ubuntu 24.04. 197 browser
  journeys in Chromium and WebKit, from laptop to phone, 3 skipped. The built package installs into an empty environment,
  learns a page and serves the studio. `handwrite serve` under systemd with two people, one
  flooding it: the other's page still drew in half a second, and memory peaked at 1.2 GB. Accuracy is in NOTES.md.
- **Not checked:** real phones, tablets, pencils, cameras and printers; Windows; a public server behind HTTPS.
- **Next:** try it with a real pen and a real phone. Then decide where to host it, if anywhere. NOTES.md lists what would
  improve it most.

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
Structural YAML comparison passed. Actual migration run is queued for local validation; final receipts and controller instructions are kept with the private CI setup.
Next: inspect the actual CI result; retain existing failures separately from runtime setup failures.
