# Papercuts

Small frictions met while working here, so they can be sanded down.

- `pytest -q` prints no summary, because `addopts` already has `-q`. Use `pytest -o addopts=""` to see the counts.
- The browser tests need the Playwright version that matches the browsers already installed, or it downloads new ones.
  If it can't find any they are skipped, and 200 skipped looks like a pass. `PLAYWRIGHT_BROWSERS_PATH`, set for some
  other tool, is enough to do that.
- The first call to Apple's text reader on a Mac takes 30 to 45 seconds, and again whenever that service restarts. Tests
  must not depend on it answering.
- Before NumPy 2.3, multiplying arrays that aren't in one block is six times slower. `letters.py` packs them first.
- WebKit reports a request cut off by leaving the page as "access control checks". The browser tests ignore it.
- Commands run with `tail` hide a failing exit code. Two commits here went in with one failing test because of that, and
  were fixed right after. Use `set -o pipefail`. A background job that ends in `echo` reports success the same way.
- Scoring recognised text with `difflib.SequenceMatcher` counts words in the wrong order as missing. It made Apple's
  reader look unable to read a page upside down, when it only returns the last line first.
- The 14 real pages are all full-width letters. They said nothing about lists, which were losing over a third of their
  words, or about two-word notes, some of which couldn't be read at all. Test on the shapes of page people will try first.
