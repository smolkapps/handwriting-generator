"""Command line: ``handwrite``."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import List, Optional, Sequence

from . import __version__
from .errors import HandwritingError
from .hand import SIDES, STYLES, Hand, HandStore
from .render import PAGES, PAPERS, RenderOptions

_EXAMPLES = """\
start here:
  handwrite studio --open                 open the app in your browser

or from the terminal:
  handwrite hands new "My cursive" --style cursive
  handwrite passage my-cursive            shows a text to copy onto any paper
  handwrite learn my-cursive --photo page.jpg --text-file passage.txt
  handwrite "Dear Sam, thank you!" --hand my-cursive -o card.pdf
"""


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="handwrite",
        description="Learn someone's handwriting, print or cursive, and write new text in it.",
        epilog=_EXAMPLES,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = p.add_subparsers(dest="command", metavar="command", required=True)

    w = sub.add_parser("write", help="write text in a handwriting (the default command)")
    w.add_argument("text", nargs="?", help="what to write; or use --input")
    w.add_argument("-i", "--input", metavar="FILE", help="read the text from a file ('-' for stdin)")
    w.add_argument("-o", "--output", metavar="FILE", default="handwriting.png", help=".png or .pdf (default: %(default)s)")
    w.add_argument("--hand", metavar="NAME", help="which handwriting; leave out for the built-in font")
    w.add_argument("--page", choices=PAGES, help="default: auto for .png, letter for .pdf")
    w.add_argument("--paper", choices=PAPERS, default="plain")
    w.add_argument("--ink", "--color", dest="ink", default="#1b2a6b", metavar="COLOUR")
    w.add_argument("--size", type=float, default=1.0, help="1 is natural for the page (0.5 to 2.5)")
    w.add_argument("--variation", type=float, default=1.0, help="how much letters vary; 1 is as measured (0 to 2)")
    w.add_argument("--line-spacing", type=float, default=1.0)
    w.add_argument("--margin", type=float, default=1.0)
    w.add_argument("--seed", type=int, help="same seed and text give the same page")
    w.add_argument("--transparent", action="store_true", help="ink only, for placing on a form")
    w.set_defaults(run=_write)

    h = sub.add_parser("hands", help="list and manage handwritings")
    hs = h.add_subparsers(dest="action", metavar="action")
    h.set_defaults(run=_hands_list)
    n = hs.add_parser("new", help="start a new handwriting")
    n.add_argument("name")
    n.add_argument("--writer", default="", help="whose it is, if not yours")
    n.add_argument("--side", choices=[s for s in SIDES if s], default="", help="which hand holds the pen")
    n.add_argument("--style", choices=[s for s in STYLES if s], default="")
    n.set_defaults(run=_hands_new)
    for action, text in (("show", "what has been learned so far"), ("delete", "delete it for good")):
        a = hs.add_parser(action, help=text)
        a.add_argument("hand")
        if action == "delete":
            a.add_argument("--yes", action="store_true", help="don't ask")
        a.set_defaults(run=_hands_show if action == "show" else _hands_delete)
    e = hs.add_parser("export", help="save to a file you can move elsewhere")
    e.add_argument("hand")
    e.add_argument("-o", "--output", metavar="FILE")
    e.set_defaults(run=_hands_export)
    m = hs.add_parser("import", help="add a handwriting from an exported file")
    m.add_argument("file")
    m.add_argument("--name")
    m.set_defaults(run=_hands_import)

    l = sub.add_parser("learn", help="learn from photos or scans of writing")
    l.add_argument("hand", help="created if it doesn't exist yet")
    l.add_argument("--photo", action="append", default=[], metavar="FILE", help="a photo, scan or PDF; repeatable")
    l.add_argument("--text", action="append", default=[], help="exactly what the photo says")
    l.add_argument("--text-file", action="append", default=[], metavar="FILE")
    l.add_argument("--sheet", action="append", default=[], metavar="FILE", help="a filled-in sheet from 'handwrite sheet'")
    l.set_defaults(run=_learn)

    g = sub.add_parser("passage", help="show a text to copy by hand and photograph")
    g.add_argument("hand", nargs="?")
    g.set_defaults(run=_passage)

    s = sub.add_parser("sheet", help="make a ruled sheet to print and fill in")
    s.add_argument("-o", "--output", metavar="FILE", default="handwriting-sheet.pdf")
    s.add_argument("--style", choices=("print", "cursive"), default="print")
    s.set_defaults(run=_sheet)

    from .studio.cli import add_commands

    add_commands(sub)
    return p


def main(argv: Optional[Sequence[str]] = None) -> int:
    args_in: List[str] = list(sys.argv[1:] if argv is None else argv)
    parser = _parser()
    known = next(a for a in parser._actions if isinstance(a, argparse._SubParsersAction)).choices
    if args_in and args_in[0] not in known and args_in[0] not in ("-h", "--help", "--version"):
        args_in.insert(0, "write")
    args = parser.parse_args(args_in)
    try:
        return int(args.run(args) or 0)
    except HandwritingError as exc:
        print(f"handwrite: {exc}", file=sys.stderr)
        return 1
    except OSError as exc:
        print(f"handwrite: {exc.strerror or exc}: {exc.filename or ''}".rstrip(": "), file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130


def _write(a: argparse.Namespace) -> None:
    from .render import export_file, left_out

    if (a.text is None) == (a.input is None):
        raise HandwritingError("Give the text to write, or --input FILE (not both).")
    if a.input == "-":
        text = sys.stdin.read()
    else:
        text = a.text if a.input is None else Path(a.input).read_text(encoding="utf-8")
    out = Path(a.output)
    fmt = out.suffix.lower().lstrip(".")
    if fmt not in ("png", "pdf"):
        raise HandwritingError("Name the output file .png or .pdf.")
    options = RenderOptions(
        page=a.page or ("letter" if fmt == "pdf" else "auto"), paper=a.paper, ink=a.ink, size=a.size,
        variation=a.variation, line_spacing=a.line_spacing, margin=a.margin, seed=a.seed,
        transparent=a.transparent,
    )
    hand = Hand.load(a.hand) if a.hand else None
    data = export_file(hand, text, options, fmt)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(data)
    print(f"Wrote {out}")
    if lost := left_out(hand, text):
        print(f"Left out, because it can't be drawn: {' '.join(lost)}", file=sys.stderr)


def _hands_list(_a: argparse.Namespace) -> None:
    hands = HandStore().all()
    if not hands:
        print("No handwritings yet. Start one with: handwrite studio --open")
    for h in hands:
        s = h.summary()
        bits = [s["style"], f"{s['side']} hand" if s["side"] else "", f"by {s['writer']}" if s["writer"] else ""]
        print(f"{h.id:24s} {s['letters_learned']:2d}/{s['letters_total']} letters  {s['words']:4d} words  "
              f"{h.name}" + (f"  ({', '.join(b for b in bits if b)})" if any(bits) else ""))


def _hands_new(a: argparse.Namespace) -> None:
    h = HandStore().create(a.name, writer=a.writer, side=a.side, style=a.style)
    print(f"Created {h.id}. Add writing with: handwrite passage {h.id}")


def _hands_show(a: argparse.Namespace) -> None:
    from .style import traits

    h = Hand.load(a.hand)
    s, t = h.summary(), traits(h)
    print(f"{h.name}: {s['letters_learned']} of {s['letters_total']} letters learned from {s['words']} words")
    if s["needs_review"]:
        print(f"{s['needs_review']} words need a look in the studio")
    if s["missing"]:
        print(f"Not learned yet: {' '.join(s['missing'])}")
    if t:
        print(f"Joins {t['joined']:.0%} of letters, leans {t['slant_deg']:+.0f}°")


def _hands_delete(a: argparse.Namespace) -> None:
    h = Hand.load(a.hand)
    if not a.yes and input(f"Delete {h.name!r} and its {len(h.words)} words for good? [y/N] ").lower() != "y":
        raise HandwritingError("Nothing was deleted.")
    HandStore(h.path.parent.parent).delete(h.id)
    print(f"Deleted {h.id}")


def _hands_export(a: argparse.Namespace) -> None:
    h = Hand.load(a.hand)
    out = Path(a.output or f"{h.id}.zip")
    out.write_bytes(h.export())
    print(f"Wrote {out}")


def _hands_import(a: argparse.Namespace) -> None:
    h = HandStore().import_hand(Path(a.file).read_bytes(), name=a.name)
    print(f"Added {h.id} ({len(h.words)} words)")


def _learn(a: argparse.Namespace) -> None:
    from .learn import learn_photo, learn_sheet
    from .photo import read_text

    texts = list(a.text) + [Path(f).read_text(encoding="utf-8") for f in a.text_file]
    if not a.photo and not a.sheet:
        raise HandwritingError("Give at least one --photo or --sheet.")
    if texts and len(texts) != len(a.photo):
        raise HandwritingError("Give one --text or --text-file for each --photo, in the same order.")
    photos = [Path(f).read_bytes() for f in a.photo]
    sheets = [Path(f).read_bytes() for f in a.sheet]
    hand = HandStore().open_or_create(a.hand)
    for i, data in enumerate(photos):
        text = texts[i] if texts else read_text(data)
        if not text.strip():
            raise HandwritingError(f"Couldn't read {a.photo[i]}. Say what it says with --text or --text-file.")
        _print_report(a.photo[i], learn_photo(hand, data, text))
    for name, data in zip(a.sheet, sheets):
        _print_report(name, learn_sheet(hand, data))
    s = hand.summary()
    print(f"{hand.name}: {s['letters_learned']} of {s['letters_total']} letters learned")


def _print_report(name: str, report) -> None:
    ok = sum(w.status == "ok" for w in report.added)
    line = f"{name}: learned {ok} words"
    if len(report.added) > ok:
        line += f", {len(report.added) - ok} to check"
    if report.skipped:
        line += f", skipped {len(report.skipped)} ({', '.join(s['text'] for s in report.skipped[:6])})"
    print(line)


def _passage(a: argparse.Namespace) -> None:
    import tempfile

    from .prompts import passage

    if a.hand:
        print("\n".join(passage(Hand.load(a.hand))))
        return
    with tempfile.TemporaryDirectory() as td:
        print("\n".join(passage(HandStore(td).create("new"))))


def _sheet(a: argparse.Namespace) -> None:
    from .sheet import sheet_pdf

    Path(a.output).write_bytes(sheet_pdf(a.style))
    print(f"Wrote {a.output}. Print it, fill it in, then: handwrite learn NAME --sheet PHOTO")


def run() -> None:  # pragma: no cover
    raise SystemExit(main())
