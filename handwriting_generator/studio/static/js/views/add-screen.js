// Write prompted words on the screen, one at a time.

import { api } from "../api.js";
import { h, replace } from "../dom.js";
import { count, isUsable, missingGroups } from "../handwriting.js";
import { InkCanvas, thumbnail } from "../ink-canvas.js";
import { link } from "../router.js";
import { strokeQueue } from "../stroke-queue.js";
import { announce, button, openDialog, problem, toast, toastError } from "../ui.js";
import { phoneButton } from "./phone-link.js";

const REOFFER_AFTER = 3; // words to write before a skipped one comes back

export async function screenWriting({ hand: opened, showResult }) {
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

  // -- controls -------------------------------------------------------------------

  const word = h("p", { class: "prompt-word" });
  const note = h("div", { class: "prompt-note muted" });
  const undo = button("Undo", { onclick: () => canvas.undo() });
  const clear = button("Clear", { onclick: () => canvas.clear() });
  const skip = button("Skip", { onclick: () => { passed.add(current.text); advance(); } });
  const next = button("Next", { kind: "primary", onclick: finishWord });
  const ignored = h("p", { class: "touch-note" });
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

  async function fetchWords() {
    const skipWords = [...passed, ...upcoming.map((p) => p.text), ...again.map((p) => p.text)];
    if (current) skipWords.push(current.text);
    const words = await api.prompts(hand.id, {
      count: 8, max_letters: canvas.maxLetters, skip: skipWords.slice(-200).join(" "),
    });
    const fresh = words.filter((text) => !skipWords.includes(text));
    noMore = fresh.length === 0;
    upcoming.push(...fresh.map((text) => ({ text })));
  }

  async function advance() {
    current = null;
    again.forEach((p) => { p.after -= 1; });
    if (!upcoming.length && !noMore) {
      showPrompt();
      try {
        await fetchWords();
      } catch (error) {
        replace(note, problem(error, advance));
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
      note.textContent = current.reason
        ? `Once more, please. ${current.reason}`
        : hand.style === "cursive" ? "Write it joined up, the way you normally do." : "Write it the way you normally do.";
      announce(`Write ${current.text}`);
    } else if (noMore) {
      word.textContent = "All done";
      note.textContent = "There are no more words to write.";
    } else {
      word.textContent = "\u00a0";
      note.textContent = "";
    }
    updateControls();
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
    }, thumbnail(entry.item, 16)))));
    done.hidden = written.length === 0;
  }

  function openWritten(entry) {
    const dialog = openDialog(entry.item.text, [
      h("div", { class: "written-large" }, thumbnail(entry.item, 32)),
      entry.status === "skipped" && h("p", {}, `Not learned. ${entry.reason}`),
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
    const groups = missingGroups(hand);
    if (!groups.length) {
      replace(missing, h("p", {}, "Every letter, number and mark has been learned."));
      return;
    }
    const canWrite = isUsable(hand) && h("p", {}, "There is enough here to write with. ",
      h("a", { href: `${link("write")}?hand=${encodeURIComponent(hand.id)}` }, "Write something"));
    replace(missing,
      h("h2", {}, "Still missing"),
      h("dl", {}, groups.map(([name, letters]) => h("div", {},
        h("dt", { class: "muted" }, name), h("dd", {}, letters.join(" "))))),
      canWrite);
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
    ignored, status, strip,
    h("div", { class: "writing-foot" }, missing, h("div", { class: "actions" }, done, phoneButton(hand.id))));

  queue.addEventListener("saved", onSaved);
  queue.addEventListener("change", showStatus);
  document.addEventListener("keydown", onKey);
  showWritten();
  showMissing();
  showPrompt();

  return {
    el,
    ready() {
      canvas.layout();
      if (innerHeight <= 500) canvas.el.parentElement.scrollIntoView();
      if (queue.items.length) queue.retry();
      advance();
    },
    leave() {
      canvas.destroy();
      queue.removeEventListener("saved", onSaved);
      queue.removeEventListener("change", showStatus);
      document.removeEventListener("keydown", onKey);
    },
  };
}
