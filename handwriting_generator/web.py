"""Local interactive Web Studio for handwriting-generator.

Zero third-party web framework dependencies (uses Python's stdlib
``http.server``). Binds to ``127.0.0.1`` by default; pass ``--host 0.0.0.0``
(or your Tailscale IP) to open on iPhone Safari and snap handwriting photos
directly from the phone camera.
"""

from __future__ import annotations

import base64
import io
import json
import re
import tempfile
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import parse_qs, urlparse

from .hand import HandPack, hands_dir, list_packs
from .ingest import ingest
from .photo_ingest import ingest_photos, ocr_transcribe_image
from .render import HandwritingRenderer, RenderConfig
from .template import DEFAULT_CHARSET, save_template

MAX_BODY_BYTES = 32 * 1024 * 1024
_SAFE_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")


def _validate_pack_name(name: str) -> str:
    cleaned = (name or "").strip()
    if not _SAFE_NAME_RE.match(cleaned):
        raise ValueError(
            "Hand name must be 1-64 letters, numbers, hyphens, underscores, or dots."
        )
    return cleaned


def _decode_data_url_image(data_url: str) -> bytes:
    if "," in data_url and data_url.startswith("data:"):
        _, b64 = data_url.split(",", 1)
    else:
        b64 = data_url
    return base64.b64decode(b64)


def build_pack_summary(name: str) -> Dict[str, Any]:
    """Return coverage stats and base64 PNG thumbnails for ``name``."""
    safe = _validate_pack_name(name)
    pack = HandPack.load(safe)
    lower = "abcdefghijklmnopqrstuvwxyz"
    upper = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
    digits = "0123456789"

    covered_set = set(pack.covered)
    missing = [c for c in DEFAULT_CHARSET if c not in covered_set]

    items: List[Dict[str, Any]] = []
    for tok in sorted(pack.covered, key=lambda k: (len(k) > 1, k)):
        samples_out = []
        for idx, rec in enumerate(pack.samples_for(tok)):
            fpath = pack.dir / rec["file"]
            b64 = ""
            if fpath.is_file():
                b64 = base64.b64encode(fpath.read_bytes()).decode("ascii")
            ctx = ""
            if rec.get("prev") or rec.get("next"):
                ctx = f"{rec.get('prev', '·')} → {tok} → {rec.get('next', '·')}"
            samples_out.append(
                {
                    "index": idx,
                    "w": rec.get("w"),
                    "h": rec.get("h"),
                    "context": ctx,
                    "pos": rec.get("pos", ""),
                    "image": f"data:image/png;base64,{b64}" if b64 else "",
                }
            )
        items.append(
            {
                "token": tok,
                "is_ligature": len(tok) > 1,
                "samples": samples_out,
            }
        )

    return {
        "name": pack.name,
        "lower_covered": sum(1 for c in lower if c in covered_set),
        "upper_covered": sum(1 for c in upper if c in covered_set),
        "digits_covered": sum(1 for c in digits if c in covered_set),
        "ligature_tokens": list(pack.ligatures),
        "total_samples": sum(len(it["samples"]) for it in items),
        "missing": "".join(missing),
        "items": items,
    }


_STUDIO_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Handwriting Studio</title>
<style>
  :root {
    --bg: #f6f4ef;
    --panel: #ffffff;
    --border: #dfdcd3;
    --text: #1f1e1b;
    --muted: #66635b;
    --accent: #1d4c8c;
    --accent-hover: #15396b;
    --danger: #9e2a2b;
  }
  * { box-sizing: border-box; }
  body {
    margin: 0;
    background: var(--bg);
    color: var(--text);
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
    line-height: 1.45;
  }
  header {
    background: var(--panel);
    border-bottom: 1px solid var(--border);
    padding: 12px 20px;
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
  }
  header h1 {
    font-size: 18px;
    font-weight: 600;
    margin: 0;
  }
  nav {
    display: flex;
    gap: 6px;
  }
  nav button {
    background: transparent;
    border: 1px solid transparent;
    padding: 7px 13px;
    border-radius: 6px;
    font-size: 14px;
    color: var(--muted);
    cursor: pointer;
  }
  nav button.active {
    background: var(--bg);
    border-color: var(--border);
    color: var(--text);
    font-weight: 600;
  }
  main {
    max-width: 1260px;
    margin: 0 auto;
    padding: 20px;
  }
  .tab { display: none; }
  .tab.active { display: block; }
  .split {
    display: grid;
    grid-template-columns: 380px 1fr;
    gap: 20px;
    align-items: start;
  }
  @media (max-width: 860px) {
    .split { grid-template-columns: 1fr; }
    main { padding: 12px; }
  }
  .card {
    background: var(--panel);
    border: 1px solid var(--border);
    border-radius: 8px;
    padding: 16px;
  }
  .card + .card { margin-top: 16px; }
  .card h2 {
    margin: 0 0 10px;
    font-size: 16px;
    font-weight: 600;
  }
  .card p.hint {
    margin: 0 0 12px;
    font-size: 13px;
    color: var(--muted);
  }
  label {
    display: block;
    font-size: 13px;
    font-weight: 500;
    margin: 10px 0 4px;
  }
  label:first-child { margin-top: 0; }
  textarea, input[type="text"], input[type="number"], select {
    width: 100%;
    padding: 8px 10px;
    border: 1px solid var(--border);
    border-radius: 6px;
    font-size: 14px;
    font-family: inherit;
    background: #fff;
    color: var(--text);
  }
  textarea { resize: vertical; min-height: 130px; }
  .row2 {
    display: grid;
    grid-template-columns: 1fr 1fr;
    gap: 10px;
  }
  .actions {
    display: flex;
    flex-wrap: wrap;
    gap: 8px;
    margin-top: 14px;
  }
  button.primary, a.btn-primary {
    background: var(--accent);
    color: #fff;
    border: 1px solid var(--accent);
    padding: 8px 14px;
    border-radius: 6px;
    font-size: 14px;
    font-weight: 500;
    cursor: pointer;
    text-decoration: none;
    display: inline-block;
  }
  button.primary:hover, a.btn-primary:hover { background: var(--accent-hover); }
  button.secondary, a.btn-secondary {
    background: #fff;
    color: var(--text);
    border: 1px solid var(--border);
    padding: 8px 13px;
    border-radius: 6px;
    font-size: 14px;
    cursor: pointer;
    text-decoration: none;
    display: inline-block;
  }
  button.danger-sm {
    background: transparent;
    color: var(--danger);
    border: 1px solid #e7c6c6;
    padding: 2px 7px;
    border-radius: 4px;
    font-size: 12px;
    cursor: pointer;
  }
  .preview-frame {
    background: #eae7df;
    border: 1px solid var(--border);
    border-radius: 8px;
    padding: 16px;
    min-height: 360px;
    display: flex;
    align-items: flex-start;
    justify-content: center;
    overflow: auto;
  }
  .preview-frame img {
    max-width: 100%;
    height: auto;
    box-shadow: 0 2px 10px rgba(0,0,0,0.08);
    background: #fff;
  }
  .status {
    margin-top: 10px;
    font-size: 13px;
    color: var(--muted);
  }
  .status.error { color: var(--danger); }
  .glyph-grid {
    display: grid;
    grid-template-columns: repeat(auto-fill, minmax(135px, 1fr));
    gap: 10px;
    margin-top: 14px;
  }
  .glyph-box {
    border: 1px solid var(--border);
    border-radius: 6px;
    padding: 8px;
    background: #faf9f6;
  }
  .glyph-box .tok {
    font-weight: 600;
    font-size: 14px;
    margin-bottom: 6px;
    display: flex;
    justify-content: space-between;
  }
  .sample-row {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 6px;
    padding: 4px 0;
    border-top: 1px solid #eceae3;
  }
  .sample-row img {
    max-height: 34px;
    max-width: 70px;
    background: #fff;
    border: 1px solid #e5e2d9;
    padding: 2px;
  }
  .summary-bar {
    display: flex;
    flex-wrap: wrap;
    gap: 16px;
    font-size: 14px;
    padding: 10px 12px;
    background: #faf9f6;
    border: 1px solid var(--border);
    border-radius: 6px;
    margin-top: 10px;
  }
</style>
</head>
<body>
<header>
  <h1>Handwriting Studio</h1>
  <nav>
    <button class="active" data-tab="write">Write &amp; Export</button>
    <button data-tab="capture">Capture Handwriting</button>
    <button data-tab="manage">Inspect Hand</button>
  </nav>
</header>

<main>
  <!-- TAB 1: WRITE -->
  <section id="tab-write" class="tab active">
    <div class="split">
      <div class="card">
        <label for="w-text">Message</label>
        <textarea id="w-text">Dear Sam,

Thanks again for dinner last week — great catching up. Let's grab coffee soon.

Best,
Alex</textarea>

        <div class="row2">
          <div>
            <label for="w-hand">Handwriting</label>
            <select id="w-hand"><option value="">Bundled font</option></select>
          </div>
          <div>
            <label for="w-paper">Paper</label>
            <select id="w-paper">
              <option value="blank">Warm blank</option>
              <option value="cream">Cream card stock</option>
              <option value="lined">Lined notebook</option>
              <option value="none">Transparent</option>
            </select>
          </div>
        </div>

        <div class="row2">
          <div>
            <label for="w-page">Page format</label>
            <select id="w-page">
              <option value="auto">Auto-fit image</option>
              <option value="card-4x6">4×6 Postcard (300 DPI)</option>
              <option value="card-5x7">5×7 Greeting Card (300 DPI)</option>
              <option value="letter">US Letter (300 DPI)</option>
              <option value="a4">A4 Sheet (300 DPI)</option>
            </select>
          </div>
          <div>
            <label for="w-color">Ink color</label>
            <input type="text" id="w-color" value="#1a1a8a">
          </div>
        </div>

        <div class="row2">
          <div>
            <label for="w-size">Text size (pt)</label>
            <input type="number" id="w-size" value="48" min="16" max="160">
          </div>
          <div>
            <label for="w-jitter">Natural variation</label>
            <input type="number" id="w-jitter" value="1.0" min="0" max="3" step="0.1">
          </div>
        </div>

        <div class="row2">
          <div>
            <label for="w-seed">Variation seed</label>
            <input type="number" id="w-seed" value="7">
          </div>
          <div style="display:flex;align-items:flex-end;">
            <button type="button" class="secondary" id="btn-reroll" style="width:100%;">New Variation</button>
          </div>
        </div>

        <div class="actions">
          <button type="button" class="primary" id="btn-preview">Update Preview</button>
          <button type="button" class="secondary" id="btn-dl-png">Download PNG</button>
          <button type="button" class="secondary" id="btn-dl-pdf">Download Print PDF</button>
        </div>
        <div id="w-status" class="status"></div>
      </div>

      <div>
        <div class="preview-frame">
          <img id="preview-img" alt="Handwriting preview">
        </div>
      </div>
    </div>
  </section>

  <!-- TAB 2: CAPTURE -->
  <section id="tab-capture" class="tab">
    <div class="split">
      <div class="card">
        <h2>1. From Existing Handwriting Photos</h2>
        <p class="hint">Upload or take a photo of your handwriting on blank or lined paper. Read or paste what the page says so letters and connected pairs align cleanly.</p>

        <label for="p-file">Handwriting photo</label>
        <input type="file" id="p-file" accept="image/*">

        <div class="actions" style="margin-top:10px;">
          <button type="button" class="secondary" id="btn-ocr">Read Text from Photo</button>
        </div>

        <label for="p-transcript">Exact words on the page (edit any OCR typo)</label>
        <textarea id="p-transcript" placeholder="Type or read the words written in the photo..."></textarea>

        <div class="row2">
          <div>
            <label for="p-name">Hand name</label>
            <input type="text" id="p-name" value="me">
          </div>
          <div style="display:flex;align-items:flex-end;padding-bottom:6px;">
            <label style="margin:0;display:flex;align-items:center;gap:6px;cursor:pointer;">
              <input type="checkbox" id="p-merge" checked> Add to existing hand
            </label>
          </div>
        </div>

        <div class="actions">
          <button type="button" class="primary" id="btn-ingest-photo">Extract Handwriting</button>
        </div>
        <div id="p-status" class="status"></div>
      </div>

      <div class="card">
        <h2>2. Two-Minute Natural Word Sheet</h2>
        <p class="hint">Covers all a–z in varied word contexts, all A–Z capitals, common connected pairs (th, ing, oo, ll, ch, er), and digits/punctuation on one page — without stiff single-letter boxes.</p>

        <div class="actions">
          <a class="btn-primary" href="/api/template?mode=passage&amp;format=pdf" download="handwriting-word-sheet.pdf">Download Word Sheet (PDF)</a>
          <a class="btn-secondary" href="/api/template?mode=passage&amp;format=png" download="handwriting-word-sheet.png">Word Sheet (PNG)</a>
          <a class="btn-secondary" href="/api/template?mode=grid&amp;format=pdf" download="handwriting-grid-sheet.pdf">Classic Character Grid (PDF)</a>
        </div>

        <hr style="border:none;border-top:1px solid var(--border);margin:18px 0;">

        <label for="t-file">Upload filled sheet photo or scan</label>
        <input type="file" id="t-file" accept="image/*">

        <div class="row2">
          <div>
            <label for="t-name">Hand name</label>
            <input type="text" id="t-name" value="me">
          </div>
          <div style="display:flex;align-items:flex-end;padding-bottom:6px;">
            <label style="margin:0;display:flex;align-items:center;gap:6px;cursor:pointer;">
              <input type="checkbox" id="t-merge"> Add to existing hand
            </label>
          </div>
        </div>

        <div class="actions">
          <button type="button" class="primary" id="btn-ingest-tmpl">Build Hand from Sheet</button>
        </div>
        <div id="t-status" class="status"></div>
      </div>
    </div>
  </section>

  <!-- TAB 3: MANAGE -->
  <section id="tab-manage" class="tab">
    <div class="card">
      <div style="display:flex;flex-wrap:wrap;gap:12px;align-items:flex-end;">
        <div style="min-width:220px;">
          <label for="m-hand">Hand pack</label>
          <select id="m-hand"></select>
        </div>
        <button type="button" class="secondary" id="btn-refresh-hand">Refresh</button>
      </div>
      <div id="m-summary" class="summary-bar" style="display:none;"></div>
      <div id="m-missing" class="status"></div>
      <div id="m-grid" class="glyph-grid"></div>
    </div>
  </section>
</main>

<script>
const $ = (id) => document.getElementById(id);

document.querySelectorAll("nav button").forEach((btn) => {
  btn.addEventListener("click", () => {
    document.querySelectorAll("nav button").forEach((b) => b.classList.remove("active"));
    document.querySelectorAll(".tab").forEach((t) => t.classList.remove("active"));
    btn.classList.add("active");
    $("tab-" + btn.dataset.tab).classList.add("active");
    if (btn.dataset.tab === "manage") loadManagePack();
  });
});

function readFileAsDataURL(file) {
  return new Promise((resolve, reject) => {
    const r = new FileReader();
    r.onload = () => resolve(r.result);
    r.onerror = reject;
    r.readAsDataURL(file);
  });
}

async function refreshPacks(selectName) {
  const res = await fetch("/api/hands");
  const data = await res.json();
  const wSel = $("w-hand");
  const mSel = $("m-hand");
  const prevW = selectName || wSel.value;
  wSel.innerHTML = '<option value="">Bundled font</option>';
  mSel.innerHTML = "";
  for (const name of data.hands) {
    const o1 = document.createElement("option");
    o1.value = name; o1.textContent = name + " (your hand)";
    wSel.appendChild(o1);
    const o2 = document.createElement("option");
    o2.value = name; o2.textContent = name;
    mSel.appendChild(o2);
  }
  if (prevW && data.hands.includes(prevW)) {
    wSel.value = prevW;
    mSel.value = prevW;
  }
}

function renderPayload(format) {
  return {
    text: $("w-text").value,
    hand: $("w-hand").value || null,
    paper: $("w-paper").value,
    page: $("w-page").value,
    color: $("w-color").value,
    size: Number($("w-size").value) || 48,
    jitter: Number($("w-jitter").value),
    seed: Number($("w-seed").value),
    format: format || "png"
  };
}

async function updatePreview() {
  const st = $("w-status");
  st.className = "status";
  st.textContent = "Rendering...";
  try {
    const res = await fetch("/api/render", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify(renderPayload("png"))
    });
    if (!res.ok) {
      const err = await res.json();
      throw new Error(err.error || "Render failed");
    }
    const blob = await res.blob();
    const url = URL.createObjectURL(blob);
    const img = $("preview-img");
    if (img.dataset.prevUrl) URL.revokeObjectURL(img.dataset.prevUrl);
    img.dataset.prevUrl = url;
    img.src = url;
    st.textContent = "";
  } catch (e) {
    st.className = "status error";
    st.textContent = e.message;
  }
}

async function downloadExport(format) {
  const st = $("w-status");
  st.className = "status";
  st.textContent = "Preparing " + format.toUpperCase() + "...";
  try {
    const res = await fetch("/api/render", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify(renderPayload(format))
    });
    if (!res.ok) {
      const err = await res.json();
      throw new Error(err.error || "Export failed");
    }
    const blob = await res.blob();
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = "handwriting." + format;
    a.click();
    st.textContent = "";
  } catch (e) {
    st.className = "status error";
    st.textContent = e.message;
  }
}

$("btn-preview").addEventListener("click", updatePreview);
$("btn-dl-png").addEventListener("click", () => downloadExport("png"));
$("btn-dl-pdf").addEventListener("click", () => downloadExport("pdf"));
$("btn-reroll").addEventListener("click", () => {
  $("w-seed").value = Math.floor(Math.random() * 100000);
  updatePreview();
});
["w-hand", "w-paper", "w-page"].forEach((id) => $(id).addEventListener("change", updatePreview));

$("btn-ocr").addEventListener("click", async () => {
  const f = $("p-file").files[0];
  const st = $("p-status");
  if (!f) { st.className = "status error"; st.textContent = "Choose a handwriting photo first."; return; }
  st.className = "status";
  st.textContent = "Reading text from photo...";
  try {
    const img = await readFileAsDataURL(f);
    const res = await fetch("/api/ocr", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({image: img})
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || "OCR failed");
    $("p-transcript").value = data.transcript || "";
    st.textContent = data.transcript ? "Review the recognized words below, fix any typo, then click Extract Handwriting." : "No automatic text detected — type the words shown in the photo below.";
  } catch (e) {
    st.className = "status error";
    st.textContent = e.message;
  }
});

$("btn-ingest-photo").addEventListener("click", async () => {
  const f = $("p-file").files[0];
  const st = $("p-status");
  if (!f) { st.className = "status error"; st.textContent = "Choose a handwriting photo first."; return; }
  st.className = "status";
  st.textContent = "Extracting letters and connected pairs...";
  try {
    const img = await readFileAsDataURL(f);
    const name = $("p-name").value.trim() || "me";
    const res = await fetch("/api/ingest-photo", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({
        image: img,
        transcript: $("p-transcript").value,
        name: name,
        merge: $("p-merge").checked
      })
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || "Extraction failed");
    st.textContent = `Saved to '${data.name}': ${data.char_count} characters, ${data.ligature_count} connected pairs (${data.glyph_count} total samples).`;
    await refreshPacks(data.name);
    updatePreview();
  } catch (e) {
    st.className = "status error";
    st.textContent = e.message;
  }
});

$("btn-ingest-tmpl").addEventListener("click", async () => {
  const f = $("t-file").files[0];
  const st = $("t-status");
  if (!f) { st.className = "status error"; st.textContent = "Choose a filled worksheet photo or scan first."; return; }
  st.className = "status";
  st.textContent = "Processing worksheet...";
  try {
    const img = await readFileAsDataURL(f);
    const name = $("t-name").value.trim() || "me";
    const res = await fetch("/api/ingest-template", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({
        image: img,
        name: name,
        merge: $("t-merge").checked
      })
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || "Worksheet ingest failed");
    st.textContent = `Saved '${data.name}': ${data.char_count} characters, ${data.ligature_count} connected pairs (${data.glyph_count} total samples).`;
    await refreshPacks(data.name);
    updatePreview();
  } catch (e) {
    st.className = "status error";
    st.textContent = e.message;
  }
});

async function loadManagePack() {
  const name = $("m-hand").value;
  const grid = $("m-grid");
  const sum = $("m-summary");
  const miss = $("m-missing");
  grid.innerHTML = "";
  if (!name) {
    sum.style.display = "none";
    miss.textContent = "No captured hand packs yet. Use Capture Handwriting to create one.";
    return;
  }
  const res = await fetch("/api/hand?name=" + encodeURIComponent(name));
  const data = await res.json();
  if (!res.ok) {
    miss.textContent = data.error || "Could not load hand pack.";
    return;
  }
  sum.style.display = "flex";
  sum.innerHTML = `
    <span><strong>${data.lower_covered}/26</strong> lowercase</span>
    <span><strong>${data.upper_covered}/26</strong> uppercase</span>
    <span><strong>${data.digits_covered}/10</strong> digits</span>
    <span><strong>${data.ligature_tokens.length}</strong> connected pairs</span>
    <span><strong>${data.total_samples}</strong> total samples</span>
  `;
  miss.textContent = data.missing ? "Not yet captured (falls back to font): " + data.missing : "Complete standard character set captured.";
  for (const item of data.items) {
    const box = document.createElement("div");
    box.className = "glyph-box";
    const head = document.createElement("div");
    head.className = "tok";
    head.innerHTML = `<span>${item.token}</span><span style="color:var(--muted);font-weight:400;font-size:12px;">${item.is_ligature ? "pair" : "char"}</span>`;
    box.appendChild(head);
    for (const s of item.samples) {
      const row = document.createElement("div");
      row.className = "sample-row";
      const im = document.createElement("img");
      im.src = s.image;
      im.alt = item.token;
      im.title = s.context || item.token;
      const del = document.createElement("button");
      del.className = "danger-sm";
      del.textContent = "Remove";
      del.addEventListener("click", async () => {
        await fetch("/api/delete-sample", {
          method: "POST",
          headers: {"Content-Type": "application/json"},
          body: JSON.stringify({name: name, token: item.token, index: s.index})
        });
        loadManagePack();
        updatePreview();
      });
      row.appendChild(im);
      row.appendChild(del);
      box.appendChild(row);
    }
    grid.appendChild(box);
  }
}

$("m-hand").addEventListener("change", loadManagePack);
$("btn-refresh-hand").addEventListener("click", loadManagePack);

(async () => {
  await refreshPacks();
  await updatePreview();
})();
</script>
</body>
</html>
"""


class StudioHandler(BaseHTTPRequestHandler):
    """HTTP handler for the local Handwriting Studio UI and JSON/binary API."""

    def log_message(self, fmt: str, *args: Any) -> None:  # pragma: no cover
        return

    def _send_json(self, payload: Dict[str, Any], status: int = 200) -> None:
        raw = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def _send_bytes(
        self, data: bytes, content_type: str, filename: Optional[str] = None
    ) -> None:
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", content_type)
        if filename:
            self.send_header(
                "Content-Disposition", f'inline; filename="{filename}"'
            )
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _read_json(self) -> Dict[str, Any]:
        length = int(self.headers.get("Content-Length", "0"))
        if length <= 0 or length > MAX_BODY_BYTES:
            raise ValueError("Invalid request body size")
        raw = self.rfile.read(length)
        return json.loads(raw.decode("utf-8"))

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path == "/":
            self._send_bytes(_STUDIO_HTML.encode("utf-8"), "text/html; charset=utf-8")
            return

        if parsed.path == "/api/hands":
            self._send_json({"hands": list_packs()})
            return

        if parsed.path == "/api/hand":
            qs = parse_qs(parsed.query)
            name = (qs.get("name") or [""])[0]
            try:
                self._send_json(build_pack_summary(name))
            except Exception as exc:
                self._send_json({"error": str(exc)}, status=400)
            return

        if parsed.path == "/api/template":
            qs = parse_qs(parsed.query)
            mode = (qs.get("mode") or ["passage"])[0]
            fmt = (qs.get("format") or ["pdf"])[0].lower()
            suffix = ".pdf" if fmt == "pdf" else ".png"
            try:
                with tempfile.TemporaryDirectory() as td:
                    out = Path(td) / f"sheet{suffix}"
                    save_template(out, mode=mode)
                    ctype = "application/pdf" if fmt == "pdf" else "image/png"
                    self._send_bytes(
                        out.read_bytes(), ctype, filename=f"handwriting-{mode}{suffix}"
                    )
            except Exception as exc:
                self._send_json({"error": str(exc)}, status=400)
            return

        self._send_json({"error": "Not found"}, status=404)

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        try:
            body = self._read_json()

            if parsed.path == "/api/render":
                text = str(body.get("text", ""))
                hand = body.get("hand") or None
                if hand:
                    hand = _validate_pack_name(str(hand))
                fmt = str(body.get("format", "png")).lower()
                cfg = RenderConfig(
                    hand_path=hand,
                    paper=str(body.get("paper", "blank")),
                    page=str(body.get("page", "auto")),
                    color=str(body.get("color", "#1a1a8a")),
                    size=int(body.get("size", 48)),
                    jitter=float(body.get("jitter", 1.0)),
                    seed=int(body["seed"]) if body.get("seed") is not None else None,
                )
                renderer = HandwritingRenderer(cfg)
                if fmt == "pdf":
                    with tempfile.TemporaryDirectory() as td:
                        pdf_path = Path(td) / "out.pdf"
                        renderer.save_pdf(text, pdf_path)
                        self._send_bytes(
                            pdf_path.read_bytes(),
                            "application/pdf",
                            filename="handwriting.pdf",
                        )
                else:
                    buf = io.BytesIO()
                    renderer.render(text).save(buf, format="PNG")
                    self._send_bytes(buf.getvalue(), "image/png")
                return

            if parsed.path == "/api/ocr":
                img_bytes = _decode_data_url_image(str(body["image"]))
                with tempfile.TemporaryDirectory() as td:
                    p = Path(td) / "photo.png"
                    p.write_bytes(img_bytes)
                    transcript = ocr_transcribe_image(p)
                self._send_json({"transcript": transcript})
                return

            if parsed.path == "/api/ingest-photo":
                name = _validate_pack_name(str(body.get("name", "me")))
                img_bytes = _decode_data_url_image(str(body["image"]))
                transcript = str(body.get("transcript", "")).strip() or None
                merge = bool(body.get("merge", True))
                with tempfile.TemporaryDirectory() as td:
                    p = Path(td) / "photo.png"
                    p.write_bytes(img_bytes)
                    meta = ingest_photos(
                        [p],
                        hands_dir() / name,
                        transcripts=[transcript],
                        merge=merge,
                        name=name,
                    )
                self._send_json(
                    {
                        "name": meta["name"],
                        "glyph_count": meta["glyph_count"],
                        "char_count": meta.get("char_count", 0),
                        "ligature_count": meta.get("ligature_count", 0),
                        "matched_words": meta.get("matched_words", 0),
                    }
                )
                return

            if parsed.path == "/api/ingest-template":
                name = _validate_pack_name(str(body.get("name", "me")))
                img_bytes = _decode_data_url_image(str(body["image"]))
                merge = bool(body.get("merge", False))
                with tempfile.TemporaryDirectory() as td:
                    p = Path(td) / "sheet.png"
                    p.write_bytes(img_bytes)
                    meta = ingest(
                        [p],
                        hands_dir() / name,
                        mode="auto",
                        merge=merge,
                        name=name,
                    )
                self._send_json(
                    {
                        "name": meta["name"],
                        "glyph_count": meta["glyph_count"],
                        "char_count": meta.get("char_count", 0),
                        "ligature_count": meta.get("ligature_count", 0),
                    }
                )
                return

            if parsed.path == "/api/delete-sample":
                name = _validate_pack_name(str(body["name"]))
                token = str(body["token"])
                idx = int(body["index"])
                pack = HandPack.load(name)
                ok = pack.delete_sample(token, idx)
                self._send_json({"deleted": ok})
                return

            self._send_json({"error": "Not found"}, status=404)
        except Exception as exc:
            self._send_json({"error": str(exc)}, status=400)


def serve_studio(
    host: str = "127.0.0.1",
    port: int = 8765,
    open_browser: bool = False,
) -> Tuple[str, int]:
    """Start the local Handwriting Studio HTTP server (blocking)."""
    server = ThreadingHTTPServer((host, port), StudioHandler)
    actual_host, actual_port = server.server_address[:2]
    url = f"http://{actual_host}:{actual_port}"
    print(f"Handwriting Studio running at {url} (Ctrl+C to stop)")
    if open_browser:  # pragma: no cover
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:  # pragma: no cover
        pass
    finally:
        server.server_close()
    return str(actual_host), int(actual_port)
