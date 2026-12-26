// Turn a photo and mark the part with writing in it.

import { t } from "./i18n.js";
import { clamp, h, setStyle } from "./dom.js";

const SMALLEST = 0.08; // of the photo's width or height
const STEP = 0.01;

/** The photo drawn upright on a canvas after `turn` degrees clockwise. */
export function turned(img, turn, crop) {
  const sideways = turn % 180 !== 0;
  const full = [img.naturalWidth, img.naturalHeight];
  const [w, tall] = sideways ? [full[1], full[0]] : full;
  const [left, top, right, bottom] = crop || [0, 0, 1, 1];
  const canvas = h("canvas", {
    width: Math.max(1, Math.round((right - left) * w)), height: Math.max(1, Math.round((bottom - top) * tall)),
  });
  const ctx = canvas.getContext("2d");
  ctx.translate(-left * w, -top * tall);
  ctx.translate(w / 2, tall / 2);
  ctx.rotate((turn * Math.PI) / 180);
  ctx.drawImage(img, -full[0] / 2, -full[1] / 2);
  return canvas;
}

// Which sides each handle moves: left, top, right, bottom.
const HANDLES = [
  [t("top left corner"), "nw", [1, 1, 0, 0]], [t("top right corner"), "ne", [0, 1, 1, 0]],
  [t("bottom right corner"), "se", [0, 0, 1, 1]], [t("bottom left corner"), "sw", [1, 0, 0, 1]],
];

export class Cropper {
  constructor(img, { turn = 0, crop = null, onChange } = {}) {
    this.img = img;
    this.turn = turn;
    this.box = crop ? [...crop] : [0, 0, 1, 1];
    this.onChange = onChange;
    this.frame = h("div", { class: "crop-box" }, HANDLES.map(([name, place, sides]) => h("button", {
      type: "button", class: `crop-handle ${place}`, "aria-label": t("Move {name}", { name }),
      onkeydown: (e) => this.key(e, sides),
      onpointerdown: (e) => this.drag(e, sides),
    })));
    this.frame.addEventListener("pointerdown", (e) => e.target === this.frame && this.drag(e, [1, 1, 1, 1]));
    this.shade = h("div", { class: "crop-shade" });
    this.el = h("div", { class: "cropper" });
    this.draw();
  }

  get value() {
    const whole = this.box.every((v, i) => Math.abs(v - (i < 2 ? 0 : 1)) < 0.002);
    return { turn: this.turn, crop: whole ? null : this.box.map((v) => Number(v.toFixed(4))) };
  }

  /** Turn the photo a quarter clockwise (1) or back (-1), keeping the same writing marked. */
  rotate(quarter) {
    const [l, t, r, b] = this.box;
    this.box = quarter > 0 ? [1 - b, l, 1 - t, r] : [t, 1 - r, b, 1 - l];
    this.turn = (this.turn + quarter * 90 + 360) % 360;
    this.draw();
    this.onChange?.();
  }

  draw() {
    const photo = turned(this.img, this.turn);
    photo.setAttribute("role", "img");
    photo.setAttribute("aria-label", t("Your photo"));
    setStyle(this.el, { "--shape": `${photo.width} / ${photo.height}`, "--ratio": String(photo.width / photo.height) });
    this.el.replaceChildren(h("div", { class: "crop-photo" }, photo, this.shade), this.frame);
    this.place();
  }

  place() {
    const [l, t, r, b] = this.box.map((v) => v * 100);
    const where = { left: `${l}%`, top: `${t}%`, width: `${r - l}%`, height: `${b - t}%` };
    setStyle(this.frame, where);
    setStyle(this.shade, where);
    this.frame.classList.toggle("whole", !this.value.crop); // nothing to move, so let the page scroll
  }

  moveBy(start, sides, dx, dy) {
    const [l, t, r, b] = start;
    if (sides.every(Boolean)) {
      const x = clamp(dx, -l, 1 - r);
      const y = clamp(dy, -t, 1 - b);
      this.box = [l + x, t + y, r + x, b + y];
    } else {
      this.box = [
        sides[0] ? clamp(l + dx, 0, r - SMALLEST) : l, sides[1] ? clamp(t + dy, 0, b - SMALLEST) : t,
        sides[2] ? clamp(r + dx, l + SMALLEST, 1) : r, sides[3] ? clamp(b + dy, t + SMALLEST, 1) : b,
      ];
    }
    this.place();
    this.onChange?.();
  }

  key(e, sides) {
    const move = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] }[e.key];
    if (!move) return;
    e.preventDefault();
    const step = e.shiftKey ? STEP * 5 : STEP;
    this.moveBy(this.box, sides, move[0] * step, move[1] * step);
  }

  drag(e, sides) {
    if (e.button > 0) return;
    e.preventDefault();
    const target = e.currentTarget;
    const area = this.el.getBoundingClientRect();
    const start = [...this.box];
    target.focus?.({ preventScroll: true });
    target.setPointerCapture(e.pointerId);
    const move = (m) => m.pointerId === e.pointerId && this.moveBy(
      start, sides, (m.clientX - e.clientX) / area.width, (m.clientY - e.clientY) / area.height,
    );
    const stop = () => {
      target.removeEventListener("pointermove", move);
      target.removeEventListener("pointerup", stop);
      target.removeEventListener("pointercancel", stop);
    };
    target.addEventListener("pointermove", move);
    target.addEventListener("pointerup", stop);
    target.addEventListener("pointercancel", stop);
  }
}
