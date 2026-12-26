# Notes for whoever works on this next

## What it's for

The first idea, from 2022, was sending handwritten postcards from a phone. This repository is the part that's hard:
taking in a person's real handwriting with little effort and writing any text in it, well enough to put in an envelope.
Printing and posting would be another program that calls this one.

"A person's handwriting" turned out to be the wrong unit. The same person prints, joins, and writes differently with each
hand, so the thing you teach and write with is a *hand*: one person, one way of writing. Everything is stored, chosen
and shared per hand.

## How it fits together

| Part | Files | Job |
| --- | --- | --- |
| Ink | `photo.py`, `ink.py` | A photo becomes clean ink, then straightened lines |
| Letters | `letters.py`, `model/` | How much does this stretch look like an "a"? Is this a place where one letter ends? |
| Matching | `align.py`, `learn.py` | Which stretch of ink is which letter of the text |
| Splitting | `split.py` | Whose ink is it, and how do neighbours join |
| Storage | `hand.py` | One folder per hand: `hand.json` and an image per word |
| Writing | `compose.py`, `render.py` | Choose pieces, join them, lay out the page, draw it |
| Studio | `studio/` | The web app: accounts, limits, workers, pages |

Lengths inside the engine are in x-heights (the height of an "x" is 1), so nothing depends on the size of a photo or a
page until it's drawn.

### Learning

Version 0.3 looked for gaps and thin places between letters. Joined writing doesn't have any that can be trusted, and it
learned none of the 21 test words from cursive while filing print letters under the wrong names. Its 65 tests passed,
because they counted letters instead of checking which letter each one was.

Now the text drives it. A small network scores every stretch of a line against every character, and dynamic programming
finds the cheapest way to divide the whole line so that it spells the text. An odd letter can't push the rest out of
step, because every letter after it pulls the splits back. The same search runs over a whole page, so it doesn't matter
where lines break, or whether the text covers only part of the page.

The words also settle which way up a photo is. A page is read as it came, and if little of it makes sense, read again
turned. The right way up scores ten to a hundred times higher. For suggesting the text, when there are no words to go by
yet, Apple's reader copes with any direction and says which way the writing runs.

Finding the lines comes before any of that and knows nothing about words. It works out how far apart they are from how
the ink repeats down the page, and lists are the hard case: most of their lines are short, so most of the page shows
only the long ones. Guessing too small a distance does no harm, while twice too large reads two lines as one and loses
both, so every choice there leans small.

The size of the writing and its baseline come from the letters themselves: a first guess, then a measurement from where
the recognised letters sit. The match score can't settle the size alone, because letters stay readable at half as big
again.

Splits only divide the body of a word. Loops, tails, dots and crossbars go whole to the letter they grow from, and a comma
is always its own speck of ink. Ink that no letter should have there, such as a loop from the line below, is dropped.

### Writing

New words are spliced from old ones, the way speech engines used to splice recordings. Every sample of every letter is a
candidate. Staying inside a word the person wrote is free, and leaving it costs more the worse the two strokes would
meet, measured by height, slope and thickness. Samples from a similar neighbourhood are cheaper, ones used a moment ago
cost more, and ones the network barely recognised are a last resort, since they are often the wrong stretch of ink.
Where two strokes meet at different heights, the second letter slides along the stroke, as a pen would.

This is also the answer to the original question about "t" in "math" and "myth". Nobody can write out every combination
of three letters, but they don't have to. A word brings its joins with it, and only the hops between words are invented.

## What was measured

Nothing here was used to tune or train on, except that the prices in `compose.py` were chosen with the 14 pages.

| | |
| --- | --- |
| 24 font families the network never saw, size and slant unknown | cursive 98.9% of letters placed right, print 100% |
| 163 real people writing on a tablet (BRUSH) | cursive 89% (10 people), mixed 93% (19), print 97% (134) |
| 14 real pages, 10 writers, 1865 to recent | 94% of 1,321 words found, 75% good enough to use without asking |
| 1,040 made-up notes and lists of 1 to 14 uneven lines, half of them in those people's hands or the built-in font | 99% of words found (it was 74% before lines were judged as described above) |
| Apple's reader on those pages, and on new text in the same hands | 68% and 74% of words |

The last row is the most useful one. It needs no opinion from this program, and it caught real faults: lines set too
close for people with tall loops, and commas filed as the end of the letter before. The new text is easier than the
letters (everyday words, clean paper), so 74% doesn't mean it writes better than they did. It means a reader loses
nothing to the splicing.

Learning a page takes 2 to 7 seconds on an M5 Max and about 10 on a 2018 desktop processor. A page preview takes 0.3
seconds, or 0.7 in a hand with 2,000 words, and 20,000 characters about 3.

## Decisions, and why

**Python, rather than Rust or Go.** Nearly all the time goes into NumPy, SciPy and Pillow, which are C already. The first
version was in Python too. Rewriting would have cost weeks and changed nothing a person could see. If it ever has to run
inside a browser or a phone app without a server, the network is small enough to port.

**A web page, rather than a phone app.** What a phone adds is its camera and its touch screen, and a web page has both.
`--lan` puts the studio on a phone in one scan. An app would earn its place if pressure and tilt from an Apple Pencil
turned out to matter, or for posting cards.

**No image generator.** Networks that draw handwriting from a few examples exist (One-DM, DiffusionPen). They need a GPU
and training data that can't be used commercially, and they draw something like the hand. Splicing reproduces the
person's own strokes, and every fault it makes can be found and corrected.

**One folder per account, SQLite for accounts only.** A store object can only name things inside its own folder, so there
is no query that could forget to filter by account.

## Tried and dropped

- Telling an upside-down page by whether its ink looks more like letters the other way up. Figures and capitals look as
  good both ways, so pages of phone numbers were turned over.
- Leaving out letters the network couldn't recognise. Three in four were good, most of them capitals, which are the
  letters people have fewest of. Now it asks about them.
- Tuning the network to each writer as they add pages. No gain, on fonts or on real people.
- Nudging each split to the thinnest nearby stroke. It carried some splits across a whole stem. The network's own answer
  is better.
- Keeping each word near where an even pace through the text would put it. That broke when the text covered only part of
  the page.

## Training data: what may be used

The network ships under this project's MIT license, so it may only learn from data that allows that. So far that's
rendered fonts under the Open Font License or Apache 2.0, and NIST Special Database 19 (by way of EMNIST), which is in the
public domain. `tools/font_catalog.py` and `tools/train_letters.py` rebuild it in about 15 minutes.

Most handwriting collections (BRUSH, IAM, CVL, RIMES) are for non-commercial research. BRUSH was used here to measure and
for nothing else. Nothing fitted to it can ship in this repository or in anything sold, and that includes a threshold
chosen because it scored better there.

## What would help most next

1. More kinds of writing for the network to learn from. It has seen 60 cursive fonts and no real cursive, which is why
   the gap between fonts (99%) and people (89%) is where it is. Pages that users agree to share, once corrected, would be
   the best source there is.
2. Loops where two lines cross. Each goes back to its own line now, but a crossing still costs one of them a piece.
3. The direction of a stroke where one letter meets the next. It's measured over a very short stretch, so it is often
   20 or 30 degrees out, and the occasional join bends. Longer stretches were steadier but picked up the letters.
4. Accented letters. The storage and the search don't mind them; the network and the prompts only know English.
5. Suggesting the text of a photo on Linux and Windows. A bigger recogniser would do, at a few hundred megabytes.
