"""Tests for multi-page 300-DPI PDF export, physical page presets, and Web Studio HTTP API."""

from __future__ import annotations

import base64
import io
import json
import threading
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from PIL import Image, ImageDraw, ImageFont

from handwriting_generator import HandwritingRenderer, RenderConfig, default_font_path
from handwriting_generator.cli import main
from handwriting_generator.web import StudioHandler


def test_pdf_export_and_multipage_letter_pagination(tmp_path: Path):
    """Long text with page='letter' paginates into multiple 300-DPI pages and saves valid PDF."""
    long_letter = "\n\n".join(
        [f"Paragraph {i}: " + ("The quick brown fox jumps over the lazy dog. " * 6) for i in range(12)]
    )
    renderer = HandwritingRenderer(
        RenderConfig(page="letter", paper="lined", size=64, seed=3)
    )
    pages = renderer.render_pages(long_letter)
    assert len(pages) >= 2
    assert pages[0].size == (2550, 3300)

    pdf_out = tmp_path / "letter.pdf"
    w, h = renderer.save(long_letter, pdf_out)
    assert (w, h) == (2550, 3300)
    raw = pdf_out.read_bytes()
    assert raw.startswith(b"%PDF-")
    assert len(raw) > 5000


def test_cli_card_pdf_and_passage_template_pdf(tmp_path: Path):
    """CLI writes 4x6 cream card PDFs and printable passage worksheet PDFs."""
    tmpl_pdf = tmp_path / "sheet.pdf"
    assert main(["template", "--mode", "passage", "-o", str(tmpl_pdf)]) == 0
    assert tmpl_pdf.read_bytes().startswith(b"%PDF-")

    card_pdf = tmp_path / "card.pdf"
    assert (
        main(
            [
                "Thanks so much for coming!",
                "--paper",
                "cream",
                "--page",
                "card-4x6",
                "--seed",
                "9",
                "-o",
                str(card_pdf),
            ]
        )
        == 0
    )
    assert card_pdf.read_bytes().startswith(b"%PDF-")


def test_web_studio_api_end_to_end(tmp_path: Path, monkeypatch):
    """Exercise the live Web Studio HTTP endpoints (UI, render, photo ingest, inspect, curate)."""
    monkeypatch.setenv("HANDWRITING_HOME", str(tmp_path))

    server = ThreadingHTTPServer(("127.0.0.1", 0), StudioHandler)
    host, port = server.server_address[:2]
    base = f"http://{host}:{port}"
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()

    def get_bytes(path: str) -> bytes:
        with urlopen(base + path, timeout=10) as resp:
            assert resp.status == 200
            return resp.read()

    def post_json(path: str, payload: dict):
        data = json.dumps(payload).encode("utf-8")
        req = Request(
            base + path,
            data=data,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urlopen(req, timeout=10) as resp:
            return resp.status, resp.read()

    try:
        # 1. Index HTML loads cleanly without UI slop markers
        html = get_bytes("/").decode("utf-8")
        assert "Handwriting Studio" in html
        assert "SYSTEM READY" not in html

        # 2. Download printable passage worksheet PDF
        sheet_pdf = get_bytes("/api/template?mode=passage&format=pdf")
        assert sheet_pdf.startswith(b"%PDF-")

        # 3. Render PNG & PDF via API
        st, png_bytes = post_json(
            "/api/render",
            {"text": "Hello from studio", "paper": "cream", "seed": 4, "format": "png"},
        )
        assert st == 200
        with Image.open(io.BytesIO(png_bytes)) as im:
            assert im.format == "PNG"

        st, pdf_bytes = post_json(
            "/api/render",
            {"text": "Card PDF", "page": "card-4x6", "seed": 4, "format": "pdf"},
        )
        assert st == 200 and pdf_bytes.startswith(b"%PDF-")

        # 4. Ingest a synthetic handwriting photo via /api/ingest-photo
        note_im = Image.new("RGB", (900, 220), (250, 250, 248))
        draw = ImageDraw.Draw(note_im)
        font = ImageFont.truetype(str(default_font_path()), size=68)
        asc, _ = font.getmetrics()
        x = 50.0
        for word in ("box", "jug", "vow"):
            for ch in word:
                draw.text((x, 150 - asc), ch, font=font, fill=(15, 15, 20))
                x += font.getlength(ch) + 5.0
            x += 45.0
        buf = io.BytesIO()
        note_im.save(buf, format="PNG")
        b64_url = "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")

        st, ing_raw = post_json(
            "/api/ingest-photo",
            {
                "image": b64_url,
                "transcript": "box jug vow",
                "name": "studio-hand",
                "merge": False,
            },
        )
        assert st == 200
        ing_data = json.loads(ing_raw.decode("utf-8"))
        assert ing_data["char_count"] >= 7

        # 5. List hands, inspect summary, and delete a sample
        hands_list = json.loads(get_bytes("/api/hands").decode("utf-8"))
        assert "studio-hand" in hands_list["hands"]

        summary = json.loads(get_bytes("/api/hand?name=studio-hand").decode("utf-8"))
        assert summary["total_samples"] >= 7
        first_tok = summary["items"][0]["token"]

        st, del_raw = post_json(
            "/api/delete-sample",
            {"name": "studio-hand", "token": first_tok, "index": 0},
        )
        assert st == 200 and json.loads(del_raw.decode("utf-8"))["deleted"] is True

        # 6. Path traversal pack name is rejected with HTTP 400
        bad_req = Request(
            base + "/api/render",
            data=json.dumps({"text": "hi", "hand": "../evil"}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            urlopen(bad_req, timeout=5)
            raise AssertionError("expected HTTPError 400 for path traversal name")
        except HTTPError as err:
            assert err.code == 400
    finally:
        server.shutdown()
        server.server_close()
