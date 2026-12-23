// Go through words one by one: is this what it says, and are the letters split in the right places?

import { api, urls } from "../api.js";
import { clamp, h, replace } from "../dom.js";
import { charName, count, isUsable } from "../handwriting.js";
import { link } from "../router.js";
import { SplitEditor } from "../split-editor.js";
import { announce, button, field, linkButton, pageHead, toast, whileBusy } from "../ui.js";

const PAGE = 200;
const UNDO_MS = 8000;
const DOUBLE_TAP_MS = 300;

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
  const deleting = new Map(); // word id -> timer, so a delete can be taken back

  const back = { label: hand.name, href: link("hands", id) };
  const progress = h("p", { class: "check-progress muted" });
  const reason = h("p", { class: "check-reason" });
  const stage = h("div", { class: "check-stage" });
  const input = h("input", {
    type: "text", maxlength: 40, autocomplete: "off", autocapitalize: "off", spellcheck: "false",
    oninput: () => { retype(); },
    onkeydown: (e) => { if (e.key === "Enter") { e.preventDefault(); confirm(); } },
    onchange: () => splitAgain(),
  });
  const text = field("This says", input);
  const good = button("Looks right", { kind: "primary", onclick: () => confirm() });
  const remove = button("Delete", { onclick: () => removeWord() });
  const previous = button("Previous", { onclick: () => show(position - 1) });
  const skip = button("Skip", { onclick: () => show(position + 1) });

  const working = h("div", { class: "check" },
    h("div", { class: "check-head" }, progress, h("div", { class: "actions" }, previous, skip)),
    reason, stage, text,
    h("div", { class: "actions sticky-actions" }, good, remove));
  const el = h("div", { class: "page" },
    pageHead(letter ? `Words with ${charName(letter)}` : "Check words", { back }), working);

  function show(index) {
    position = index;
    if (position >= words.length) {
      finished();
      return;
    }
    const word = words[position];
    if (!working.isConnected) replace(el, pageHead(letter ? `Words with ${charName(letter)}` : "Check words", { back }), working);
    open(word);
    progress.textContent = `${position + 1} of ${words.length}`;
    previous.disabled = position === 0;
    announce(`${word.text}, ${position + 1} of ${words.length}`);
    for (const ahead of words.slice(position + 1, position + 3)) new Image().src = urls.ink(id, ahead.id);
  }

  function open(word) {
    shownAt = Date.now();
    reason.textContent = word.status === "review" ? word.reason || "Check where the letters split." : "";
    input.value = word.text;
    text.showError("");
    editor = new SplitEditor(id, word);
    stage.replaceChildren(editor.el);
  }

  // -- changing the text ----------------------------------------------------------------

  const typed = () => input.value.trim();

  function retype() {
    text.showError("");
    if ([...typed()].length === editor.letters.length) editor.relabel(typed());
  }

  /** A different number of letters needs new splits, which the server works out. */
  async function splitAgain() {
    const word = words[position];
    const now = typed();
    if (!word || !now || [...now].length === [...word.text].length) return true;
    if (/\s/.test(now)) {
      text.showError("Check one word at a time, without spaces.");
      return false;
    }
    try {
      const updated = await whileBusy(good, "Splitting", () => api.saveWord(id, word.id, { text: now }));
      if (!updated) return false;
      words[words.indexOf(word)] = updated;
      if (words[position] === updated) {
        open(updated);
        reason.textContent = "The letters were split again. Check the lines.";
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
      text.showError("Type the word this ink says, or delete it.");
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
      words[at] = { ...words[at], status: "review", reason: `Not saved. ${error.message}` };
      toast(`\u201c${now}\u201d wasn\u2019t saved. ${error.message}`, {
        stay: true, action: { label: "Go back to it", run: () => show(words.findIndex((w) => w.id === word.id)) },
      });
    }
  }

  function removeWord() {
    const at = position;
    const [word] = words.splice(at, 1);
    const timer = setTimeout(() => reallyDelete(word), UNDO_MS);
    deleting.set(word.id, { word, timer });
    show(at);
    toast(`Deleted \u201c${word.text}\u201d.`, {
      action: {
        label: "Undo",
        run: () => {
          clearTimeout(timer);
          deleting.delete(word.id);
          words.splice(at, 0, word);
          show(at);
        },
      },
    });
  }

  async function reallyDelete(word) {
    deleting.delete(word.id);
    try {
      await api.deleteWord(id, word.id);
    } catch (error) {
      if (error.code !== "not_found") toast(`\u201c${word.text}\u201d wasn\u2019t deleted. ${error.message}`, { stay: true });
    }
  }

  function flushDeletes() {
    for (const { word, timer } of deleting.values()) {
      clearTimeout(timer);
      reallyDelete(word);
    }
  }

  async function finished() {
    const left = words.filter((w) => w.status === "review").length;
    const lead = !words.length
      ? "There is nothing to check."
      : left ? `${count(left, "word")} skipped. They won\u2019t be used until they are checked.` : "Every word has been looked at.";
    replace(el, pageHead(letter ? `Words with ${charName(letter)}` : "Check words", { back }),
      h("p", { class: "lead" }, lead),
      h("div", { class: "actions" },
        left ? button("Go back to them", { kind: "primary", onclick: () => show(words.findIndex((w) => w.status === "review")) })
          : isUsable(hand) && linkButton("Write something", `${link("write")}?hand=${encodeURIComponent(id)}`, { kind: "primary" }),
        linkButton(`Back to ${hand.name}`, link("hands", id))));
    el.querySelector("h1").focus();
  }

  addEventListener("pagehide", flushDeletes);
  show(clamp(position, 0, words.length));
  return {
    title: "Check words",
    el,
    leave: () => { removeEventListener("pagehide", flushDeletes); flushDeletes(); },
  };
}
