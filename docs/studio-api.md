# Studio: structure and HTTP API

The studio is the web app around the handwriting engine. It runs in two modes from the same code.

| | `handwrite studio` | `handwrite serve` |
|---|---|---|
| For | One person on their own computer | Many people on a server |
| Accounts | One built-in local account, no sign-in on this computer | Email and password, each account fully separate |
| Data | `~/.handwriting-generator` (or `$HANDWRITING_HOME`) | `--data DIR` |
| Bound to | `127.0.0.1`. `--lan` also accepts phones on the same network, which must open a one-time link first | `--host`/`--port` behind an HTTPS proxy |

## Layers

```
browser (static ES modules, no build step)
   |  JSON + raw image bodies, same origin only
studio/app.py       routes, request checks, error mapping        (Starlette, uvicorn)
studio/api.py       what each route does, field checks
studio/accounts.py  accounts, sessions, invites, one-time links  (SQLite)
studio/photos.py    uploaded photos, for up to an hour
studio/guards.py    rate limits, caps on work in flight
studio/work.py      process pool with time limits for CPU work
studio/jobs.py      the engine calls that run in that pool
   |  plain function calls, picklable arguments
engine              hand.py  learn.py  photo.py  prompts.py  render.py
   |
files               <account root>/hands/<hand id>/{hand.json, ink/*.png}
                    <account root>/photos/<random id>
```

**Tenant isolation comes from the shape of the code, not from remembering a check.** Every request
resolves its account first and then gets `HandStore(account_root)`. A store can only open names inside
its own folder, so there is no hand id one account could send that reaches another account's data.
Another account's hand and a hand that never existed both return the same `404`.

SQLite holds only accounts, sessions, invites and one-time links. Handwriting lives in plain folders, so
the CLI and the local studio share the same hands, and backing up an account is copying a folder.

## Engine functions the studio calls

All raise `HandwritingError` (message is safe to show) for anything the user can fix.

```python
HandStore(root, limits).all() / .open(id) / .create(name, writer=, side=, style=) / .delete(id)
                       .import_hand(zip_bytes) / .usage_bytes()
Hand.summary() / .words_with(letter, status) / .word(id) / .ink(word) / .update_info(...)
    .remove_word(id) / .remove_source(id) / .export()

learn.learn_strokes(hand, words, source=None) -> LearnReport   # words as in POST .../strokes below
learn.learn_photo(hand, image, text, crop=None, turn=0) -> LearnReport
learn.learn_sheet(hand, image) -> LearnReport
learn.edit_word(hand, word_id, cuts=None, text=None) -> Word   # confirmed, unless new text doesn't fit the ink
LearnReport: added: list[Word], skipped: list[{"text", "reason"}]

photo.preview(image_bytes, max_side=1600) -> (jpeg_bytes, width, height)
photo.read_text(image_bytes, crop=None, turn=0) -> str   # "" when no reader is available
photo.can_read_text() -> bool

prompts.next_words(hand, count, skip=(), max_letters=12) -> list[str]
prompts.passage(hand) -> list[str]
sheet.sheet_pdf(style) -> bytes                          # printable ruled word sheet

style.traits(hand) -> dict                               # measured, see GET /api/hands/{id}
render.RenderOptions(...)                                # fields as in POST /api/render
render.preview_png(hand_or_none, text, options, page) -> (png_bytes, page_count)
render.export_file(hand_or_none, text, options, fmt, page) -> bytes
render.specimen_png(hand, text, height, ink) -> bytes    # one transparent line
render.letter_png(hand, word_id, index) -> bytes         # one letter lifted out of a word
```

## Rules for every request

- Errors: `{"error": {"code": "not_found", "message": "That handwriting doesn't exist."}}`. The message is
  written for the user. Unexpected failures are logged with an id and return a generic message.
- Anything that changes data needs the header `X-Studio: 1` and must come from the same origin, going by
  `Sec-Fetch-Site`, or by `Origin` when the browser doesn't send that. Both are automatic with `fetch`.
- The session cookie is `HttpOnly`, `SameSite=Lax`, and `Secure` when served over HTTPS.
- `401 signed_out` sends the browser to the sign-in screen. `429 slow_down` carries `Retry-After`.
- JSON bodies are capped at 6 MB (16 KB when signed out), image bodies at 30 MB, imported hands at 64 MB. Images
  over 60 megapixels are refused before decoding. Check sizes before sending: an oversized upload is cut off, and the
  connection may drop before the `413` arrives.
- JSON needs `Content-Type: application/json`. Photos and zips are sent raw with their own type, or
  `application/octet-stream` when the browser doesn't know it.
- Text to write or learn from is at most `limits.text_chars` characters and 40 pages. A strokes request has at most
  20 words, each with at most 400 strokes and 6000 points.
- Query limits: words `limit` 200, prompts `count` 50 and `skip` 4000 characters, specimen `text` 200 characters and
  `height` 16 to 400.
- Files in `studio/static/` are served from the root: `static/js/main.js` is `/js/main.js`.

| Status | Codes |
|---|---|
| 400 | `invalid`: a field is wrong, and the message says which |
| 401 | `signed_out`, `wrong_login` |
| 403 | `cross_origin`, `wrong_password`, `disabled`, `signup_closed`, `bad_invite`, `bad_link` |
| 404 | `not_found`: also for anything that belongs to another account |
| 405 | `not_allowed` |
| 408, 413, 415 | `too_slow`, `too_large`, `wrong_type`: about the body itself |
| 409 | `limit` (storage or count), `email_taken`, `phone_link_off` |
| 422 | `unreadable_image`, `too_slow` (stopped after its time limit), `too_big` (ran out of memory) |
| 429 | `slow_down`, with `Retry-After`: too many requests, or four long ones already running |
| 500 | `server`: our fault, the message has an id that is in the log |
| 503 | `busy`, with `Retry-After`; `reader_busy` when the Mac's own text reader failed |

## Who am I

`GET /api/me`

```json
{
  "mode": "local",
  "account": {"id": "local", "email": null, "name": ""},
  "signup": "invite",
  "features": {"read_photos": true, "phone_link": true},
  "limits": {"image_bytes": 31457280, "text_chars": 20000, "storage_bytes": 524288000, "storage_used": 1204224}
}
```

`mode` is `local` or `accounts`. `account` is `null` when signed out. `signup` is `open`, `invite` or `closed`.
`phone_link` is false when other devices can't reach this studio (local mode without `--lan`). In local mode, a browser on
the same computer is signed in without a session, but only under the name `localhost`, `127.0.0.1` or `[::1]` and not
through a tunnel or proxy. Everyone else gets `"account": null` until they open a one-time link.

## Accounts (only in `accounts` mode, except signing out and devices)

| Request | Body | Returns |
|---|---|---|
| `POST /api/session` | `{email, password}` | `/api/me` body, sets cookie. `401 wrong_login` |
| `DELETE /api/session` | | `204` |
| `POST /api/accounts` | `{email, password, name, invite}` | `201`, `/api/me` body, signed in |
| `PATCH /api/account` | `{name?, email?, new_password?, password}` | `/api/me` body. `password` is the current one, required for email and password changes. `403 wrong_password`. A new password signs out every other device |
| `DELETE /api/account` | `{password}` | `204`. Deletes every hand and session. `403 wrong_password` |
| `GET /api/account/devices` | | `{"devices": [{"id", "label", "current", "last_seen"}]}` |
| `DELETE /api/account/devices/{id}` | | `204` |
| `POST /api/password-reset` | `{token, new_password}` | `204` |

There is no admin screen. The person running the server uses `handwrite accounts invite|list|reset|disable|enable|delete`,
which prints one-time links. That keeps account administration off the network. The links open `/#/join/{token}` (send
the token as `invite`) and `/#/reset/{token}` (send it to `POST /api/password-reset`).

Passwords are 10 to 200 characters.

## Another device

`POST /api/link` with `{"hand": "my-cursive", "to": "screen"}` (both optional) returns
`{"url": "http://192.168.1.20:8765/link/…", "qr_svg": "<svg …>", "expires_in": 600}`. Opening the link once signs that
device in to the same account and opens `/#/hands/my-cursive/add/screen` (or the `paper` or `existing` tab, if `to` says
so), or `/` without a hand. Works in both modes. Without `--lan` it returns `409 phone_link_off`.

`GET /link/{token}` only shows a page, because chat apps fetch links to preview them. The page posts itself to the same
address, and that `POST` uses up the token. It is a plain form, so it is the one change that doesn't need `X-Studio`; it
still has to be same-origin. A device that is already signed in has to press the button.

## Hands

`HandSummary`:

```json
{
  "id": "my-cursive", "name": "My cursive", "writer": "", "side": "right", "style": "cursive",
  "words": 84, "needs_review": 3, "letters_learned": 51, "letters_total": 62, "missing": "QXZ47;",
  "revision": 12, "created": "2026-12-23T07:10:00.000+00:00", "updated": "2026-12-23T07:31:12.000+00:00"
}
```

`writer` is `""` for the account owner, otherwise the other person's name. `side` is `""`, `right` or `left`.
`style` is `""` (not stated), `print`, `cursive` or `mixed`. `missing` covers letters, digits and punctuation;
`letters_learned`/`letters_total` count only a-z, A-Z and 0-9. `revision` grows with every change and is never shared by
two hands, not even by a new one with a deleted one's name, so it is safe to cache under. It is a large number, below 2^53.

| Request | Body | Returns |
|---|---|---|
| `GET /api/hands` | | `{"hands": [HandSummary]}`, most recently changed first |
| `POST /api/hands` | `{name, writer?, side?, style?}` | `201 HandSummary` |
| `GET /api/hands/{id}` | | `HandDetail` |
| `PATCH /api/hands/{id}` | any of the create fields | `HandSummary` |
| `DELETE /api/hands/{id}` | | `204` |
| `GET /api/hands/{id}/export` | | `.zip` download |
| `POST /api/hands/import` | raw zip | `201 HandSummary` |
| `GET /api/hands/{id}/specimen.png?text=&height=&ink=&v=` | | One transparent line in this hand. When `v` is the current revision it caches forever |

`HandDetail` is a `HandSummary` plus:

```json
{
  "coverage": [{"char": "a", "count": 12, "word": "k3f9a2", "index": 3}],
  "traits": {"joined": 0.86, "slant_deg": 11.5, "x_height_ratio": 0.48, "pen": 0.10, "looks": "cursive"},
  "sources": [{"id": "9be1…", "kind": "screen", "label": "", "words": 34, "added": "…"}]
}
```

`coverage` lists every character in a fixed order; `word`/`index` point at a good example (absent when `count` is 0).
`traits` is `null` until there is enough writing. `kind` is `screen`, `photo`, `sheet` or `upgrade`.

## Words

`WordItem`:

```json
{
  "id": "k3f9a2", "text": "brown", "status": "ok", "reason": "", "score": 0.94, "source": "9be1…",
  "w": 412, "h": 190, "baseline": 131.5, "x_height": 44.0, "slant": 0.21,
  "cuts": [2.0, 83.5, 140.0, 231.0, 318.0, 409.0], "scores": [0.97, 0.91, 0.95, 0.9, 0.96]
}
```

Letter `i` lies between `cuts[i]` and `cuts[i+1]`. Each cut is a line that leans with the writing: at height `y` in the
image it sits at `x = cut + slant * (baseline - y)`. `status` is `ok` (used when writing) or `review` (not used until
someone confirms it).

| Request | Body | Returns |
|---|---|---|
| `GET /api/hands/{id}/words?status=&letter=&offset=0&limit=60` | | `{"words": [WordItem], "total": 84}`, words needing review first |
| `GET /api/hands/{id}/words/{word}/ink.png` | | Black ink on transparent, immutable |
| `GET /api/hands/{id}/words/{word}/letter/{index}.png?v=` | | One letter, black on transparent. Splits can move, so it only caches when `v` is the current revision |
| `PATCH /api/hands/{id}/words/{word}` | `{cuts?, text?}` or `{status: "ok"}` | `WordItem`, now confirmed. New `text` without `cuts` stays `review` if the ink doesn't look like it |
| `DELETE /api/hands/{id}/words/{word}` | | `204` |
| `DELETE /api/hands/{id}/sources/{source}` | | `{"removed": 34}` |

## Adding writing

| Request | Body | Returns |
|---|---|---|
| `GET /api/hands/{id}/prompts?count=8&max_letters=9&skip=quick+brown` | | `{"words": ["quick", …]}`, chosen to fill the biggest gaps. `skip` lists words to leave out, separated by spaces. `max_letters` keeps words short enough for a phone screen |
| `GET /api/hands/{id}/passage` | | `{"lines": ["…"]}`, a short text to copy onto any paper |
| `POST /api/hands/{id}/strokes` | see below | `LearnResult` |
| `POST /api/photos` | raw image or PDF | `{"id", "width", "height"}`, the size of its preview. Kept for one hour, or until it has been learned from. An 11th photo replaces the oldest |
| `GET /api/photos/{photo}/preview.jpg` | | Upright, at most 1600 px |
| `POST /api/photos/{photo}/text` | `{crop?, turn?}` | `{"text": "…"}` read from the photo, `""` if it can't |
| `POST /api/hands/{id}/learn` | `{photo, text, crop?, turn?}` or `{photo, sheet: true}` | `LearnResult` |
| `GET /api/sheet.pdf?style=print` | | Printable ruled sheet |

Strokes from the writing canvas, in CSS pixels, one entry per prompted word:

```json
{"words": [{
  "text": "brown", "baseline": 210, "x_height": 64, "pen": 3.2,
  "strokes": [[[102.5, 188.0, 0, 0.41], [103.1, 185.2, 8, 0.47]]]
}]}
```

`source` (optional, beside `words`) is the `source` of words saved earlier in the same session. It keeps them together, so one
`DELETE …/sources/{source}` undoes the session.

Each point is `[x, y, milliseconds, pressure]`, and a stroke can be a single point, such as the dot on an i. `pressure` is 0.5 for a mouse or finger.

`crop` is `[left, top, right, bottom]` as fractions of the upright photo after `turn`. `turn` is 0, 90, 180 or 270
degrees clockwise.

`LearnResult`:

```json
{
  "added": [WordItem], "skipped": [{"text": "vow", "reason": "The letters couldn't be told apart."}],
  "hand": HandSummary
}
```

When nothing could be added, the photo is kept so the text can be corrected and tried again.

## Writing

`POST /api/render` returns one page as PNG with `X-Page-Count`. `POST /api/export` takes the same body plus
`"format": "pdf" | "png"` and returns a download. A PNG is the page at `page_index`, or the whole text on
one tall page when `page` is `auto`.

```json
{
  "hand": "my-cursive", "text": "Dear Sam, …", "page_index": 0,
  "page": "letter", "paper": "plain", "ink": "#1b2a6b", "size": 1.0, "variation": 1.0,
  "line_spacing": 1.0, "margin": 1.0, "seed": 7, "transparent": false
}
```

`hand` may be `null` for the built-in font. `page` is `auto`, `letter`, `a4`, `a5`, `card-4x6` or `card-5x7`.
`paper` is `plain`, `lined`, `grid` or `cream`. `size` (0.5 to 2.5), `line_spacing` (0.7 to 2) and `margin` (0 to 2) are
multipliers around a natural default for the page. `variation` (0 to 2) scales the writer's own measured variability.
