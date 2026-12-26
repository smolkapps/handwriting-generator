# Handwriting generator

Teach it someone's handwriting, print or cursive, and it writes new text in that hand. It learns from a photo of a page
they've written, or from words written on a screen, and gives you a PDF to print or a PNG. When you run it on your own
computer, the writing stays there.

![Three lines of joined handwriting in faded ink on ruled paper: "delphia. I had often heard of Wannamakah's big store and wished to"](https://raw.githubusercontent.com/smolkapps/handwriting-generator/main/docs/images/letter-1893.jpg)

![New text in the same handwriting: "These words were made from that letter, by using its letters in a new order."](https://raw.githubusercontent.com/smolkapps/handwriting-generator/main/docs/images/new-text.png)

The first picture is part of a letter from 1893. The second is what this program wrote after learning from that page.
Every letter in that second picture came from the page.

## Try it

You need Python 3.11 or newer. Check with `python3 --version`. It's tested on macOS and Ubuntu. Open a terminal, then:

```sh
python3 -m venv ~/.venvs/handwriting
source ~/.venvs/handwriting/bin/activate
pip install --upgrade handwriting-generator
handwrite studio --open
```

A virtual environment keeps this install apart from the system Python. On Ubuntu, if creating it fails, install
`python3-venv` first. `--upgrade` matters if an older copy is already installed. To install from GitHub instead, use
`pip install git+https://github.com/smolkapps/handwriting-generator` after activating the environment.

That opens the studio in your browser. Start a handwriting, teach it, and write. Use `handwrite studio --lan` instead to
reach it from a phone or tablet on the same network: the studio shows a code to scan, which works once.

![The studio's writing screen: a letter typed on the left, and the same letter in joined handwriting on a page on the right](https://raw.githubusercontent.com/smolkapps/handwriting-generator/main/docs/images/studio-write.png)

## Teaching it a handwriting

A handwriting is one person writing one way, so your print, your cursive and your left hand are three of them, and a
friend's is a fourth. Keep as many as you like.

![A list of four handwritings, each with a few words written in it: Kate, Annie, Seth's left hand and Mary Louise](https://raw.githubusercontent.com/smolkapps/handwriting-generator/main/docs/images/studio-hands.png)

There are three ways to teach one, and you can mix them:

- **Photograph something already written.** A letter or a page of notes works. The program has to know what the page
  says, so you type the text or, on a Mac, correct the first guess it makes. Line breaks don't matter, and neither does
  which way up the photo is. With nothing to hand, copy the short text it offers, which has every letter and capital.
- **Write on the screen** with a finger, a stylus or a mouse. It asks for words that contain what it hasn't seen yet, and
  the first twenty cover every lowercase letter.
- **Print the practice sheet,** fill it in and photograph it. Nothing needs typing, because it knows what the sheet says.

It keeps whole words rather than separate letters, which is how it knows how you join them. When it isn't sure where one
letter ends and the next begins, it asks you to check the word before using it. More pages give it more versions of each
letter and more real joins to reuse, so the writing gets better as you add them.

## How well it works

| Measured on | Result |
| --- | --- |
| 134 people who print, writing on a tablet | 97% of letters matched to the right ink |
| 10 people who join their letters, writing on a tablet | 89% |
| 14 real pages by 10 people, from 1865 to a few years ago | 94% of words found; 75% good enough to use without review |
| Apple's text reader looking at those pages | reads 68% of the words |
| Apple's text reader looking at new, everyday text in the same handwritings | reads 74% of the words |

And where it falls short:

- It knows the English alphabet, digits and common punctuation. Accented letters come out in the built-in font, and what
  that font doesn't have, such as emoji and other alphabets, is left out. It tells you which.
- Letters it hasn't seen are borrowed from that font too. Ordinary writing rarely has every capital, so expect a few of
  those until you've added more.
- Where the loops of one line tangle with the next, it leaves out words it can't separate.
- It can only suggest what a photo says on a Mac. Elsewhere you type the text.

## From the terminal

```sh
handwrite hands new "My cursive" --style cursive
handwrite passage my-cursive                   # a text to copy onto any paper
handwrite learn my-cursive --photo page.jpg --text-file page.txt
handwrite "Dear Sam, thank you!" --hand my-cursive --page card-4x6 -o card.pdf
```

`handwrite --help` lists the rest. Handwritings live in `~/.handwriting-generator`, or wherever `HANDWRITING_HOME` points,
and `handwrite hands export` packs one into a file you can move to another computer.

## For several people

`handwrite serve` runs the same studio on a server, with an account for each person and nothing shared between them.
[docs/deploy.md](https://github.com/smolkapps/handwriting-generator/blob/main/docs/deploy.md) covers installing it, invitations, limits and backups.

## How it works

A small neural network, about a megabyte and running on the CPU, scores how much any stretch of ink looks like each
letter. The program then finds the way of dividing the whole line that fits the text best, the same trick speech
recognition uses to line up a transcript with a recording. To write a new word, it looks through everything you've
written for the pieces that need the fewest and smoothest joins, and it avoids a letter it used a moment ago so that
nothing looks stamped. [NOTES.md](https://github.com/smolkapps/handwriting-generator/blob/main/NOTES.md) has the reasoning and the measurements.

## Working on it

```sh
pip install -e ".[test]"
pytest
```

The browser journeys in `tests/e2e` also need Playwright, and are skipped without it. The web page talks to the engine
through the API in [docs/studio-api.md](https://github.com/smolkapps/handwriting-generator/blob/main/docs/studio-api.md).
`tools/` has what it takes to train the letter network again.

## Credits

The code and the letter network (`handwriting_generator/model/letters.npz`) are under the
[MIT license](https://github.com/smolkapps/handwriting-generator/blob/main/LICENSE). The
network learned from openly licensed fonts and from letters in NIST Special Database 19, which is in the public domain.
The built-in font is Shadows Into Light by Kimberly Geswein, under the
[SIL Open Font License](https://github.com/smolkapps/handwriting-generator/blob/main/handwriting_generator/fonts/OFL.txt).

The handwritings in the pictures come from letters in the public domain or with no known restrictions. The first is from
Kate V. Hunter to Alice Mary Longfellow, 26 December 1893, held by the National Park Service, Longfellow
House-Washington's Headquarters
([Wikimedia Commons](https://commons.wikimedia.org/wiki/File:Kate_V._Hunter_to_Alice_Mary_Longfellow,_26_December_1893_(6064e7e3-2416-4965-9cf6-02ba9bbacdca).jpg)).
Annie R. Dawson's and Mary Louise Williamson's are from the same collection. Seth Sutherland wrote his in 1865 for a
left-handed penmanship contest, now in the Library of Congress.
