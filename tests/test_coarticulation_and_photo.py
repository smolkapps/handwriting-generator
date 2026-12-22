"""Tests for coarticulation, ligatures, natural passage worksheet, and photo ingest."""

from __future__ import annotations

import json
import random
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from handwriting_generator import (
    COMMON_LIGATURES,
    HandPack,
    HandwritingRenderer,
    RenderConfig,
    coarticulate,
    default_font_path,
    ingest,
    ingest_photos,
)
from handwriting_generator import template as T
from handwriting_generator.cli import main
from handwriting_generator.coarticulation import tokenize_with_ligatures


def test_passage_worksheet_covers_full_alphabet_and_digits():
    """The 1-page natural passage worksheet must cover all a-z, A-Z, and 0-9."""
    all_text = " ".join(" ".join(ln) for ln in T.PASSAGE_LINES) + T.PASSAGE_SYMBOLS
    for c in "abcdefghijklmnopqrstuvwxyz":
        assert c in all_text, f"lowercase {c!r} missing from PASSAGE_LINES"
    for c in "ABCDEFGHIJKLMNOPQRSTUVWXYZ":
        assert c in all_text, f"uppercase {c!r} missing from PASSAGE_LINES"
    for d in "0123456789":
        assert d in all_text, f"digit {d!r} missing from PASSAGE_SYMBOLS"


def test_coarticulation_math_vs_myth_and_kerning():
    """'To' kerns tighter than 'Ho', and high-exit 'o' pulls 'a' higher than 'g'."""
    to_adj = coarticulate("T", "o", " ")
    ho_adj = coarticulate("H", "o", " ")
    assert to_adj.kern_em < ho_adj.kern_em
    assert to_adj.kern_em < -0.05

    after_high = coarticulate("o", "a", "t")
    after_desc = coarticulate("y", "t", "h")
    assert after_high.dy_em < 0.0
    assert after_desc.dy_em > after_high.dy_em


def test_anti_repeat_never_picks_identical_variant_consecutively(tmp_path: Path):
    """Repeated letters ('book', 'letter', 'aaaa') must never stamp the same sample twice in a row."""
    pack_dir = tmp_path / "anti"
    pack_dir.mkdir()
    cov = Image.new("L", (24, 32), 220)
    cov.save(pack_dir / "a0.png")
    cov.save(pack_dir / "a1.png")
    cov.save(pack_dir / "a2.png")
    meta = {
        "version": 2,
        "name": "anti",
        "cap_px": 96,
        "space_advance": 40.0,
        "glyph_count": 3,
        "glyphs": {
            "a": [
                {"file": "a0.png", "w": 24, "h": 32, "baseline_off": 28, "advance": 34},
                {"file": "a1.png", "w": 24, "h": 32, "baseline_off": 28, "advance": 34},
                {"file": "a2.png", "w": 24, "h": 32, "baseline_off": 28, "advance": 34},
            ]
        },
    }
    (pack_dir / "hand.json").write_text(json.dumps(meta))
    pack = HandPack(pack_dir)

    rng = random.Random(42)
    recent = None
    picked = []
    for i in range(40):
        _rec, idx = pack.sample_contextual(
            "a",
            prev_ch="a" if i > 0 else "",
            next_ch="a",
            index=i,
            rng=rng,
            jitter=1.2,
            recent_idx=recent,
        )
        assert idx is not None
        if recent is not None:
            assert idx != recent, f"repeated variant {idx} at step {i}"
        recent = idx
        picked.append(idx)
    assert len(set(picked)) >= 2


def test_contextual_variant_prefers_matching_neighbor_transition(tmp_path: Path):
    """Variant captured in 'y -> t -> h' ('myth') beats 'a -> t -> h' ('math') when rendering 'myth'."""
    pack_dir = tmp_path / "ctx"
    pack_dir.mkdir()
    Image.new("L", (20, 40), 200).save(pack_dir / "t_math.png")
    Image.new("L", (22, 42), 250).save(pack_dir / "t_myth.png")
    meta = {
        "version": 2,
        "name": "ctx",
        "cap_px": 96,
        "space_advance": 40.0,
        "glyph_count": 2,
        "glyphs": {
            "t": [
                {
                    "file": "t_math.png",
                    "w": 20,
                    "h": 40,
                    "baseline_off": 35,
                    "advance": 30,
                    "prev": "a",
                    "next": "h",
                    "pos": "mid",
                },
                {
                    "file": "t_myth.png",
                    "w": 22,
                    "h": 42,
                    "baseline_off": 36,
                    "advance": 32,
                    "prev": "y",
                    "next": "h",
                    "pos": "mid",
                },
            ]
        },
    }
    (pack_dir / "hand.json").write_text(json.dumps(meta))
    pack = HandPack(pack_dir)

    # Deterministic at jitter=0: 'myth' must pick index 1, 'math' must pick index 0.
    _, idx_myth = pack.sample_contextual(
        "t", prev_ch="y", next_ch="h", index=2, rng=random.Random(1), jitter=0.0
    )
    _, idx_math = pack.sample_contextual(
        "t", prev_ch="a", next_ch="h", index=2, rng=random.Random(1), jitter=0.0
    )
    assert idx_myth == 1
    assert idx_math == 0


def test_longest_match_ligature_tokenization_and_rendering(tmp_path: Path):
    """Captured multi-letter ligatures ('ing', 'th', 'oo') tokenize and stamp intact."""
    toks = tokenize_with_ligatures("thinking about books", ("ing", "th", "oo"))
    assert toks == (
        "th",
        "i",
        "n",
        "k",
        "ing",
        " ",
        "a",
        "b",
        "o",
        "u",
        "t",
        " ",
        "b",
        "oo",
        "k",
        "s",
    )

    # Verify grid template + ingest with --ligatures captures and renders ligatures.
    tmpl = tmp_path / "grid_lig.png"
    img = T.build_template(charset="abk", samples=1, ligatures=("th", "oo"))
    draw = ImageDraw.Draw(img)
    font = ImageFont.truetype(str(default_font_path()), size=64)
    asc, _ = font.getmetrics()
    slots = T.cell_slots("abk", 1, ligatures=("th", "oo"))
    for i, tok in enumerate(slots):
        ox, oy = T.cell_origin(i)
        by = oy + T.BASELINE_IN_CELL
        gl = font.getlength(tok)
        draw.text((ox + (T.CELL_W - gl) / 2, by - asc), tok, font=font, fill=(10, 10, 10))
    img.save(tmpl)

    pack_dir = tmp_path / "ligpack"
    meta = ingest([tmpl], pack_dir, charset="abk", samples=1, ligatures=("th", "oo"))
    assert "th" in meta["glyphs"]
    assert "oo" in meta["glyphs"]
    assert meta["ligature_count"] == 2

    with_lig = HandwritingRenderer(
        RenderConfig(hand_path=pack_dir, seed=5, ligatures=True, width=0)
    ).render("book bath")
    no_lig = HandwritingRenderer(
        RenderConfig(hand_path=pack_dir, seed=5, ligatures=False, width=0)
    ).render("book bath")
    assert with_lig.tobytes() != no_lig.tobytes()


def _synthesize_filled_passage(rotate_deg: float = 0.0) -> Image.Image:
    """Fill a passage worksheet synthetically with dark spaced characters."""
    img = T.build_passage_template().convert("RGB")
    draw = ImageDraw.Draw(img)
    font = ImageFont.truetype(str(default_font_path()), size=56)
    asc, _ = font.getmetrics()
    _, zones = T.passage_layout()

    for z in zones:
        l, _t, r, _b = z["box"]
        by = z["baseline_abs"]
        txt = z["text"]
        if z["kind"] == "symbol":
            gl = font.getlength(txt)
            draw.text((l + (r - l - gl) / 2, by - asc), txt, font=font, fill=(12, 12, 12))
        else:
            # Draw with slight breathing room between letters, plus joined 'oo'/'th'
            x = float(l + 14)
            for idx, ch in enumerate(txt):
                draw.text((x, by - asc), ch, font=font, fill=(12, 12, 12))
                gap = 0.0 if txt[idx : idx + 2] in ("oo", "th", "ee", "ll") else 4.0
                x += font.getlength(ch) + gap

    if rotate_deg:
        img = img.rotate(
            rotate_deg, expand=True, resample=Image.BICUBIC, fillcolor=(255, 255, 255)
        )
    return img


def test_passage_mode_auto_detect_ingest_and_render(tmp_path: Path):
    """A scanned 1-page passage sheet is auto-detected by fiducial and extracts chars + context + ligatures."""
    scan = tmp_path / "passage_scan.png"
    _synthesize_filled_passage(rotate_deg=1.8).save(scan)

    pack_dir = tmp_path / "natural_me"
    meta = ingest([scan], pack_dir, mode="auto", name="natural_me")

    assert meta["char_count"] >= 45
    assert meta["glyph_count"] >= 80
    # Lowercase vowels appear in multiple word contexts -> multiple variants captured!
    assert len(meta["glyphs"].get("a", [])) >= 2
    assert len(meta["glyphs"].get("e", [])) >= 2
    # Context metadata recorded on word-extracted characters
    any_context = any(
        rec.get("prev") or rec.get("next")
        for recs in meta["glyphs"].values()
        for rec in recs
    )
    assert any_context, "expected neighbor context metadata on passage-extracted glyphs"
    assert any(k in COMMON_LIGATURES for k in meta["glyphs"] if len(k) > 1)

    out = tmp_path / "rendered_from_passage.png"
    w, h = HandwritingRenderer(
        RenderConfig(hand_path=pack_dir, seed=11, paper="cream")
    ).save("Dear Alex, this came from natural words!", out)
    assert out.is_file() and w > 100 and h > 40


def test_freeform_photo_ingest_on_shadowed_lined_notebook(tmp_path: Path):
    """ingest_photos extracts a clean HandPack from an unguided, shadowed, skewed lined-notebook photo."""
    transcript = "Pack my box with five dozen\nSphinx of black quartz vow"
    w, h = 1500, 520
    # Simulate uneven phone lighting gradient + blue horizontal notebook rules
    x_grid = np.linspace(245, 185, w, dtype=np.float32)[None, :]
    y_grid = np.linspace(1.0, 0.88, h, dtype=np.float32)[:, None]
    paper = np.clip(x_grid * y_grid, 0, 255).astype(np.uint8)
    rgb = np.stack([paper, paper, paper], axis=2)
    # Draw notebook rules straight through where text will sit
    for ry in (110, 210, 310, 410):
        rgb[ry : ry + 2, :, :] = np.array([150, 170, 205], dtype=np.uint8)

    img = Image.fromarray(rgb, mode="RGB")
    draw = ImageDraw.Draw(img)
    font = ImageFont.truetype(str(default_font_path()), size=64)
    asc, _ = font.getmetrics()

    for line_idx, line in enumerate(transcript.splitlines()):
        by = 210 if line_idx == 0 else 360
        x = 90.0
        for word in line.split():
            for ch in word:
                draw.text((x, by - asc), ch, font=font, fill=(18, 20, 35))
                x += font.getlength(ch) + 4.0
            x += 42.0

    # Add realistic camera skew
    img = img.rotate(2.0, expand=True, resample=Image.BICUBIC, fillcolor=(220, 220, 220))
    photo_path = tmp_path / "notebook_photo.png"
    img.save(photo_path)

    pack_dir = tmp_path / "from_photo"
    meta = ingest_photos(
        [photo_path],
        pack_dir,
        transcripts=[transcript],
        name="from_photo",
    )
    assert meta["matched_words"] >= 9
    assert meta["char_count"] >= 18
    assert meta["glyph_count"] >= 25

    # Test --merge via CLI ingest-photo
    tr_file = tmp_path / "tr.txt"
    tr_file.write_text(transcript, encoding="utf-8")
    before_count = meta["glyph_count"]
    rc = main(
        [
            "ingest-photo",
            "-p",
            str(photo_path),
            "--transcript-file",
            str(tr_file),
            "--out",
            str(pack_dir),
            "--merge",
        ]
    )
    assert rc == 0
    merged_meta = json.loads((pack_dir / "hand.json").read_text())
    assert merged_meta["glyph_count"] > before_count

    # Render using the photo-extracted hand
    rendered = tmp_path / "photo_render.png"
    assert main(["Sphinx quartz box", "--hand", str(pack_dir), "-o", str(rendered)]) == 0
    assert rendered.is_file()
