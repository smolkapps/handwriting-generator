// Go through words one by one: is this what it says, and are the letters split in the right places?

import { reason as localizedReason, t } from "../i18n.js";
import { api, urls } from "../api.js";
import { deleteWithUndo, finishDeletes } from "../delete-word.js";
import { clamp, h, replace } from "../dom.js";
import { charName, count, isUsable } from "../handwriting.js";
import { link } from "../router.js";
import { SplitEditor } from "../split-editor.js";
import { announce, button, field, linkButton, pageHead, toast, whileBusy } from "../ui.js";

const PAGE = 200;
const DOUBLE_TAP_MS = 300;
const USE = t("Use this word");
export const HOW_TO_CHECK = t("Each line must pass between two letters. Drag the dot under a line to move it. ")
  + t("If a letter is cut off, or there is a piece of another word, delete the word.");
const USUAL = "Check where the letters split."; // why nearly every word is here, and what the help already says

/** All of them at once: confirming a word takes it off the server's list, which would shift later pages. */
async function everyWord(id, filter) {
  const words = [];
  for (;;) {
    const page = await api.words(id, { ...filter, offset: words.length, limit: PAGE });
    words.push(...page.words);
    if (!page.words.length || words.length >= page.total) return words;
  }
}

/** Words still to check, or every word with a certain letter when one is asked for. */
export async function checkView({ id }, { letter = "", word: startAt = "" }) {
  const hand = await api.hand(id);
  const filter = letter ? { letter } : { status: "review" };
  const words = await everyWord(id, filter);
  let position = Math.max(0, words.findIndex((w) => w.id === startAt));
  let editor = null;
  let shownAt = 0;

  const back = { label: hand.name, href: link("hands", id) };
  const progress = h("p", { class: "check-progress muted" });
  const reason = h("p", { class: "check-reason" });
  const stage = h("div", { class: "check-stage" });
  const input = h("input", {
    type: "text", maxlength: 40, autocomplete: "off", autocapitalize: "off", spellcheck: "false",
    oninput: () => { retype(); },
    onkeydown: (e) => { if (e.key === "Enter") { e.preventDefault(); confirm(); } },
  });
  const text = field(t("This says"), input);
  const good = button(USE, { kind: "primary", onclick: () => confirm() });
  const remove = button(t("Delete word"), { onclick: () => removeWord() });
  const previous = button(t("Previous"), { onclick: () => show(position - 1) });
  const skip = button(t("Skip"), { onclick: () => show(position + 1) });

  const working = h("div", { class: "check" },
    h("div", { class: "check-head" }, progress, h("div", { class: "actions" }, previous, skip)),
    h("p", { class: "check-help" }, HOW_TO_CHECK),
    reason, stage, text,
    h("div", { class: "actions sticky-actions" }, good, remove));
  const el = h("div", { class: "page" },
    pageHead(letter ? t("Words with {letter}", { letter: charName(letter) }) : t("Check words"), { back }), working);

  function show(index) {
    position = index;
    if (position >= words.length) {
      finished();
      return;
    }
    const word = words[position];
    if (!working.isConnected) replace(el, pageHead(letter ? t("Words with {letter}", { letter: charName(letter) }) : t("Check words"), { back }), working);
    open(word);
    progress.textContent = t("{current} of {total}", { current: position + 1, total: words.length });
    previous.disabled = position === 0;
    announce(t("{word}, {current} of {total}", { word: word.text, current: position + 1, total: words.length }));
    for (const ahead of words.slice(position + 1, position + 3)) new Image().src = urls.ink(id, ahead.id);
  }

  function open(word) {
    shownAt = Date.now();
    reason.textContent = word.status === "review" && word.reason !== USUAL ? localizedReason(word.reason) : "";
    input.value = word.text;
    text.showError("");
    replace(good, USE);
    editor = new SplitEditor(id, word);
    stage.replaceChildren(editor.el);
  }

  // -- changing the text ----------------------------------------------------------------

  const typed = () => input.value.trim();

  function retype() {
    text.showError("");
    const fits = [...typed()].length === editor.letters.length;
    if (fits) editor.relabel(typed());
    replace(good, fits || !typed() ? USE : t("Find its letters again"));
  }

  /**
   * A different number of letters needs new splits, which the server works out. That also saves the word as
   * checked, so it only ever happens from the button, never by leaving the field.
   */
  async function splitAgain() {
    const word = words[position];
    const now = typed();
    if (!word || !now || [...now].length === [...word.text].length) return true;
    if (/\s/.test(now)) {
      text.showError(t("Check one word at a time, without spaces."));
      return false;
    }
    try {
      const updated = await whileBusy(good, t("Splitting"), () => api.saveWord(id, word.id, { text: now }));
      if (!updated) return false;
      words[words.indexOf(word)] = updated;
      if (words[position] === updated) {
        open(updated);
        reason.textContent = t("Saved. The lines have moved, so check them.");
      }
      return true;
    } catch (error) {
      text.showError(error.message);
      return false;
    }
  }

  // -- deciding ------------------------------------------------------------------------------

  async function confirm() {
    if (Date.now() - shownAt < DOUBLE_TAP_MS) return; // the second half of a double tap isn't about this word
    const word = words[position];
    const now = typed();
    if (!now) {
      text.showError(t("Type the word this ink says, or delete it."));
      return;
    }
    if ([...now].length !== [...word.text].length) {
      await splitAgain(); // stay here so the new lines can be looked at
      return;
    }
    const changes = {};
    if (now !== word.text) changes.text = now;
    if (editor.changed || changes.text) changes.cuts = editor.cuts.map((c) => Number(c.toFixed(2)));
    const at = position;
    const edited = editor;
    words[at] = { ...word, text: now, cuts: edited.cuts, status: "ok", reason: "" };
    show(at + 1);
    try {
      words[at] = await api.saveWord(id, word.id, Object.keys(changes).length ? changes : { status: "ok" });
    } catch (error) {
      words[at] = { ...words[at], status: "review", reason: t("Not saved. {error}", { error: error.message }) };
      toast(t("“{word}” wasn’t saved. {error}", { word: now, error: error.message }), {
        stay: true, action: { label: t("Go back to it"), run: () => show(words.findIndex((w) => w.id === word.id)) },
      });
    }
  }

  function removeWord() {
    const at = position;
    const [word] = words.splice(at, 1);
    show(at);
    deleteWithUndo(id, word, () => {
      words.splice(at, 0, word);
      show(at);
    });
  }

  async function finished() {
    const left = words.filter((w) => w.status === "review").length;
    const lead = !words.length
      ? t("There is nothing to check.")
      : left ? t("{words} skipped. They won’t be used until they are checked.", { words: count(left, "word") }) : t("There is nothing left to check.");
    replace(el, pageHead(letter ? t("Words with {letter}", { letter: charName(letter) }) : t("Check words"), { back }),
      h("p", { class: "lead" }, lead),
      h("div", { class: "actions" },
        left ? button(t("Go back to them"), { kind: "primary", onclick: () => show(words.findIndex((w) => w.status === "review")) })
          : isUsable(hand) && linkButton("Make a page", `${link("write")}?hand=${encodeURIComponent(id)}`, { kind: "primary" }),
        linkButton(t("Back to {name}", { name: hand.name }), link("hands", id))));
    el.querySelector("h1").focus();
  }

  show(clamp(position, 0, words.length));
  return {
    title: t("Check words"),
    el,
    leave: () => { finishDeletes(); },
  };
}
