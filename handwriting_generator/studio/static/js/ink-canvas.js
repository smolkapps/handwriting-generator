// A surface to write one word on. Records what the pen did in CSS pixels and
// draws it back with as little delay as the browser allows.

import { t } from "./i18n.js";
import { h, setStyle } from "./dom.js";

const MAX_LETTERS = 12;
const PALM_GUARD_MS = 1500;
const PRESS_GUARD_MS = 400; // a finger that lands on a button this long after the pen meant to press it
const MAX_POINTS = 5000; // the server takes 6000 a word

/** Once a pen has been used on this device, touches are palms until someone says otherwise. */
let penSeen = false;

const mid = (a, b) => [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2];
const widthAt = (pen, pressure) => pen * (0.55 + 0.9 * pressure);

/** Draw one stroke as short curves whose width follows the pressure. */
export function drawStroke(ctx, points, pen) {
  if (points.length === 1) {
    const [x, y, , p] = points[0];
    ctx.beginPath();
    ctx.arc(x, y, widthAt(pen, p) / 2, 0, Math.PI * 2);
    ctx.fill();
    return;
  }
  let pressure = points[0][3];
  let from = points[0];
  for (let i = 1; i < points.length; i += 1) {
    const last = i === points.length - 1;
    const to = last ? points[i] : mid(points[i], points[i + 1]);
    pressure += (points[i][3] - pressure) * 0.4;
    ctx.lineWidth = widthAt(pen, pressure);
    ctx.beginPath();
    ctx.moveTo(from[0], from[1]);
    ctx.quadraticCurveTo(points[i][0], points[i][1], to[0], to[1]);
    ctx.stroke();
    from = to;
  }
}

function prepare(canvas, width, height, options) {
  const ratio = Math.min(devicePixelRatio || 1, 3);
  canvas.width = Math.round(width * ratio);
  canvas.height = Math.round(height * ratio);
  const ctx = canvas.getContext("2d", options);
  ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
  ctx.lineCap = "round";
  ctx.lineJoin = "round";
  const ink = getComputedStyle(document.documentElement).getPropertyValue("--ink").trim() || "#000";
  ctx.strokeStyle = ink;
  ctx.fillStyle = ink;
  return ctx;
}

/** A small picture of strokes someone just wrote, `unit` pixels to the x-height and sitting on its baseline. */
export function thumbnail(item, unit) {
  const points = item.strokes.flat();
  const pad = item.pen * 2;
  const left = Math.min(...points.map((p) => p[0])) - pad;
  const top = Math.min(...points.map((p) => p[1]), item.baseline - item.x_height) - pad;
  const wide = Math.max(...points.map((p) => p[0])) + pad - left;
  const tall = Math.max(...points.map((p) => p[1]), item.baseline) + pad - top;
  const scale = unit / item.x_height;
  const canvas = h("canvas", { "aria-hidden": "true" });
  const ctx = prepare(canvas, wide * scale, tall * scale);
  setStyle(canvas, {
    width: `${wide * scale}px`, height: `${tall * scale}px`, "margin-bottom": `${(item.baseline - top - tall) * scale}px`,
  });
  ctx.scale(scale, scale);
  ctx.translate(-left, -top);
  item.strokes.forEach((s) => drawStroke(ctx, s, item.pen));
  return canvas;
}

export class InkCanvas {
  /** onChange() after every stroke; onIgnoredTouch() when a finger was taken for a palm. */
  constructor({ onChange, onIgnoredTouch }) {
    this.onChange = onChange;
    this.onIgnoredTouch = onIgnoredTouch;
    this.strokes = [];
    this.active = null;
    this.lastPen = 0;

    this.base = h("canvas", { "aria-hidden": "true" });
    this.live = h("canvas", { role: "img", "aria-label": t("Writing area") });
    this.baseLine = h("div", { class: "guide baseline" });
    this.xLine = h("div", { class: "guide x-line" });
    this.el = h("div", { class: "ink-canvas" }, this.xLine, this.baseLine, this.base, this.live);

    this.live.addEventListener("pointerdown", (e) => this.down(e));
    this.live.addEventListener("pointermove", (e) => this.move(e));
    this.live.addEventListener("pointerup", (e) => this.up(e));
    this.live.addEventListener("pointercancel", (e) => this.up(e));
    // Safari still scrolls, zooms and opens its magnifier unless the touch itself is refused.
    for (const type of ["touchstart", "touchmove", "touchend"]) {
      this.live.addEventListener(type, (e) => e.cancelable && e.preventDefault(), { passive: false });
    }
    this.live.addEventListener("contextmenu", (e) => e.preventDefault());

    this.cleanup = new AbortController();
    const { signal } = this.cleanup;
    const guard = (e) => this.guardPalm(e);
    document.addEventListener("touchstart", guard, { passive: false, capture: true, signal });
    document.addEventListener("touchmove", guard, { passive: false, capture: true, signal });
    matchMedia("(prefers-color-scheme: dark)").addEventListener("change", () => this.layout(), { signal });
    this.observer = new ResizeObserver(() => this.layout());
    this.observer.observe(this.el);
  }

  destroy() {
    this.cleanup.abort();
    this.observer.disconnect();
    cancelAnimationFrame(this.frame);
  }

  get empty() {
    return this.strokes.length === 0 && !this.active;
  }

  /** How long a word still fits at this size. */
  get maxLetters() {
    const width = this.width || 340;
    return Math.max(4, Math.min(MAX_LETTERS, Math.floor((width - 24) / this.sizeFor(width))));
  }

  sizeFor(width) {
    return Math.min(72, Math.max(34, width / 9));
  }

  layout() {
    const width = this.el.clientWidth;
    const height = this.el.clientHeight;
    if (!width || !height) return;
    const baseline = Math.round(height * 0.62);
    if (this.strokes.length) {
      const shift = baseline - this.baseline; // keep what was written on its line after a rotation
      this.strokes.forEach((s) => s.forEach((p) => { p[1] += shift; }));
    } else {
      this.xHeight = Math.round(this.sizeFor(width));
      this.pen = Math.round(this.xHeight * 0.75) / 10;
    }
    Object.assign(this, { width, height, baseline });
    setStyle(this.baseLine, { top: `${baseline}px` });
    setStyle(this.xLine, { top: `${baseline - this.xHeight}px` });
    this.baseCtx = prepare(this.base, width, height);
    this.liveCtx = prepare(this.live, width, height, { desynchronized: true });
    this.redraw();
  }

  redraw() {
    if (!this.baseCtx) return;
    this.baseCtx.clearRect(0, 0, this.width, this.height);
    this.strokes.forEach((s) => drawStroke(this.baseCtx, s, this.pen));
  }

  // -- pointers ------------------------------------------------------------------

  down(e) {
    if (e.button > 0) return;
    if (e.pointerType === "pen") this.notePen();
    else if (e.pointerType === "touch" && penSeen) {
      if (Date.now() - this.lastPen > PALM_GUARD_MS) this.onIgnoredTouch?.();
      return;
    }
    if (this.active) return; // a second finger never draws
    e.preventDefault();
    try {
      this.live.setPointerCapture(e.pointerId);
    } catch { /* the pointer is already gone */ }
    this.rect = this.live.getBoundingClientRect();
    this.started ??= e.timeStamp;
    this.active = { id: e.pointerId, type: e.pointerType, points: [] };
    this.record(e);
  }

  notePen() {
    this.lastPen = Date.now();
    if (this.active?.type === "touch") this.active = null; // the palm landed first
    if (!penSeen) {
      penSeen = true;
      this.strokes = this.strokes.filter((s) => s.type !== "touch");
      this.redraw();
    }
    if (!this.strokes.length && !this.active) this.started = undefined;
  }

  move(e) {
    if (e.pointerType === "pen") this.lastPen = Date.now();
    if (e.pointerId !== this.active?.id) return;
    const events = e.getCoalescedEvents?.() || [];
    (events.length ? events : [e]).forEach((one) => this.record(one));
  }

  up(e) {
    if (e.pointerId !== this.active?.id) return;
    const { points, type } = this.active;
    this.active = null;
    points.type = type;
    this.strokes.push(points);
    drawStroke(this.baseCtx, points, this.pen);
    this.liveCtx.clearRect(0, 0, this.width, this.height);
    this.onChange?.();
  }

  record(e) {
    const { points } = this.active;
    const x = e.clientX - this.rect.left;
    const y = e.clientY - this.rect.top;
    const last = points.at(-1);
    if (last && Math.hypot(x - last[0], y - last[1]) < 0.4) return;
    const pressure = e.pointerType === "pen" && e.pressure > 0 ? e.pressure : 0.5;
    points.push([x, y, Math.max(0, Math.round(e.timeStamp - this.started)), pressure]);
    this.frame ||= requestAnimationFrame(() => {
      this.frame = 0;
      if (!this.liveCtx) return;
      this.liveCtx.clearRect(0, 0, this.width, this.height);
      if (this.active?.points.length) drawStroke(this.liveCtx, this.active.points, this.pen);
    });
  }

  /** While a pen is writing, a hand resting below must not scroll the page or press anything. */
  guardPalm(e) {
    const guarded = e.target.closest?.("button, a") ? PRESS_GUARD_MS : PALM_GUARD_MS;
    if (!penSeen || Date.now() - this.lastPen > guarded || !e.cancelable) return;
    const touch = e.changedTouches[0];
    if (touch.touchType === "stylus") return;
    if (e.type === "touchmove" || touch.clientY > this.live.getBoundingClientRect().top) e.preventDefault();
  }

  allowTouch() {
    penSeen = false;
  }

  // -- what was written -------------------------------------------------------------

  undo() {
    this.strokes.pop();
    this.changed();
  }

  clear() {
    this.strokes = [];
    this.changed();
  }

  changed() {
    if (!this.strokes.length) {
      this.started = undefined;
      this.layout();
    } else this.redraw();
    this.onChange?.();
  }

  /** Strokes with fewer points when a pen reported more than can be sent. */
  thinned() {
    let strokes = this.strokes;
    while (strokes.reduce((n, s) => n + s.length, 0) > MAX_POINTS) {
      strokes = strokes.map((s) => s.filter((_, i) => i % 2 === 0 || i === s.length - 1));
    }
    return strokes;
  }

  /** The finished word in the shape the server expects, leaving the canvas empty. */
  take(text) {
    const round = (v, places) => Number(v.toFixed(places));
    const item = {
      text, baseline: this.baseline, x_height: this.xHeight, pen: this.pen,
      strokes: this.thinned().map((s) => s.map(([x, y, t, p]) => [round(x, 1), round(y, 1), t, round(p, 3)])),
    };
    this.clear();
    return item;
  }
}
