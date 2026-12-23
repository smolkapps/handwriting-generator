// Write prompted words on the screen, one at a time.

import { api } from "../api.js";
import { h, replace } from "../dom.js";
import { count, isUsable, missingGroups } from "../handwriting.js";
import { InkCanvas, thumbnail } from "../ink-canvas.js";
import { strokeQueue } from "../stroke-queue.js";
import { announce, button, openDialog, problem, toast, toastError } from "../ui.js";
import { phoneButton } from "./phone-link.js";

const REOFFER_AFTER = 3; // words to write before a skipped one comes back
const GOOD_START = 20; // words, for several different examples of the common letters

/** `wanted` are words to ask for first, because a page being written needs their letters. */
export async function screenWriting({ hand: opened, wanted = [], showResult }) {
  let hand = opened;
  const queue = strokeQueue(hand.id);
  queue.source = null; // words from now on count as one session
  const written = []; // { item, status, words, reason }
  const total = { added: [], skipped: [] };
  const again = []; // { text, reason, after }
  const passed = new Set(queue.items.map((item) => item.text));
  let upcoming = [];
  let current = null;
  let noMore = false;
  let retry;
  let needed = []; // those of the wanted words that fit this screen
  let asking = null; // the request for more words, so a slow one isn't sent twice

  // -- controls -------------------------------------------------------------------

  const word = h("p", { class: "prompt-word" });
  const note = h("div", { class: "prompt-note" });
  const undo = button("Undo", { onclick: () => canvas.undo() });
  const clear = button("Clear", { onclick: () => canvas.clear() });
  const skip = button("Skip", { onclick: () => { passed.add(current.text); canvas.clear(); showProgress(); advance(); } });
  const next = button("Next", { kind: "primary", onclick: finishWord });
  const ignored = h("p", { class: "touch-note" });
  const progress = h("p", { class: "muted" });
  const status = h("div", { class: "save-status" });
  const missing = h("div", { class: "missing" });
  const strip = h("ul", { class: "ink-strip" });
  const done = button("Done", { onclick: finish });

  const canvas = new InkCanvas({
    onChange: updateControls,
    onIgnoredTouch: () => {
      if (ignored.childNodes.length) return;
      replace(ignored, "Touch is off because you used a pencil. ", button("Write with a finger", {
        kind: "quiet", onclick: () => { canvas.allowTouch(); replace(ignored); },
      }));
    },
  });

  function updateControls() {
    undo.disabled = canvas.empty;
    clear.disabled = canvas.empty;
    next.disabled = canvas.empty || !current;
    skip.disabled = !current;
  }

  // -- prompts ----------------------------------------------------------------------

  const offered = () => [...passed, ...[current, ...upcoming, ...again].filter(Boolean).map((p) => p.text)];

  function fetchWords() {
    asking ||= (async () => {
      const words = await api.prompts(hand.id, {
        count: 8, max_letters: canvas.maxLetters, skip: offered().slice(-200).join(" "),
      });
      const known = offered(); // more may have been written while this was on its way
      const fresh = words.filter((text) => !known.includes(text));
      noMore = fresh.length === 0;
      upcoming.push(...fresh.map((text) => ({ text })));
    })().finally(() => { asking = null; });
    return asking;
  }

  async function advance() {
    clearTimeout(retry);
    current = null;
    again.forEach((p) => { p.after -= 1; });
    if (!upcoming.length && !noMore) {
      showPrompt();
      try {
        await fetchWords();
      } catch (error) {
        replace(note, problem(error, advance));
        if (error.temporary) retry = setTimeout(reconnected, 8000);
        return;
      }
    }
    const due = again.findIndex((p) => p.after <= 0 || !upcoming.length);
    current = due >= 0 ? again.splice(due, 1)[0] : upcoming.shift() || null;
    showPrompt();
    if (upcoming.length < 3 && !noMore) fetchWords().catch(() => { /* asked again when the list runs out */ });
  }

  function showPrompt() {
    canvas.live.setAttribute("aria-label", current ? `Write \u201c${current.text}\u201d here` : "Writing area");
    if (current) {
      word.textContent = current.text;
      note.textContent = `${current.reason ? `Not learned. ${current.reason} ` : ""}${howToWrite()}`;
      announce(`Write ${current.text}`);
    } else if (noMore) {
      word.textContent = "All done";
      note.textContent = "There are no more words to write.";
    } else {
      word.textContent = "\u00a0";
      note.textContent = "Getting the next word";
    }
    updateControls();
  }

  /** Says outright that the big word is the one to copy, which "write it" left open. */
  function howToWrite() {
    const joined = hand.style === "cursive" ? " with the letters joined" : "";
    return hand.writer
      ? `Ask ${hand.writer} to write this word in the box${joined}.`
      : `Write this word in the box${joined}, the way you normally write.`;
  }

  // -- saving -------------------------------------------------------------------------

  function finishWord() {
    if (canvas.empty || !current) return;
    const item = canvas.take(current.text);
    passed.add(current.text);
    written.unshift({ item, status: "saving" });
    queue.add(item);
    showWritten();
    advance();
  }

  function onSaved({ detail: { item, result } }) {
    const entry = written.find((w) => w.item === item);
    total.added.push(...result.added);
    if (result.hand) hand = { ...hand, ...result.hand };
    const [skipped] = result.skipped;
    if (skipped) {
      if (entry) Object.assign(entry, { status: "skipped", reason: skipped.reason });
      if (!again.some((p) => p.text === item.text)) again.push({ ...skipped, after: REOFFER_AFTER });
      if (!current && noMore) advance();
    } else if (entry) Object.assign(entry, { status: "saved", words: result.added });
    showWritten();
    showMissing();
  }

  function showStatus() {
    const waiting = queue.items.length;
    const said = queue.trouble && `${waiting} ${queue.trouble.message}`;
    if (said === status.dataset.said) return; // screen readers would read it out again
    if (said) status.dataset.said = said;
    else delete status.dataset.said;
    if (said) {
      replace(status, h("div", { class: "problem", role: "alert" },
        h("p", {}, `${count(waiting, "word")} not saved yet. ${queue.trouble.message}${
          queue.kept ? " They are kept on this device." : ""}`),
        button("Try again", { onclick: () => queue.retry() }),
        !queue.error.temporary && button("Discard", { kind: "quiet", onclick: discard })));
    } else replace(status);
  }

  function discard() {
    const lost = new Set(queue.items);
    written.splice(0, written.length, ...written.filter((w) => !lost.has(w.item)));
    queue.discard();
    showWritten();
  }

  function showWritten() {
    replace(strip, written.slice(0, 24).map((entry) => h("li", {}, h("button", {
      type: "button", class: `written ${entry.status}`,
      "aria-label": `${entry.item.text}${entry.status === "skipped" ? ", not learned" : ""}`,
      onclick: () => openWritten(entry),
    }, thumbnail(entry.item, 16), entry.status === "skipped" && h("span", { class: "written-note" }, "Not learned")))));
    done.hidden = written.length === 0;
  }

  /** How far along this is. The words count, not the letters: one example of each gives stiff, uneven pages. */
  function showProgress() {
    if (needed.length) {
      const waiting = needed.filter((text) => !passed.has(text) || again.some((p) => p.text === text));
      const learned = needed.filter((text) => written.some((w) => w.item.text === text && w.status !== "skipped"));
      progress.textContent = waiting.length
        ? `${learned.length} of ${count(needed.length, "word")} for your page.`
        : "Those were all the words for your page. Press Done, or write more.";
      return;
    }
    const enough = hand.words >= GOOD_START && isUsable(hand);
    progress.textContent = enough
      ? `${count(hand.words, "word")} learned. That is enough to start.`
      : `${count(hand.words, "word")} learned. About ${hand.words < GOOD_START ? GOOD_START : hand.words + 5} is enough to start.`;
  }

  /** The part of a long word that has a letter still missing, short enough for this screen. */
  function shortened(text) {
    const letters = [...text];
    const most = canvas.maxLetters;
    if (letters.length <= most) return text;
    const at = letters.findIndex((c) => hand.missing.includes(c));
    const from = at < most ? 0 : at - most + 1;
    return letters.slice(from, from + most).join("");
  }

  function openWritten(entry) {
    const dialog = openDialog(entry.item.text, [
      h("div", { class: "written-large" }, thumbnail(entry.item, 32)),
      entry.status === "skipped" && h("p", {}, `Not learned. ${entry.reason} You will be asked for this word again.`),
      entry.status === "saving" && h("p", {}, "Not saved yet."),
    ], {
      actions: entry.status === "saved" ? [button("Delete this word", {
        kind: "danger",
        onclick: async () => {
          dialog.close();
          try {
            for (const w of entry.words) await api.deleteWord(hand.id, w.id);
            total.added = total.added.filter((w) => !entry.words.includes(w));
            written.splice(written.indexOf(entry), 1);
            again.push({ text: entry.item.text, after: 1 });
            hand = { ...hand, ...await api.hand(hand.id) };
            showWritten();
            showMissing();
            toast(`Deleted \u201c${entry.item.text}\u201d.`);
          } catch (error) {
            toastError(error);
          }
        },
      })] : [],
    });
  }

  function showMissing() {
    showProgress();
    const groups = missingGroups(hand);
    if (!groups.length) {
      replace(missing, h("p", {}, "Every letter, number and mark has been learned."));
      return;
    }
    replace(missing,
      h("h2", {}, "Not written yet"),
      h("p", { class: "muted" }, "Pages use a built-in style for these until you write them."),
      h("dl", {}, groups.map(([name, letters]) => h("div", {},
        h("dt", { class: "muted" }, name), h("dd", {}, letters.join(" "))))));
  }

  async function finish() {
    if (!canvas.empty && current) finishWord();
    done.setAttribute("aria-disabled", "true");
    replace(done, "Saving");
    const saved = await queue.settled();
    done.removeAttribute("aria-disabled");
    replace(done, "Done");
    if (!saved || !el.isConnected) return;
    const stillSkipped = written.filter((w) => w.status === "skipped"
      && !written.some((o) => o.status === "saved" && o.item.text === w.item.text));
    showResult({
      hand, added: total.added,
      skipped: stillSkipped.map((w) => ({ text: w.item.text, reason: w.reason })),
    }, { what: "words" });
  }

  /** Asking for words failed while there was no connection. */
  function reconnected() {
    if (!current && !noMore && !asking) advance();
  }

  function onKey(e) {
    if (e.target.closest("input, textarea, dialog") || !(e.metaKey || e.ctrlKey) || e.key !== "z") return;
    if (!canvas.empty) {
      e.preventDefault();
      canvas.undo();
    }
  }

  // -- page ----------------------------------------------------------------------------

  const el = h("section", { class: `screen-writing ${hand.side === "left" ? "left-handed" : ""}`, "aria-label": "Write on this screen" },
    h("div", { class: "writing-area" },
      h("div", { class: "prompt" }, word, note),
      h("div", { class: "writing-controls" }, h("div", { class: "actions" }, undo, clear, skip), next),
      canvas.el),
    ignored, status, h("div", { class: "writing-progress" }, progress, done), strip,
    h("div", { class: "writing-foot" }, missing, phoneButton(hand.id)));

  queue.addEventListener("saved", onSaved);
  queue.addEventListener("change", showStatus);
  document.addEventListener("keydown", onKey);
  addEventListener("online", reconnected);
  showWritten();
  showMissing();
  showPrompt();

  return {
    el,
    ready() {
      canvas.layout();
      if (innerHeight <= 500) canvas.el.parentElement.scrollIntoView();
      if (queue.items.length) queue.retry();
      const useful = (text) => [...text].some((c) => hand.missing.includes(c)); // not after a reload, once it's learned
      needed = [...new Set(wanted.filter(useful).map(shortened))].filter((text) => !passed.has(text));
      upcoming = needed.map((text) => ({ text }));
      showProgress();
      advance();
    },
    leave() {
      canvas.destroy();
      clearTimeout(retry);
      queue.removeEventListener("saved", onSaved);
      queue.removeEventListener("change", showStatus);
      document.removeEventListener("keydown", onKey);
      removeEventListener("online", reconnected);
    },
  };
}
