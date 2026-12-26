// One word's ink with the lines that split it into letters. Lines lean with the
// writing: at height y a split sits at x = cut + slant * (baseline - y).

import { t } from "./i18n.js";
import { urls } from "./api.js";
import { clamp, h, setStyle, svg } from "./dom.js";

const GAP = 3; // closest two splits may get, in image pixels
const REACH = 44; // how near a finger must land to pick up a split, in screen pixels

export class SplitEditor {
  constructor(handId, word, { onChange } = {}) {
    this.word = word;
    this.letters = [...word.text];
    this.cuts = [...word.cuts];
    this.changed = false;
    this.onChange = onChange;

    // Leaning lines can end outside the ink, so leave room for them at the sides.
    const top = word.slant * word.baseline;
    const bottom = word.slant * (word.baseline - word.h);
    this.left = Math.min(0, this.cuts[0] + Math.min(top, bottom)) - 4;
    this.right = Math.max(word.w, this.cuts.at(-1) + Math.max(top, bottom)) + 4;
    this.width = this.right - this.left;

    // The ink is an <img> under the lines, because Safari can't invert images inside an SVG.
    this.lines = svg("svg", { viewBox: `${this.left} 0 ${this.width} ${word.h}`, "aria-hidden": "true" });
    const ink = h("img", { class: "ink", src: urls.ink(handId, word.id), alt: "", draggable: "false" });
    setStyle(ink, { left: `${(-this.left / this.width) * 100}%`, width: `${(word.w / this.width) * 100}%` });
    this.drawing = h("div", { class: "split-drawing" }, ink, this.lines);
    this.labels = h("div", { class: "split-letters", "aria-hidden": "true" });
    this.handles = h("div", { class: "split-handles" });
    this.el = h("div", {
      class: "split-editor", role: "group", "aria-label": t("Where the letters split"),
      onpointerdown: (e) => this.grab(e),
    }, this.drawing, this.handles, this.labels);
    setStyle(this.el, { "--w": String(this.width), "--h": String(word.h) });
    this.build();
  }

  build() {
    this.lines.replaceChildren(...this.inner().map(() => svg("line", { class: "split-line" })));
    this.labels.replaceChildren(...this.letters.map((c) => h("span", {}, c)));
    this.handles.replaceChildren(...this.inner().map((i) => h("button", {
      type: "button", class: "split-handle", role: "slider", "aria-orientation": "horizontal",
      "aria-label": t("Split between {first} and {second}", { first: this.letters[i - 1], second: this.letters[i] }),
      onkeydown: (e) => this.key(e, i),
      onfocus: () => this.highlight(i),
      onblur: () => this.highlight(0),
    })));
    this.place();
  }

  /** Positions of the splits between letters; the outer two edges stay put. */
  inner() {
    return this.letters.slice(1).map((_, i) => i + 1);
  }

  at(x) {
    return `${((x - this.left) / this.width) * 100}%`;
  }

  place() {
    const { baseline, slant, h: tall } = this.word;
    this.inner().forEach((i, n) => {
      const cut = this.cuts[i];
      const line = this.lines.children[n];
      line.setAttribute("x1", cut + slant * baseline);
      line.setAttribute("y1", 0);
      line.setAttribute("x2", cut + slant * (baseline - tall));
      line.setAttribute("y2", tall);
      const handle = this.handles.children[n];
      setStyle(handle, { left: this.at(cut + slant * (baseline - tall)) });
      handle.setAttribute("aria-valuemin", Math.round(this.cuts[i - 1] + GAP));
      handle.setAttribute("aria-valuemax", Math.round(this.cuts[i + 1] - GAP));
      handle.setAttribute("aria-valuenow", Math.round(cut));
    });
    const foot = slant * (baseline - tall);
    this.letters.forEach((_, i) => {
      setStyle(this.labels.children[i], { left: this.at((this.cuts[i] + this.cuts[i + 1]) / 2 + foot) });
    });
  }

  highlight(i) {
    [...this.lines.children].forEach((line, n) => line.classList.toggle("active", n === i - 1));
  }

  move(i, x) {
    this.cuts[i] = clamp(x, this.cuts[i - 1] + GAP, Math.max(this.cuts[i - 1] + GAP, this.cuts[i + 1] - GAP));
    this.changed = true;
    this.place();
    this.onChange?.();
  }

  key(e, i) {
    const direction = { ArrowLeft: -1, ArrowDown: -1, ArrowRight: 1, ArrowUp: 1 }[e.key];
    if (!direction) return;
    e.preventDefault();
    this.move(i, this.cuts[i] + direction * (e.shiftKey ? 10 : 1));
  }

  /** Pick up the split nearest the finger, wherever along its line it was touched. */
  grab(e) {
    if (e.button > 0 || this.letters.length < 2) return;
    const box = this.drawing.getBoundingClientRect();
    const scale = this.width / box.width;
    const { baseline, slant, h: tall } = this.word;
    const x = this.left + (e.clientX - box.left) * scale;
    const y = clamp((e.clientY - box.top) * scale, 0, tall);
    const distance = (i) => Math.abs(this.cuts[i] + slant * (baseline - y) - x) / scale;
    const nearest = this.inner().reduce((a, b) => (distance(b) < distance(a) ? b : a));
    if (distance(nearest) > REACH) return;
    e.preventDefault();
    const start = this.cuts[nearest];
    this.handles.children[nearest - 1].focus({ preventScroll: true });
    this.el.setPointerCapture(e.pointerId);
    const move = (m) => {
      if (m.pointerId === e.pointerId && m.clientX !== e.clientX) {
        this.move(nearest, start + (m.clientX - e.clientX) * scale);
      }
    };
    const stop = () => {
      for (const type of ["pointerup", "pointercancel"]) this.el.removeEventListener(type, stop);
      this.el.removeEventListener("pointermove", move);
    };
    this.el.addEventListener("pointermove", move);
    this.el.addEventListener("pointerup", stop);
    this.el.addEventListener("pointercancel", stop);
  }

  /** Same number of letters: only the labels change. */
  relabel(text) {
    this.letters = [...text];
    this.build();
  }
}
