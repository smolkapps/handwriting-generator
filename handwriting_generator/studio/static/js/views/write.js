// Type something and get it on a page in a chosen handwriting.

import { api } from "../api.js";
import { h, replace, setStyle } from "../dom.js";
import {
  canBeDrawn, canBeLearned, charName, facts, isUsable, notLearned, specimen, wordsToWrite,
} from "../handwriting.js";
import { PagePreview } from "../page-preview.js";
import { link } from "../router.js";
import { canShare, offerShare, saveFile } from "../save-file.js";
import { device, session } from "../session.js";
import {
  button, chevron, choices, field, openDialog, slider, toast, toastError, whileBusy,
} from "../ui.js";

const PAGES = [
  ["letter", "US Letter"], ["a4", "A4"], ["a5", "A5"], ["card-4x6", "Card, 6 \u00d7 4 in, wide"],
  ["card-5x7", "Card, 5 \u00d7 7 in, tall"], ["auto", "One long page"],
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
  const gone = state.hand && !hands.some((one) => one.id === state.hand);
  state.hand = hand?.id || null;

  const most = session.me.limits.text_chars;
  const again = button("Change the letter shapes", { kind: "quiet", onclick: () => change({ seed: newSeed() }) });
  const preview = new PagePreview(again);
  const remember = () => device.set("page", state);
  const draw = (now) => {
    if ([...state.text].length <= most) preview.update({ ...state }, { now }); // otherwise the notice says what to do
  };
  const change = (changes, now = true) => {
    Object.assign(state, changes);
    remember();
    draw(now);
  };

  // -- text -----------------------------------------------------------------------------

  const notice = h("div", { class: "text-notice", "aria-live": "polite" });
  const area = h("textarea", {
    class: "main-text", rows: 9, value: state.text,
    oninput: () => { change({ text: area.value }, false); showNotice(); },
  });

  let noticed = "";
  function showNotice() {
    const size = [...area.value].length;
    const names = (chars) => {
      const all = [...new Set(chars.map(charName))];
      return `${all.slice(0, 12).join(", ")}${all.length > 12 ? ` and ${all.length - 12} more` : ""}`;
    };
    const gaps = hand ? notLearned(hand, area.value) : [];
    const borrowed = names(gaps.filter(canBeLearned));
    const always = hand ? names(gaps.filter((c) => canBeDrawn(c) && !canBeLearned(c))) : "";
    const lost = names([...new Set(area.value)].filter((c) => /[^\s\p{C}\p{M}]/u.test(c) && !canBeDrawn(c)));
    const wanted = hand ? wordsToWrite(hand, area.value) : [];
    const now = `${hand?.id} ${borrowed} ${always} ${lost} ${wanted.join(" ")} ${size > most && size}`;
    if (now === noticed) return; // screen readers would read it out again
    noticed = now;
    replace(notice,
      !usable.length && h("p", {}, "This is a built-in style. ", h("a", { href: link("new") }, "Add your own handwriting")),
      size > most && h("p", { class: "field-error" },
        `This is ${size.toLocaleString()} characters. The most that fits is ${most.toLocaleString()}.`),
      borrowed && h("p", { class: "gaps" },
        h("span", {}, `Not in ${hand.name} yet: ${borrowed}. The page uses a built-in style for them.`),
        hand.writer && wanted.length > 0 && h("a", { href: link("hands", hand.id, "add") }, "Add writing"),
        !hand.writer && wanted.length > 0 && h("a", {
          href: `${link("hands", hand.id, "add", "screen")}?${new URLSearchParams({ words: wanted.join(" ") })}`,
        }, `Write ${wanted.length === 1 ? "a word" : `${wanted.length} words`} to add them`)),
      always && h("p", {}, `Always in the built-in style: ${always}.`),
      lost && h("p", {}, `Left out because they can\u2019t be drawn: ${lost}.`));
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
      field("Page size", page),
      choices("Paper", PAPERS, state.paper, (paper) => change({ paper })),
      inks,
      range("Writing size", "size", 0.5, 2.5),
      range("Letter variation", "variation", 0, 2),
      h("details", { class: "more" }, h("summary", {}, "More options"),
        range("Line spacing", "line_spacing", 0.7, 2),
        range("Margins", "margin", 0, 2),
        h("div", { class: "check-field" }, clear, h("label", { for: "transparent" }, "Transparent background in PNG files")),
        button("Reset size and spacing", {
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
        if ([...state.text].length > most) { area.focus(); return undefined; } // the notice under it says why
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
  const png = fileButton("Download PNG", "png", (file) => saveFile(file, file.name));
  // A PDF has every page, but a PNG can only be one of them.
  preview.onPages = (pages) => { replace(png, pages > 1 ? "Download this page as PNG" : "Download PNG"); };
  const files = h("div", { class: "actions" },
    fileButton("Download PDF", "pdf", (file) => saveFile(file, file.name), "primary"),
    png,
    canShare(sample) && fileButton("Share", "pdf", offerShare));

  // -- page ---------------------------------------------------------------------------------------------

  const wide = matchMedia("(min-width: 760px) and (min-height: 501px)");
  const settings = h("details", { class: "settings", open: wide.matches }, h("summary", {}, "Page, paper and ink"), settingsBody);
  const onWide = () => { settings.open = wide.matches || settings.open; };
  wide.addEventListener("change", onWide);

  showHand();
  showNotice();
  draw(true);

  return {
    title: "Write",
    // A keyboard is right there on a laptop; on a phone it would cover the screen.
    mounted: () => {
      if (matchMedia("(pointer: fine)").matches && !state.text) area.focus({ preventScroll: true });
      if (gone) toast(`That handwriting isn\u2019t here any more. This page uses ${hand ? hand.name : "a built-in style"}.`);
    },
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
