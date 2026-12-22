"""Command-line interface for handwriting-generator.

Subcommands:
  * (default) / ``render`` — render text to a handwritten PNG or 300-DPI PDF.
  * ``template``           — generate a 1-page natural word sheet (``--mode passage``)
                             or classic character grid (``--mode grid``).
  * ``ingest``             — build/merge a HandPack from a filled worksheet scan.
  * ``ingest-photo``       — extract a HandPack directly from photos of your
                             existing handwriting (with transcript or auto-OCR).
  * ``studio``             — launch the local Web Studio (desktop & phone camera).
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import List, Optional, Sequence

from . import __version__
from .fonts import DEFAULT_FONT_NAME
from .paper import VALID_PAGE_PRESETS, VALID_PAPER_STYLES
from .render import HandwritingRenderer, RenderConfig


def _positive_int(value: str) -> int:
    ivalue = int(value)
    if ivalue <= 0:
        raise argparse.ArgumentTypeError(f"must be a positive integer, got {value!r}")
    return ivalue


def _nonneg_float(value: str) -> float:
    fvalue = float(value)
    if fvalue < 0:
        raise argparse.ArgumentTypeError(f"must be >= 0, got {value!r}")
    return fvalue


def _positive_float(value: str) -> float:
    fvalue = float(value)
    if fvalue <= 0:
        raise argparse.ArgumentTypeError(f"must be > 0, got {value!r}")
    return fvalue


class _Fmt(
    argparse.ArgumentDefaultsHelpFormatter, argparse.RawDescriptionHelpFormatter
):
    """Show argument defaults *and* keep the examples block literally."""


_EXAMPLES = """\
examples:
  # launch the local interactive Web Studio (desktop + iPhone camera upload)
  handwrite studio --open

  # capture YOUR handwriting in ~2 minutes via natural words (no tiny boxes):
  handwrite template --mode passage -o word-sheet.pdf
  handwrite ingest -t filled-sheet.jpg --name me
  handwrite "Dear Sam, thanks for dinner!" --hand me --paper cream --page card-4x6 -o card.pdf

  # OR extract your handwriting straight from photos of existing notes:
  handwrite ingest-photo -p notes1.jpg --transcript-file notes1.txt --name me

  # generic handwriting font -> PNG or 300-DPI multi-page US Letter PDF
  handwrite "Hello, world!" -o out.png
  handwrite --input letter.txt --page letter --paper lined -o letter.pdf

note: default ink is blue (#1a1a8a) by design; pass --color black for black.
      "template", "ingest", "ingest-photo", and "studio" are subcommands;
      to render those literal words use e.g.  handwrite render "template"
"""


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="handwriting-generator",
        description=(
            "Render text as a natural-looking handwriting PNG or 300-DPI PDF — "
            "using your own captured handwriting (with neighbor coarticulation, "
            "connected digraph ligatures, and anti-repeat variation) or a "
            "bundled handwriting font. Runs fully offline."
        ),
        epilog=_EXAMPLES,
        formatter_class=_Fmt,
    )

    src = parser.add_argument_group("input")
    src.add_argument(
        "text",
        nargs="?",
        help="The text to render. Omit when using --input.",
    )
    src.add_argument(
        "--input",
        "-i",
        metavar="FILE",
        help="Read text from FILE instead of the positional argument "
        "(use '-' for stdin).",
    )

    parser.add_argument(
        "--output",
        "-o",
        metavar="PATH",
        default="handwriting.png",
        help="Output path (.png or multi-page 300-DPI .pdf).",
    )

    style = parser.add_argument_group("style")
    style.add_argument(
        "--font",
        metavar="PATH",
        default=None,
        help=f"Path to a .ttf/.otf font. Default: bundled '{DEFAULT_FONT_NAME}' "
        "(SIL OFL).",
    )
    style.add_argument(
        "--hand",
        metavar="NAME|DIR",
        default=None,
        help="Render in YOUR captured handwriting: a hand pack made with "
        "'ingest' or 'ingest-photo' (by --name or directory path).",
    )
    style.add_argument(
        "--size",
        type=_positive_int,
        default=48,
        help="Font size in points.",
    )
    style.add_argument(
        "--color",
        default="#1a1a8a",
        help="Ink color (CSS hex like '#1a1a8a', name like 'black', or 'rgb(...)').",
    )
    style.add_argument(
        "--width",
        type=int,
        default=1000,
        help="Word-wrap column width in pixels (0 disables wrapping when --page auto).",
    )
    style.add_argument(
        "--jitter",
        type=_nonneg_float,
        default=1.0,
        help="Messiness / natural variation strength. 0 = neat/deterministic.",
    )
    style.add_argument(
        "--coarticulation",
        type=_nonneg_float,
        default=1.0,
        help="Neighbor-conditioned kerning, slant, and entry/exit pull (0 disables).",
    )
    style.add_argument(
        "--no-ligatures",
        action="store_true",
        help="Disable multi-character connected ligatures from the HandPack.",
    )
    style.add_argument(
        "--line-spacing",
        type=_positive_float,
        default=1.0,
        help="Multiplier on natural line height.",
    )
    style.add_argument(
        "--paper",
        choices=VALID_PAPER_STYLES,
        default="blank",
        help="Paper background ('blank', 'cream', 'lined', or 'none' for transparent).",
    )
    style.add_argument(
        "--page",
        choices=VALID_PAGE_PRESETS,
        default="auto",
        help="Page format ('auto' or print-ready 300-DPI preset: letter, a4, card-4x6, card-5x7, note).",
    )
    style.add_argument(
        "--margin",
        type=int,
        default=40,
        help="Padding around text in pixels.",
    )
    style.add_argument(
        "--seed",
        type=int,
        default=None,
        help="RNG seed for reproducible output.",
    )

    parser.add_argument(
        "--version",
        action="version",
        version=f"%(prog)s {__version__}",
    )

    return parser


def _read_text(args: argparse.Namespace, parser: argparse.ArgumentParser) -> str:
    if args.text is not None and args.input is not None:
        parser.error("pass either positional TEXT or --input FILE, not both")
    if args.text is None and args.input is None:
        parser.error("no text provided — pass TEXT or --input FILE (see --help)")

    if args.input is not None:
        if args.input == "-":
            return sys.stdin.read()
        path = Path(args.input)
        if not path.is_file():
            parser.error(f"input file not found: {args.input}")
        return path.read_text(encoding="utf-8")

    return args.text


def _parse_ligatures_arg(raw: Optional[str]) -> Sequence[str]:
    if not raw:
        return ()
    if raw.strip().lower() == "default":
        from .template import DEFAULT_GRID_LIGATURES

        return DEFAULT_GRID_LIGATURES
    return tuple(p.strip() for p in raw.split(",") if p.strip())


def main(argv: Optional[Sequence[str]] = None) -> int:
    raw = list(sys.argv[1:] if argv is None else argv)
    if raw and raw[0] == "template":
        return _cmd_template(raw[1:])
    if raw and raw[0] == "ingest":
        return _cmd_ingest(raw[1:])
    if raw and raw[0] == "ingest-photo":
        return _cmd_ingest_photo(raw[1:])
    if raw and raw[0] == "studio":
        return _cmd_studio(raw[1:])
    if raw and raw[0] == "render":
        raw = raw[1:]

    parser = build_parser()
    args = parser.parse_args(raw)

    if args.margin < 0:
        parser.error(f"--margin must be >= 0, got {args.margin}")

    text = _read_text(args, parser)
    width: Optional[int] = args.width if args.width and args.width > 0 else None

    config = RenderConfig(
        font_path=args.font,
        size=args.size,
        color=args.color,
        width=width,
        jitter=args.jitter,
        line_spacing=args.line_spacing,
        paper=args.paper,
        margin=args.margin,
        seed=args.seed,
        hand_path=args.hand,
        coarticulation=args.coarticulation,
        ligatures=not args.no_ligatures,
        page=args.page,
    )

    try:
        renderer = HandwritingRenderer(config)
        w, h = renderer.save(text, args.output)
    except (FileNotFoundError, OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    print(f"Wrote {args.output} ({w}x{h})")
    return 0


def _cmd_template(argv: Sequence[str]) -> int:
    p = argparse.ArgumentParser(
        prog="handwriting-generator template",
        description="Generate a printable template for capturing your handwriting. "
        "Use '--mode passage' for the fast 1-page natural word sheet (recommended), "
        "or '--mode grid' for individual character/ligature boxes.",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    p.add_argument(
        "--output", "-o", default="handwriting-template.png", metavar="PATH"
    )
    p.add_argument(
        "--mode",
        choices=("grid", "passage"),
        default="grid",
        help="'passage' = 1-page natural pangram & word lines; 'grid' = character boxes.",
    )
    p.add_argument(
        "--charset",
        default=None,
        help="Characters to capture in grid mode (default: standard ASCII set).",
    )
    p.add_argument(
        "--ligatures",
        default=None,
        metavar="LIST|default",
        help="Extra connected pairs for grid mode (e.g. 'default' or 'th,ing,oo,ll').",
    )
    p.add_argument(
        "--samples",
        type=_positive_int,
        default=1,
        help="Write-boxes per character in grid mode.",
    )
    p.add_argument(
        "--font", default=None, metavar="PATH", help="Font for guide glyphs/labels."
    )
    args = p.parse_args(argv)

    from .template import DEFAULT_CHARSET, save_template

    charset = args.charset if args.charset is not None else DEFAULT_CHARSET
    ligs = _parse_ligatures_arg(args.ligatures)
    try:
        w, h = save_template(
            args.output,
            charset=charset,
            samples=args.samples,
            guide_font_path=args.font,
            ligatures=ligs,
            mode=args.mode,
        )
    except (FileNotFoundError, OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(f"Wrote {args.output} ({w}x{h}) [mode={args.mode}].")
    print(
        "Print it, fill it in naturally with a dark pen, photograph/scan flat, then:\n"
        "  handwriting-generator ingest --template FILLED.png --name NAME"
    )
    return 0


def _cmd_ingest(argv: Sequence[str]) -> int:
    p = argparse.ArgumentParser(
        prog="handwriting-generator ingest",
        description="Turn filled-in worksheet scans (passage or grid) into a "
        "reusable HandPack usable via --hand.",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    p.add_argument(
        "--template",
        "-t",
        action="append",
        required=True,
        metavar="IMG",
        help="A filled-in, scanned worksheet image. Repeat -t for multiple pages.",
    )
    p.add_argument(
        "--name",
        default=None,
        help="Store the hand pack under ~/.handwriting-generator/hands/NAME.",
    )
    p.add_argument(
        "--out",
        default=None,
        metavar="DIR",
        help="Explicit output directory (overrides --name).",
    )
    p.add_argument(
        "--mode",
        choices=("auto", "grid", "passage"),
        default="auto",
        help="Worksheet layout mode ('auto' detects passage vs grid via fiducial).",
    )
    p.add_argument(
        "--charset",
        default=None,
        help="Charset used when generating a custom grid template.",
    )
    p.add_argument(
        "--ligatures",
        default=None,
        metavar="LIST|default",
        help="Ligatures used when generating a custom grid template.",
    )
    p.add_argument(
        "--samples",
        type=_positive_int,
        default=1,
        help="Samples-per-character used when generating a grid template.",
    )
    p.add_argument(
        "--merge",
        action="store_true",
        help="Add captured samples into an existing HandPack instead of overwriting.",
    )
    args = p.parse_args(argv)

    if not args.out and not args.name:
        p.error("provide --name NAME or --out DIR")
    for t in args.template:
        if not Path(t).is_file():
            p.error(f"template image not found: {t}")

    from .hand import hands_dir
    from .ingest import ingest
    from .template import DEFAULT_CHARSET

    out = args.out if args.out else str(hands_dir() / args.name)
    charset = args.charset if args.charset is not None else DEFAULT_CHARSET
    ligs = _parse_ligatures_arg(args.ligatures)
    try:
        meta = ingest(
            args.template,
            out,
            charset=charset,
            samples=args.samples,
            ligatures=ligs,
            mode=args.mode,
            merge=args.merge,
            name=args.name,
        )
    except (FileNotFoundError, OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    n_glyphs = meta.get("glyph_count", 0)
    n_chars = meta.get("char_count", len(meta.get("glyphs", {})))
    n_ligs = meta.get("ligature_count", 0)
    if n_glyphs == 0:
        print(
            "error: no ink found on template (use a dark pen and bright, even light)",
            file=sys.stderr,
        )
        return 1
    flag = args.name if args.name and not args.out else out
    print(
        f"Built hand pack '{meta['name']}' in {out} "
        f"({n_glyphs} samples: {n_chars} characters, {n_ligs} connected pairs).\n"
        f'Render with: handwriting-generator "Hello!" --hand {flag} -o out.png'
    )
    return 0


def _cmd_ingest_photo(argv: Sequence[str]) -> int:
    p = argparse.ArgumentParser(
        prog="handwriting-generator ingest-photo",
        description="Extract a HandPack directly from ordinary photos/scans of "
        "your existing handwriting (no printed worksheet required).",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    p.add_argument(
        "--photo",
        "-p",
        action="append",
        required=True,
        metavar="IMG",
        help="Photo or scan of handwritten text. Repeat -p for multiple photos.",
    )
    p.add_argument(
        "--transcript",
        action="append",
        default=None,
        help="Exact words written in the photo (repeat to match multiple -p flags).",
    )
    p.add_argument(
        "--transcript-file",
        action="append",
        default=None,
        metavar="FILE",
        help="Text file containing the transcript for the photo.",
    )
    p.add_argument(
        "--name",
        default=None,
        help="Store the hand pack under ~/.handwriting-generator/hands/NAME.",
    )
    p.add_argument(
        "--out",
        default=None,
        metavar="DIR",
        help="Explicit output directory (overrides --name).",
    )
    p.add_argument(
        "--merge",
        action="store_true",
        help="Merge extracted glyphs into an existing HandPack.",
    )
    p.add_argument(
        "--keep-lines",
        action="store_true",
        help="Disable automatic horizontal notebook ruled-line removal.",
    )
    args = p.parse_args(argv)

    if not args.out and not args.name:
        p.error("provide --name NAME or --out DIR")
    if args.transcript and args.transcript_file:
        p.error("pass either --transcript or --transcript-file, not both")
    for ph in args.photo:
        if not Path(ph).is_file():
            p.error(f"photo not found: {ph}")

    transcripts: Optional[List[Optional[str]]] = None
    if args.transcript:
        transcripts = list(args.transcript)
    elif args.transcript_file:
        transcripts = []
        for tf in args.transcript_file:
            tfp = Path(tf)
            if not tfp.is_file():
                p.error(f"transcript file not found: {tf}")
            transcripts.append(tfp.read_text(encoding="utf-8"))

    from .hand import hands_dir
    from .photo_ingest import ingest_photos

    out = args.out if args.out else str(hands_dir() / args.name)
    try:
        meta = ingest_photos(
            args.photo,
            out,
            transcripts=transcripts,
            suppress_ruled_lines=not args.keep_lines,
            merge=args.merge,
            name=args.name,
        )
    except (FileNotFoundError, OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    if meta.get("glyph_count", 0) == 0:
        print(
            "error: could not extract clean glyphs from photo(s) — supply "
            "--transcript with the exact words on the page or use clearer lighting.",
            file=sys.stderr,
        )
        return 1

    flag = args.name if args.name and not args.out else out
    print(
        f"Extracted hand pack '{meta['name']}' in {out} "
        f"({meta['glyph_count']} samples across {meta.get('char_count', 0)} characters "
        f"and {meta.get('ligature_count', 0)} connected pairs from "
        f"{meta.get('matched_words', 0)} words).\n"
        f'Render with: handwriting-generator "Hello!" --hand {flag} -o out.png'
    )
    return 0


def _cmd_studio(argv: Sequence[str]) -> int:
    p = argparse.ArgumentParser(
        prog="handwriting-generator studio",
        description="Launch the local interactive Handwriting Studio web app.",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    p.add_argument(
        "--host",
        default="127.0.0.1",
        help="Bind address (use 0.0.0.0 or your Tailscale IP to open from your phone).",
    )
    p.add_argument("--port", type=_positive_int, default=8765, help="HTTP port.")
    p.add_argument(
        "--open",
        action="store_true",
        help="Open the studio URL in your default browser on launch.",
    )
    args = p.parse_args(argv)

    from .web import serve_studio

    serve_studio(host=args.host, port=args.port, open_browser=args.open)
    return 0


def run() -> None:  # pragma: no cover
    raise SystemExit(main())
