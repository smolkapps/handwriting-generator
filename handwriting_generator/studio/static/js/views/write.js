// Type something and get it on a page in a chosen handwriting.

import { api } from "../api.js";
import { h, replace, setStyle } from "../dom.js";
import { charName, facts, isUsable, notLearned, specimen } from "../handwriting.js";
import { PagePreview } from "../page-preview.js";
import { link } from "../router.js";
import { canShare, offerShare, saveFile } from "../save-file.js";
import { device, session } from "../session.js";
import {
  button, chevron, choices, field, openDialog, slider, toastError, whileBusy,
} from "../ui.js";

const PAGES = [
  ["letter", "US Letter"], ["a4", "A4"], ["a5", "A5"], ["card-4x6", "Card, 4 \u00d7 6 in"],
  ["card-5x7", "Card, 5 \u00d7 7 in"], ["auto", "As long as the text"],
];
const PAPERS = [["plain", "Plain"], ["lined", "Lined"], ["grid", "Grid"], ["cream", "Cream"]];
const INKS = [
  ["#1b2a6b", "Blue-black"], ["#1a1a1c", "Black"], ["#1f4fc4", "Blue"], ["#1d5c3f", "Green"], ["#a3222a", "Red"],
];

const usesLetterPaper = () => /-(US|CA|MX|PH|CL|CO)\b/i.test(navigator.language);
const newSeed = () => 1 + Math.floor(Math.random() * 1e9);
const NATURAL = { size: 1, variation: 1, line_spacing: 1, margin: 1, transparent: false };
const percent = (v) => (v === 1 ? "Natural" : `${Math.round(v * 100)}%`);

export async function writeView(_, { hand: asked } = {}) {
  const hands = await api.hands();
  const state = {
    text: "", hand: null, page: usesLetterPaper() ? "letter" : "a4", paper: "plain", ink: INKS[0][0],
    ...NATURAL, seed: newSeed(), ...device.get("page", {}),
  };
  const usable = hands.filter((hand) => hand.words > 0);
  if (asked) {
    state.hand = asked;
    history.replaceState(null, "", link("write"));
  }
  let hand = usable.find((one) => one.id === state.hand) || usable.find(isUsable) || usable[0] || null;
  state.hand = hand?.id || null;

  const again = button("Write it again", { kind: "quiet", onclick: () => change({ seed: newSeed() }) });
  const preview = new PagePreview(again);
  const remember = () => device.set("page", state);
  const change = (changes, now = true) => {
    Object.assign(state, changes);
    remember();
    preview.update({ ...state }, { now });
  };

  // -- text -----------------------------------------------------------------------------

  const most = session.me.limits.text_chars;
  const notice = h("div", { class: "text-notice", "aria-live": "polite" });
  const area = h("textarea", {
    class: "main-text", rows: 9, value: state.text,
    oninput: () => { change({ text: area.value }, false); showNotice(); },
  });

  let noticed = "";
  function showNotice() {
    const size = [...area.value].length;
    const gaps = hand ? [...new Set(notLearned(hand, area.value).map(charName))] : [];
    const now = `${hand?.id} ${gaps.join("")} ${size > most && size}`;
    if (now === noticed) return; // screen readers would read it out again
    noticed = now;
    replace(notice,
      !usable.length && h("p", {}, "This is a built-in style. ", h("a", { href: link("new") }, "Add your own handwriting")),
      size > most && h("p", { class: "field-error" },
        `This is ${size.toLocaleString()} characters. The most that fits is ${most.toLocaleString()}.`),
      gaps.length > 0 && h("p", { class: "gaps" },
        h("span", {}, `Missing from ${hand.name}: ${gaps.slice(0, 12).join(", ")}${
          gaps.length > 12 ? ` and ${gaps.length - 12} more` : ""}.`),
        h("a", { href: link("hands", hand.id, "add") }, "Add writing")));
  }

  // -- handwriting ------------------------------------------------------------------------

  const picker = h("button", { type: "button", class: "hand-picker", "aria-haspopup": "dialog", onclick: chooseHand });

  const handLabel = (one) => (one
    ? [h("span", { class: "hand-ink" }, specimen(one, { size: "picker", alt: "" })), h("span", { class: "hand-name" }, one.name)]
    : [h("span", { class: "hand-name" }, "Built-in handwriting")]);

  function showHand() {
    replace(picker, h("span", { class: "visually-hidden" }, "Handwriting: "), h("span", { class: "picker-hand" }, handLabel(hand)), chevron("right"));
  }

  function chooseHand() {
    const rows = [...usable, null];
    const dialog = openDialog("Handwriting", h("ul", { class: "pick-list" }, rows.map((one) => h("li", {},
      h("button", {
        type: "button", class: "pick", "aria-pressed": String(one?.id === hand?.id),
        onclick: () => {
          hand = one;
          change({ hand: one?.id || null });
          showHand();
          showNotice();
          dialog.close();
        },
      }, handLabel(one), one && h("span", { class: "muted" }, facts(one)))))),
    { actions: [h("a", { class: "btn plain", href: link("new"), onclick: () => dialog.close() }, "New handwriting")] });
  }

  // -- page settings ----------------------------------------------------------------------------

  const page = h("select", { onchange: () => change({ page: page.value }) },
    PAGES.map(([value, label]) => h("option", { value, selected: value === state.page }, label)));

  function buildSettings() {
    const inkName = h("span", { class: "muted" });
    const nameInk = () => { inkName.textContent = INKS.find(([v]) => v === state.ink)?.[1] || "Your own color"; };
    const custom = h("input", {
      type: "color", class: "color", "aria-label": "Another ink color", value: state.ink,
      oninput: () => {
        inks.querySelectorAll("input[type=radio]").forEach((r) => { r.checked = false; });
        custom.parentElement.classList.add("chosen");
        setStyle(custom.parentElement, { "--swatch": custom.value });
        change({ ink: custom.value }, false);
        nameInk();
      },
    });
    const swatch = (color) => setStyle(h("span", { class: "swatch" }), { "--swatch": color });
    const inks = choices("Ink", INKS.map(([value, label]) => [value, label, swatch(value)]), state.ink, (ink) => {
      custom.parentElement.classList.remove("chosen");
      change({ ink });
      nameInk();
    }, { className: "swatches" });
    inks.querySelector("legend").append(" ", inkName);
    inks.querySelector(".choice-row").append(setStyle(h("span", {
      class: `custom-ink ${INKS.some(([v]) => v === state.ink) ? "" : "chosen"}`,
    }, custom), { "--swatch": state.ink }));
    nameInk();

    const clear = h("input", {
      type: "checkbox", id: "transparent", checked: state.transparent,
      onchange: () => change({ transparent: clear.checked }),
    });
    const range = (label, key, min, max) => slider(label, {
      min, max, step: 0.05, value: state[key], describe: percent, onchange: (v) => change({ [key]: v }, false),
    });
    return [
      field("Page", page),
      choices("Paper", PAPERS, state.paper, (paper) => change({ paper })),
      inks,
      range("Size", "size", 0.5, 2.5),
      range("Variation", "variation", 0, 2),
      h("details", { class: "more" }, h("summary", {}, "More options"),
        range("Line spacing", "line_spacing", 0.7, 2),
        range("Margins", "margin", 0, 2),
        h("div", { class: "check-field" }, clear, h("label", { for: "transparent" }, "Leave out the paper in PNG files")),
        button("Back to natural", {
          onclick: () => { change({ ...NATURAL }); replace(settingsBody, buildSettings()); settingsBody.querySelector("details").open = true; },
        })),
    ];
  }
  const settingsBody = h("div", { class: "settings-body" });
  replace(settingsBody, buildSettings());

  // -- files -------------------------------------------------------------------------------------------

  async function makeFile(format) {
    const { blob } = await api.export({ ...state, page_index: preview.page, format });
    return new File([blob], `${firstWords(state.text)}.${format}`, { type: blob.type });
  }

  const fileButton = (label, format, deliver, kind) => {
    const btn = button(label, {
      kind,
      onclick: () => {
        if (!state.text.trim()) { area.focus(); noticed = ""; replace(notice, h("p", {}, "Type something first.")); return undefined; }
        return whileBusy(btn, "Making it", async () => {
          try {
            await deliver(await makeFile(format));
          } catch (error) {
            toastError(error);
          }
        });
      },
    });
    return btn;
  };
  const sample = new File(["x"], "page.pdf", { type: "application/pdf" });
  const files = h("div", { class: "actions" },
    fileButton("Download PDF", "pdf", (file) => saveFile(file, file.name), "primary"),
    fileButton("PNG", "png", (file) => saveFile(file, file.name)),
    canShare(sample) && fileButton("Share", "pdf", offerShare));

  // -- page ---------------------------------------------------------------------------------------------

  const wide = matchMedia("(min-width: 760px)");
  const settings = h("details", { class: "settings", open: wide.matches }, h("summary", {}, "Page, paper and ink"), settingsBody);
  const onWide = () => { settings.open = wide.matches || settings.open; };
  wide.addEventListener("change", onWide);

  showHand();
  showNotice();
  preview.update({ ...state }, { now: true });

  return {
    title: "Write",
    // A keyboard is right there on a laptop; on a phone it would cover the screen.
    mounted: () => { if (matchMedia("(pointer: fine)").matches && !state.text) area.focus({ preventScroll: true }); },
    leave: () => { preview.destroy(); wide.removeEventListener("change", onWide); },
    el: h("div", { class: "write-page" },
      h("h1", { class: "visually-hidden", tabindex: "-1" }, "Write"),
      h("div", { class: "write-text" }, picker, field("Text", area), notice),
      h("section", { class: "write-preview", "aria-label": "Preview" }, preview.el, files),
      settings),
  };
}

/** A file name from the start of the text, so downloads can be told apart. */
function firstWords(text) {
  return text.trim().split(/\s+/).slice(0, 5).join(" ").replace(/[^\p{L}\p{N} '-]+/gu, "").slice(0, 50).trim() || "Handwriting";
}
