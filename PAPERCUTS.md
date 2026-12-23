# Papercuts

Small frictions met while working here, so they can be sanded down.

- `pytest -q` prints no summary, because `addopts` already has `-q`. Use `pytest -o addopts=""` to see the counts.
- The browser tests need the Playwright version that matches the browsers already installed, or it downloads new ones.
- The first call to Apple's text reader on a Mac takes 30 to 45 seconds, and again whenever that service restarts. Tests
  must not depend on it answering.
- Before NumPy 2.3, multiplying arrays that aren't in one block is six times slower. `letters.py` packs them first.
- WebKit reports a request cut off by leaving the page as "access control checks". The browser tests ignore it.
- Commands run with `tail` hide a failing exit code. Two commits here went in with one failing test because of that, and
  were fixed right after. Use `set -o pipefail`.
