# Claims for Handwriting 0.4.0

Every public sentence below must match the live product. Unproven lines stay off the page.

| Claim | Where | Source |
| --- | --- | --- |
| Learns print or cursive from a photo or from writing on a screen | Landing, README | README; studio paths On paper / Already written / On this screen |
| Learns from a printed practice sheet | Landing, README | Studio sheet path; reviewer fixture learned 79 words |
| Writes new text as PDF or PNG | Landing, README | Studio Download PDF / Download PNG; CLI `-o card.pdf` |
| Free; code and letter model MIT; font OFL | Landing, README, LICENSE | LICENSE names `letters.npz`; font OFL.txt |
| Needs Python 3.11 or newer, installed in a virtual environment | Landing, README, llms.txt | pyproject.toml `requires-python`; Homebrew and Ubuntu system pip refuse a global install |
| Tested on macOS and Ubuntu | Landing, README | WORKLOG checks; Ubuntu 24.04 unit tests |
| Default studio keeps writing on the computer that runs it | Landing, README, privacy | Local studio binds to loopback; data in `~/.handwriting-generator` |
| `--lan` sends phone writing to that computer; `handwrite serve` stores hands on the server | Landing, privacy | studio CLI `--lan`; `handwrite serve` |
| While the studio runs, a page photo is deleted after learning or after about an hour; on the next start, photos older than about an hour are removed; word pictures and typed text stay | Privacy, studio | `studio/photos.py`; sweep while the studio runs |
| Mac can guess photo text | Landing, README | `/api/me` `features.read_photos` true on this Mac |
| English alphabet, digits, common punctuation; some accents use the built-in font; other characters are omitted and named | Landing, README | `hand.CHARSET`; studio write notices |
| The 1893 sample uses only letters learned from that page | Landing, README | Evidence hand `home-1893-full`; render seed 1893; no borrowed letters |
| No hosted studio | Landing | Live URLs 404 on 2026-12-26 before this release |
| Page visits and Install/Share clicks are counted with Umami | Privacy | `site/index.html` Umami script and `data-umami-event` attributes |
| 0.4.0 install after activating a virtual environment | Landing, README | PyPI 0.4.0; clean Mac and Ubuntu venv installs verified 2026-12-26 |
| 94% of sampled words found; 75% good enough to use without review | README | NOTES.md |

Do not claim user counts, ratings, a hosted web app, Windows support, that every photo is read perfectly, that every character can be typed, or that leftover photos vanish while the studio is closed.
