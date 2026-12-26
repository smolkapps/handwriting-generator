// The page as it will come out, redrawn as things change. The last good page stays
// up until the next one is ready, and answers that arrive late are dropped.

import { t } from "./i18n.js";
import { api, isAbort } from "./api.js";
import { clamp, h, replace, setStyle } from "./dom.js";
import { button, chevron, problem } from "./ui.js";

const SHAPES = {
  letter: "8.5 / 11", a4: "210 / 297", a5: "148 / 210", "card-4x6": "6 / 4", "card-5x7": "5 / 7", auto: "8.5 / 11",
};
const TYPING_MS = 300;
const SLOW_MS = 1200;
const RETRY_MS = 8000;

export class PagePreview {
  /** `extra` is shown under the page, beside the page numbers. */
  constructor(extra) {
    this.page = 0;
    this.pages = 1;
    this.image = null;
    this.stage = h("div", { class: "page-stage", role: "group", "aria-label": t("Page") });
    this.zoom = button(t("Zoom in"), { kind: "quiet", onclick: () => this.zoomTo(!this.stage.classList.contains("zoomed")) });
    this.message = h("div", { class: "preview-message" });
    this.where = h("span", { role: "status" });
    this.previous = button(chevron("left"), { "aria-label": t("Previous page"), class: "btn plain square", onclick: () => this.turnTo(this.page - 1) });
    this.next = button(chevron("right"), { "aria-label": t("Next page"), class: "btn plain square", onclick: () => this.turnTo(this.page + 1) });
    this.busy = h("span", { class: "muted", role: "status" });
    this.turner = h("div", { class: "page-turner" }, this.previous, this.where, this.next);
    this.el = h("div", { class: "preview" }, this.stage, this.message, h("div", { class: "preview-foot" }, this.turner, this.zoom, extra, this.busy));
    this.showPages();
    this.offline = false;
    this.reconnected = () => { if (this.offline) this.update(this.options, { now: true }); };
    addEventListener("online", this.reconnected);
  }

  /** Draw `options` soon, or straight away when a control rather than typing changed. */
  update(options, { now = false } = {}) {
    this.options = options;
    clearTimeout(this.timer);
    this.timer = setTimeout(() => this.draw(), now ? 0 : TYPING_MS);
  }

  turnTo(page) {
    this.page = clamp(page, 0, this.pages - 1);
    this.showPages();
    this.update(this.options, { now: true });
  }

  async draw() {
    this.request?.abort();
    clearTimeout(this.slow);
    if (!this.options.text.trim()) {
      this.blank();
      return;
    }
    const request = new AbortController();
    this.request = request;
    this.slow = setTimeout(() => { this.busy.textContent = t("Updating"); }, SLOW_MS);
    try {
      const { blob, headers } = await api.render({ ...this.options, page_index: this.page }, request.signal);
      const pages = Number(headers.get("X-Page-Count")) || 1;
      if (this.page >= pages) { // the text got shorter and this page no longer exists
        this.pages = pages;
        this.turnTo(pages - 1);
        return;
      }
      const url = URL.createObjectURL(blob);
      const image = h("img", { src: url, alt: t("Page {current} of your text", { current: this.page + 1 }) });
      await image.decode();
      if (this.request !== request) {
        URL.revokeObjectURL(url);
        return;
      }
      this.show(image, url);
      this.pages = pages;
      this.showPages();
    } catch (error) {
      if (isAbort(error) || this.request !== request) return;
      this.quick();
      if (error.status === 429) {
        this.timer = setTimeout(() => this.draw(), (error.retryAfter || 2) * 1000);
        return;
      }
      const already = this.offline && error.status === 0; // screen readers would read it out again
      this.offline = error.status === 0;
      if (this.offline) this.timer = setTimeout(() => this.draw(), RETRY_MS);
      if (!already) replace(this.message, problem(error, error.temporary ? () => this.update(this.options, { now: true }) : null));
    }
  }

  /** Letters are too small to judge when a whole page fits a phone. */
  zoomTo(on) {
    this.stage.classList.toggle("zoomed", on);
    this.stage.tabIndex = on ? 0 : -1; // so the arrow keys can move around the page
    this.zoom.textContent = on ? t("Zoom out") : t("Zoom in");
  }

  quick() {
    clearTimeout(this.slow);
    this.busy.textContent = "";
  }

  show(image, url) {
    this.quick();
    this.offline = false;
    const shape = image ? `${image.naturalWidth} / ${image.naturalHeight}` : SHAPES[this.options.page];
    const [wide, tall] = shape.split(" / ").map(Number);
    setStyle(this.stage, { "--shape": shape, "--ratio": String(wide / tall) });
    this.stage.replaceChildren(...(image ? [image] : []));
    this.message.replaceChildren();
    if (this.url) URL.revokeObjectURL(this.url);
    this.url = url;
  }

  blank() {
    this.request = null;
    this.page = 0;
    this.pages = 1;
    this.show(null, null);
    this.zoomTo(false);
    this.showPages();
  }

  showPages() {
    this.turner.hidden = this.pages < 2;
    this.zoom.hidden = !this.url;
    this.where.textContent = t("Page {current} of {total}", { current: this.page + 1, total: this.pages });
    this.previous.disabled = this.page === 0;
    this.next.disabled = this.page >= this.pages - 1;
    this.onPages?.(this.pages);
  }

  destroy() {
    removeEventListener("online", this.reconnected);
    clearTimeout(this.timer);
    clearTimeout(this.slow);
    this.request?.abort();
    if (this.url) URL.revokeObjectURL(this.url);
  }
}
