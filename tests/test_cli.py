"""The command line works from an empty computer to a finished page."""

from __future__ import annotations

import io

import pytest
from PIL import Image

from handwriting_generator import __version__
from handwriting_generator.cli import main

from . import pens


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("HANDWRITING_HOME", str(tmp_path / "home"))
    monkeypatch.chdir(tmp_path)
    return tmp_path


def run(capsys, *args):
    code = main(list(args))
    said = capsys.readouterr()
    return code, said.out, said.err


def test_from_nothing_to_a_letter_in_your_cursive(home, capsys):
    code, out, _ = run(capsys, "hands")
    assert code == 0 and "No handwritings yet" in out
    code, out, _ = run(capsys, "hands", "new", "My cursive", "--style", "cursive", "--side", "left")
    assert code == 0 and "my-cursive" in out
    code, passage, _ = run(capsys, "passage", "my-cursive")
    assert len(passage.splitlines()) >= 6

    (home / "page.png").write_bytes(pens.photo(pens.PANGRAMS))
    (home / "page.txt").write_text(" ".join(pens.PANGRAMS))
    code, out, err = run(capsys, "learn", "my-cursive", "--photo", "page.png", "--text-file", "page.txt")
    assert code == 0, err
    assert "learned 21 words" in out and "26 of 62 letters" in out

    code, out, _ = run(capsys, "hands", "show", "my-cursive")
    assert "26 of 62 letters" in out and "Joins 100% of letters" in out
    code, out, _ = run(capsys, "hands")
    assert "My cursive  (cursive, left hand)" in out

    code, out, _ = run(capsys, "write", "quiet evening", "--hand", "my-cursive", "-o", "out/note.png", "--seed", "4")
    assert code == 0 and Image.open(home / "out/note.png").width > 300
    code, _, _ = run(capsys, "Dear Sam,", "--hand", "my-cursive", "-o", "card.pdf", "--page", "card-4x6")
    assert code == 0 and (home / "card.pdf").read_bytes().startswith(b"%PDF")


def test_moving_a_hand_to_another_computer(home, capsys, monkeypatch):
    run(capsys, "hands", "new", "Dana", "--writer", "Dana")
    (home / "p.png").write_bytes(pens.photo(pens.PANGRAMS[:1], "print"))
    run(capsys, "learn", "dana", "--photo", "p.png", "--text", pens.PANGRAMS[0])
    assert run(capsys, "hands", "export", "dana", "-o", "dana.zip")[0] == 0
    monkeypatch.setenv("HANDWRITING_HOME", str(home / "other"))
    code, out, _ = run(capsys, "hands", "import", "dana.zip")
    assert code == 0 and "6 words" in out
    assert "by Dana" in run(capsys, "hands")[1]
    monkeypatch.setattr("builtins.input", lambda _: "n")
    assert run(capsys, "hands", "delete", "dana")[0] == 1
    assert run(capsys, "hands", "delete", "dana", "--yes")[0] == 0
    assert "No handwritings" in run(capsys, "hands")[1]


def test_text_from_a_file_or_stdin(home, capsys, monkeypatch):
    (home / "letter.txt").write_text("From a file")
    assert run(capsys, "--input", "letter.txt")[0] == 0  # "write" is the default command
    assert (home / "handwriting.png").exists()
    monkeypatch.setattr("sys.stdin", io.StringIO("From a pipe"))
    assert run(capsys, "write", "-i", "-", "-o", "p.pdf")[0] == 0


def test_what_cannot_be_drawn_is_mentioned(home, capsys):
    """The studio said so. Here a page of nothing but emoji came out blank without a word."""
    code, out, err = run(capsys, "\u05e9\u05dc\u05d5\u05dd Zo\u00eb \U0001f600", "-o", "x.png")
    assert code == 0 and "Wrote x.png" in out
    assert err.strip() == "Left out, because it can't be drawn: \u05e9 \u05dc \u05d5 \u05dd \U0001f600"
    assert run(capsys, "Dear Zo\u00eb \u2014 hi", "-o", "x.png")[2] == ""


def test_a_ruled_sheet(home, capsys):
    assert run(capsys, "sheet", "--style", "cursive", "-o", "s.pdf")[0] == 0
    assert (home / "s.pdf").read_bytes().startswith(b"%PDF")


@pytest.mark.parametrize("args,says", [
    (["write", "hi", "--hand", "nobody"], "no handwriting called 'nobody'"),
    (["write"], "Give the text"),
    (["write", "hi", "-o", "x.gif"], ".png or .pdf"),
    (["write", "hi", "--ink", "sparkly"], "isn't recognized"),
    (["write", "hi", "--size", "40"], "Size must be from 0.5 to 2.5"),
    (["learn", "me"], "at least one --photo"),
    (["learn", "me", "--photo", "missing.jpg", "--text", "a"], "No such file"),
    (["hands", "show", "../../etc"], "no handwriting called"),
    (["hands", "import", "cli.py"], "No such file"),
    (["accounts", "--data", "nowhere", "list"], "no studio in"),
])
def test_mistakes_get_one_plain_sentence(home, capsys, args, says):
    code, _, err = run(capsys, *args)
    assert code == 1 and says in err
    assert "Traceback" not in err and len(err.strip().splitlines()) == 1


def test_version(capsys):
    with pytest.raises(SystemExit):
        main(["--version"])
    assert __version__ in capsys.readouterr().out
