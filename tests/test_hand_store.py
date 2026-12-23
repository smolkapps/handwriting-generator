"""A hand is stored safely: changes are atomic, limits hold, imports are distrusted."""

from __future__ import annotations

import io
import json
import os
import threading
import zipfile

import numpy as np
import pytest
from PIL import Image

from handwriting_generator.errors import HandwritingError, LimitReached, NotFound
from handwriting_generator.hand import Hand, HandStore, Limits, NewWord


def word(text="ab", status="ok"):
    ink = np.zeros((60, 40 * len(text)), np.uint8)
    ink[20:40, 4:-4] = 255
    n = len(text)
    return NewWord(
        text=text, ink=ink, baseline=40, x_height=20, slant=0.1, pen=0.1,
        cuts=[40.0 * i for i in range(n + 1)], joins=[[0.3, 0.1, 0.2]] * (n - 1),
        scores=[0.9] * n, score=0.9, status=status,
    )


def test_words_survive_reopening_and_drive_coverage(tmp_path):
    hand = HandStore(tmp_path).create("My cursive", style="cursive", side="left")
    hand.add_words("screen", [word("cab"), word("dim", status="review")])

    again = HandStore(tmp_path).open("my-cursive")
    assert (again.name, again.style, again.side) == ("My cursive", "cursive", "left")
    assert [w.text for w in again.words] == ["cab", "dim"]
    assert again.ink(again.words[0]).max() == 255
    counts = again.coverage()
    assert counts["c"] == 1
    assert counts["d"] == 0, "a word waiting for review must not count as learned"
    assert again.summary()["needs_review"] == 1


def test_undoing_a_page_removes_its_words_and_ink_only(tmp_path):
    hand = HandStore(tmp_path).create("me")
    first = hand.add_words("photo", [word("ab"), word("cd")])
    kept = hand.add_words("screen", [word("ef")])
    assert hand.remove_source(first[0].source) == 2
    assert [w.id for w in hand.words] == [kept[0].id]
    assert [p.stem for p in (hand.path / "ink").iterdir()] == [kept[0].id]
    assert len(hand.sources) == 1


@pytest.mark.parametrize("bad", ["../other", "..", "", ".hidden", "a/b", "a\\b", "x" * 80, None, "missing"])
def test_only_names_inside_the_store_resolve(tmp_path, bad):
    other = HandStore(tmp_path / "other").create("other")
    assert other.path.is_dir()
    with pytest.raises(NotFound):
        HandStore(tmp_path / "mine").open(bad)


def test_limits_stop_growth_without_leaving_files_behind(tmp_path):
    store = HandStore(tmp_path, Limits(hands=1, words_per_hand=2))
    hand = store.create("one")
    with pytest.raises(LimitReached):
        store.create("two")
    hand.add_words("screen", [word(), word()])
    with pytest.raises(LimitReached):
        hand.add_words("screen", [word()])
    assert len(list((hand.path / "ink").iterdir())) == 2


def test_concurrent_writers_never_lose_words(tmp_path):
    """Two devices adding to one hand at once is normal; both must be kept."""
    HandStore(tmp_path).create("shared")

    def add():
        for _ in range(8):
            HandStore(tmp_path).open("shared").add_words("screen", [word()])

    threads = [threading.Thread(target=add) for _ in range(4)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert len(HandStore(tmp_path).open("shared").words) == 32


def test_a_failed_save_keeps_the_old_hand(tmp_path, monkeypatch):
    hand = HandStore(tmp_path).create("safe")
    hand.add_words("screen", [word("ab")])
    monkeypatch.setattr("handwriting_generator.hand.os.replace", lambda *a: (_ for _ in ()).throw(OSError("disk full")))
    with pytest.raises(OSError):
        hand.add_words("screen", [word("cd")])
    monkeypatch.undo()
    again = HandStore(tmp_path).open("safe")
    assert [w.text for w in again.words] == ["ab"]
    assert len(list((again.path / "ink").iterdir())) == 1
    assert not list(again.path.glob(".*.tmp"))


def test_export_then_import_is_lossless(tmp_path):
    hand = HandStore(tmp_path / "a").create("Dana", writer="Dana", style="mixed")
    hand.add_words("photo", [word("cab"), word("dim")])
    copy = HandStore(tmp_path / "b").import_hand(hand.export())
    assert (copy.name, copy.writer, copy.style) == ("Dana", "Dana", "mixed")
    assert [w.text for w in copy.words] == ["cab", "dim"]
    assert np.array_equal(copy.ink(copy.words[0]), hand.ink(hand.words[0]))


def _zip(files):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, data in files.items():
            zf.writestr(name, data)
    return buf.getvalue()


def _png(size=(10, 10)):
    buf = io.BytesIO()
    Image.new("L", size, 200).save(buf, format="PNG")
    return buf.getvalue()


GOOD = {"id": "abcd12", "text": "a", "ink": "ink/abcd12.png", "w": 10, "h": 10, "baseline": 8,
        "x_height": 6, "cuts": [0, 10]}


@pytest.mark.parametrize("files", [
    {"nothing.txt": b"hi"},
    {"hand.json": b"not json"},
    {"hand.json": json.dumps({"words": "no"}).encode()},
    {"hand.json": json.dumps({"words": [{**GOOD, "ink": "../../evil.png"}]}).encode(), "../../evil.png": _png()},
    {"hand.json": json.dumps({"words": [GOOD]}).encode()},
    {"hand.json": json.dumps({"words": [GOOD]}).encode(), "ink/abcd12.png": b"not a png"},
    {"hand.json": json.dumps({"words": [{**GOOD, "cuts": [9, 1]}]}).encode(), "ink/abcd12.png": _png()},
    {"hand.json": json.dumps({"words": [{**GOOD, "x_height": 0}]}).encode(), "ink/abcd12.png": _png()},
    {"hand.json": json.dumps({"format": 99, "words": []}).encode()},
], ids=["no-manifest", "bad-json", "bad-words", "path-escape", "missing-ink", "fake-ink", "bad-cuts", "bad-size", "newer"])
def test_hostile_imports_are_refused_and_leave_nothing(tmp_path, files):
    store = HandStore(tmp_path / "store")
    with pytest.raises(HandwritingError):
        store.import_hand(_zip(files))
    assert store.ids() == []
    assert not (tmp_path / "evil.png").exists()


def test_import_refuses_more_than_the_account_may_hold(tmp_path):
    big = HandStore(tmp_path / "a").create("big")
    big.add_words("photo", [word() for _ in range(5)])
    with pytest.raises(LimitReached):
        HandStore(tmp_path / "b", Limits(words_per_hand=3)).import_hand(big.export())


def test_an_import_cut_short_leaves_nothing_in_the_list(tmp_path, monkeypatch):
    hand = HandStore(tmp_path / "a").create("Dana")
    hand.add_words("photo", [word("cab"), word("dim")])
    data, store = hand.export(), HandStore(tmp_path / "b")
    monkeypatch.setattr("handwriting_generator.hand._encode_ink", lambda ink: (_ for _ in ()).throw(KeyboardInterrupt))
    with pytest.raises(KeyboardInterrupt):
        store.import_hand(data)
    monkeypatch.undo()
    assert store.ids() == [] and store.all() == []
    assert [h.id for h in (store.import_hand(data), store.import_hand(data))] == ["dana", "dana-2"]
    assert not [p for p in store.hands_dir.iterdir() if p.name.startswith(".")]


def test_ink_orphaned_by_a_killed_save_is_cleared_later(tmp_path):
    hand = HandStore(tmp_path).create("me")
    hand.add_words("screen", [word("ab")])
    old, fresh = (hand.path / "ink" / f"{n}.png" for n in ("deadbeef0000", "deadbeef0001"))
    for f in (old, fresh):
        f.write_bytes(b"left behind")
    os.utime(old, (1, 1))
    hand.add_words("screen", [word("cd")])
    assert not old.exists()
    assert fresh.exists(), "it could belong to a save that is still running"
    assert len([p for p in (hand.path / "ink").iterdir()]) == 3


def test_a_session_of_words_is_one_thing_to_undo(tmp_path):
    hand = HandStore(tmp_path).create("me")
    first = hand.add_words("screen", [word("ab")])[0]
    more = hand.add_words("screen", [word("cd")], source=first.source)[0]
    photo = hand.add_words("photo", [word("ef")], source=first.source)[0]
    assert more.source == first.source and hand.sources[first.source]["words"] == 2
    assert photo.source != first.source, "a photo is never part of a writing session"
    assert hand.remove_source(first.source) == 2


def test_old_letter_packs_still_open(tmp_path):
    """Packs made by 0.1 to 0.3 were loose letter tiles; they stay usable."""
    folder = tmp_path / "hands" / "old"
    folder.mkdir(parents=True)
    Image.new("L", (30, 50), 255).save(folder / "g97_0.png")
    Image.new("L", (90, 50), 255).save(folder / "lig_116_104_0.png")
    rec = {"file": "g97_0.png", "w": 30, "h": 50, "baseline_off": 50, "advance": 50}
    (folder / "hand.json").write_text(json.dumps({
        "version": 2, "name": "old", "cap_px": 96, "glyphs": {"a": [rec], "th": [{**rec, "file": "lig_116_104_0.png"}]},
    }))
    hand = Hand.load("old", home=tmp_path)
    assert [w.text for w in hand.words] == ["a"]
    assert hand.words[0].x_height == 50
    assert hand.ink(hand.words[0]).shape == (50, 30)
    hand.add_words("screen", [word("cd")])
    assert [w.text for w in Hand.load("old", home=tmp_path).words] == ["a", "cd"]


def test_what_a_stopped_import_left_behind_is_cleared_away(tmp_path):
    """A worker killed for taking too long can't tidy up, and the leftovers count as storage."""
    import os
    import time

    store = HandStore(tmp_path)
    store.create("Keep me")
    for name, age in ((".importing-aaaa", 7200), (".deleting-old-bbbb", 7200), (".importing-now", 5)):
        folder = store.hands_dir / name
        folder.mkdir()
        (folder / "hand.json").write_text("{}")
        os.utime(folder, (time.time() - age,) * 2)
    store.sweep()
    assert sorted(p.name for p in store.hands_dir.iterdir()) == [".importing-now", "keep-me"]
    HandStore(tmp_path / "nobody-yet").sweep()


def test_a_letter_nobody_could_recognise_does_not_count_until_there_are_three():
    """The only "j" on a page was half a stroke that looked like nothing, and every new "j" was made from it."""
    from handwriting_generator.hand import trusted

    assert trusted([0.009]) == [False]
    assert trusted([0.6, 0.009]) == [True, False]
    assert trusted([0.01, 0.009, 0.015]) == [True] * 3, "perhaps that's how they write it"


def test_coverage_leaves_out_what_could_not_be_recognised(tmp_path):
    hand = HandStore(tmp_path).create("One j")
    [added] = hand.add_words("photo", [word("ja")])
    assert hand.coverage()["j"] == 1
    added.scores = [0.009, 0.8]
    hand.replace_word(added)
    assert (hand.coverage()["j"], hand.coverage()["a"]) == (0, 1)
    assert "j" in hand.summary()["missing"], "so it's asked for again"
    added.scores = []  # what a person has confirmed
    hand.replace_word(added)
    assert hand.coverage()["j"] == 1
