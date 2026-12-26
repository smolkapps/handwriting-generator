# Worklog

## 2026-12-26: make it findable, gettable, and released

- **Goal:** a stranger can find Handwriting, get 0.4.0, understand it, and use it. Finish the unreleased 0.4.0 before anything new.
- **Worktree:** `/Volumes/Studio 10TB/Builds/monetize-handwriting` on branch `monetize/handwriting-20261225`. Main checkout left alone.
- **Public today, before this release:** GitHub `main` is 0.3.0. PyPI is 0.1.0, a font renderer that cannot learn a person's writing. No landing page, no hub card, 0 stars. `pip install handwriting-generator` installs 0.1.0.
- **0.4.0 first-run, local studio on this Mac:** create a handwriting, upload a page, correct the guessed text (`&` was read as `a`), learn 78 words and 62/62 letters, type a new sentence, download a PDF. The PDF is one US Letter page in that hand.
- **Money:** stay free. The package is already MIT on GitHub and PyPI. Handwriting stays on the owner's computer. Paid analogs (Calligraphr, Nofont) sell a hosted or app convenience this repo does not yet offer. A priced page with no hosted studio would be a dead button. Revisit if a public studio is hosted.
- **Not merged:** `i18n/20261225-global-localization` (`6d027e1`) belongs to the localization campaign and is based on an older 0.4.0 commit. Leave it.
- **Checks:** Ubuntu 24.04 unit tests 585 passed, 1 skipped. Chromium studio journeys 100 passed; WebKit skipped because that browser cannot launch on alienware. Landing page checked on desktop and a 390-wide phone. Share copies the page URL.
- **Independent claims review (GPT):** held publication. Public install still pointed at 0.1.0 / 0.3.0; LICENSE limited MIT to source; privacy and "type anything" copy overclaimed; README said 94% of words were found and learned.
- **Copy and license fixes:** LICENSE now covers `letters.npz`. Landing, README, privacy, and studio kept-text now scope local storage, photo cleanup, and supported characters. README benchmark now matches NOTES.md. The 1893 sample PNG was regenerated from the Commons page with a receipt in the evidence folder.
- **Rechecks after the copy fixes:** Ubuntu unit tests exited 0 with 1 skip. The kept-photo studio journey passed in Chromium. Landing and privacy pages checked on desktop and a 390-wide phone. Share falls back to showing the URL when the clipboard is blocked.
- **Independent claims recheck (Claude):** held `c64109e`. The 1893 sample used built-in `N` and `j` while the wording said every letter came from the page. Bare `pip install` fails on Homebrew and Ubuntu system Python. One accounts browser test still expected the old photo sentence. README images were relative, so PyPI would not show them.
- **Fixes after that recheck:** the 1893 sample now uses only letters learned from that page. Install copy uses a virtual environment. README images and links are absolute GitHub URLs. The accounts browser test matches the new photo sentence. Privacy now names Install and Share clicks, and leftover photos older than an hour are removed on the next start. Package classifiers name macOS and Linux.
- **Checks after those fixes:** Ubuntu unit tests 585 passed, 1 skipped. Chromium studio journeys 100 passed; WebKit skipped. Candidate wheel installed in a fresh venv on this Mac and on Ubuntu 24.04; Ubuntu studio `/api/me` returned local mode. Landing install steps wrap on a 375-wide screen.
- **Independent blocker recheck (GPT):** approved `882da3b` for publication once PyPI, GitHub `main`, and the landing page are updated. All four prior blockers were confirmed fixed.
- **Released 2026-12-26:** GitHub `main` is `c1adcf1`. Tag and release `v0.4.0`. PyPI shows 0.4.0. Landing live at `https://smolkapps.com/handwriting-generator/`. Clean venv installs on this Mac and Ubuntu 24.04 both ran `handwrite` 0.4.0; Mac studio `/api/me` reported local mode and photo reading. Upgrade from 0.1.0 worked. No hub card: the registration helper is stopped.
- **Money:** free-by-choice. No dedicated social channel (Gate 2 score 6 of 12).
- **Disk cleanup 2026-12-26:** `/private/tmp/hw-review` was the Claude claims-recheck copy. Nothing was using it. Unique evidence is in `/Volumes/Studio 10TB/Builds/monetize-handwriting-evidence/hw-review-20261226/`. The tmp folder was deleted. Later review copies stay on the 10 TB drive.
- **Next:** add a hub card after the registration helper is fixed. Physical phone, stylus, camera, and printer remain untested.

## 2026-12-25: one more look before 0.4.0 goes out

- **Goal:** put 0.4.0 on the main branch. About 340 lines had changed since the reviews below, so those were reviewed
  first.
- **Two findings would have stopped it.** Pages of figures or capitals that were the right way up got turned over, and
  confirming a word with a hyphen that nobody wrote made every later page with a hyphen fail. Both are fixed, and so are
  five smaller ones.
- **Fixing the first uncovered a bigger one.** Everything had been measured on full pages of a letter. Lists with uneven
  lines lost over a third of their words, because lines were read two at a time, and some two-word notes couldn't be read
  at all. On 1,040 made-up notes and lists that nothing was tuned on, 99% of words are found now and 74% were before.
- **Also:** it needs Python 3.11 now, because older releases of three libraries have known holes and the fixed Pillow
  needs it. `handwrite learn` uses one core instead of all of them, which is an eighth of the work and no slower.
- **Checks:** 585 tests pass on macOS with Python 3.13, with 3.11 and the oldest libraries allowed, and with 3.15 and the
  newest, and on Ubuntu 24.04 with 3.12. Each skips one that only the other system can run. 197 browser journeys pass in
  Chromium and WebKit, with 3 skipped.
- **Not checked:** real phones, tablets, pencils, cameras and printers; Windows; a public server behind HTTPS.
- **Next:** try it with a real pen and a real phone. Then decide where to host it, if anywhere. NOTES.md lists what would
  improve it most.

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
