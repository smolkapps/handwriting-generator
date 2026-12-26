# Claims for Handwriting 0.4.0

Every public sentence below must match the live product. Unproven lines stay off the page.

| Claim | Where | Source |
| --- | --- | --- |
| Learns print or cursive from a photo or from writing on a screen | Landing, README | README; studio paths On paper / Already written / On this screen |
| Writes new text as PDF or PNG | Landing, README | Studio Download PDF / Download PNG; CLI `-o card.pdf` |
| Free, MIT | Landing | LICENSE; pyproject.toml |
| Needs Python 3.11 or newer | Landing, README | pyproject.toml `requires-python` |
| Tested on macOS and Ubuntu | Landing, README | WORKLOG 2026-12-25 checks |
| Everything stays on your computer | Landing, README | Local studio; data in `~/.handwriting-generator` |
| Photo deleted after learning or about an hour | Privacy, studio | Studio copy on the add-writing screen |
| Mac can guess photo text | Landing, README | `/api/me` `features.read_photos` true on this Mac |
| English alphabet, digits, common punctuation | Landing, README | README "How well it works" |
| No hosted studio | Landing | Live URLs 404 on 2026-12-26 before this release |
| 0.4.0 install command `pip install handwriting-generator` | Landing, README | True only after PyPI shows 0.4.0 |

Do not claim user counts, ratings, a hosted web app, Windows support, or that every photo is read perfectly.
