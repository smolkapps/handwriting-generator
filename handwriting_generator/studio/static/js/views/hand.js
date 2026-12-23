// One handwriting: what it looks like, which letters it has, and what can be done with it.

import { api, isAbort, urls } from "../api.js";
import { debounce, h, replace } from "../dom.js";
import { charName, count, facts, inkImage, isUsable, specimen, specimenText, traitsLine } from "../handwriting.js";
import { go, link } from "../router.js";
import { saveFile } from "../save-file.js";
import { device } from "../session.js";
import { strokeQueue } from "../stroke-queue.js";
import {
  button, choices, confirmDialog, field, linkButton, loading, openDialog, pageHead, problem, toast,
  toastError, whileBusy,
} from "../ui.js";

const GROUPS = [
  ["Lowercase", /[a-z]/], ["Capitals", /[A-Z]/], ["Numbers", /[0-9]/], ["Punctuation", /[^a-zA-Z0-9]/],
];

export async function handView({ id }) {
  let hand = await api.hand(id);
  const leaving = new AbortController();
  const hasWords = hand.words > 0;
  const writeHref = `${link("write")}?hand=${encodeURIComponent(id)}`;
  const title = h("span", {}, hand.name);
  const line = h("p", { class: "facts muted" }, facts(hand));

  const add = linkButton("Add writing", link("hands", id, "add"), { kind: isUsable(hand) ? "plain" : "primary" });
  const actions = h("div", { class: "actions" },
    isUsable(hand) && linkButton("Write something", writeHref, { kind: "primary" }),
    hand.needs_review > 0 && linkButton(`Check ${count(hand.needs_review, "word")}`, link("hands", id, "check")),
    add);

  const edit = button("Edit details", {
    onclick: () => editDetails(hand, (changed) => {
      hand = { ...hand, ...changed };
      title.textContent = hand.name;
      line.textContent = facts(hand);
      document.title = hand.name;
    }),
  });
  const exportButton = button("Export", { onclick: () => exportHand(hand, exportButton) });
  const remove = button("Delete", { onclick: () => deleteHand(hand) });

  return {
    title: hand.name,
    leave: () => leaving.abort(),
    el: h("div", { class: "page" },
      pageHead(title, { back: { label: "Handwritings", href: link("hands") } }),
      line,
      hasWords ? tryLine(hand) : h("p", { class: "lead" }, hand.needs_review
        ? "The words written so far need checking before they can be used."
        : "Add some writing and its letters will appear here."),
      actions,
      hasWords && h("section", { class: "letters" },
        h("h2", {}, "Letters"),
        hand.traits && h("p", {}, traitsLine(hand.traits)),
        GROUPS.map(([name, test]) => letterGroup(hand, name, hand.coverage.filter((c) => test.test(c.char)), leaving.signal))),
      pagesAdded(hand),
      h("div", { class: "actions hand-tools" }, edit, exportButton, remove)),
  };
}

/** Type anything and see it in this handwriting. */
function tryLine(hand) {
  const start = specimenText(hand);
  const stage = h("div", { class: "try-stage" }, specimen(hand, { text: start, size: "title" }));
  let latest = 0;
  const show = debounce(async (text) => {
    latest += 1;
    const turn = latest;
    const next = specimen(hand, { text: text.trim() || start, size: "title" });
    await next.decode().catch(() => { next.hidden = false; });
    if (turn === latest) stage.replaceChildren(next);
  }, 250);
  const input = h("input", {
    type: "text", maxlength: 60, autocomplete: "off", spellcheck: "false", placeholder: start,
    oninput: () => show(input.value),
  });
  return h("div", { class: "try" }, stage, field("Try a few words", input));
}

function letterGroup(hand, name, letters, signal) {
  return h("div", { class: "letter-group" }, h("h3", {}, name),
    h("ul", { class: "letter-grid" }, letters.map((c) => h("li", {}, h("button", {
      type: "button", class: `letter ${c.count ? "" : "missing"}`,
      "aria-label": c.count ? `${charName(c.char)}, ${count(c.count, "sample")}` : `${charName(c.char)}, not learned yet`,
      onclick: () => showLetter(hand, c, signal),
    },
    c.count > 0 && h("img", { class: "ink", src: urls.letter(hand, c.word, c.index), alt: "", loading: "lazy" }),
    h("span", {}, c.char))))));
}

function showLetter(hand, { char, count: samples }, signal) {
  const addLink = linkButton("Add writing", link("hands", hand.id, "add"), { kind: samples ? "plain" : "primary", onclick: () => dialog.close() });
  const body = h("div", {});
  const dialog = openDialog(samples ? charName(char) : `No ${charName(char)} yet`, body, { className: "wide", actions: [addLink] });
  if (!samples) {
    replace(body, h("p", {}, "Write a word that has one and it will show up here."));
    return;
  }
  const load = async () => {
    replace(body, loading());
    try {
      const { words, total } = await api.words(hand.id, { letter: char, limit: 60 }, { signal });
      replace(body,
        h("p", { class: "muted" }, `${count(samples, "sample")}. Choose one to see the word it came from or fix its splits.`),
        h("ul", { class: "sample-list" }, words.flatMap((w) => [...w.text].flatMap((c, i) => (c !== char ? [] : h("li", {},
          h("a", {
            class: "sample", href: `${link("hands", hand.id, "check")}?letter=${encodeURIComponent(char)}&word=${w.id}`,
            onclick: () => dialog.close(),
          },
          h("img", { class: "ink sample-letter", src: urls.letter(hand, w.id, i), alt: "", loading: "lazy" }),
          h("span", { class: "sample-word" }, inkImage(hand.id, w, { alt: "" })),
          h("span", {}, w.text, w.status === "review" && h("span", { class: "muted" }, ", to check")))))))),
        total > words.length && h("p", { class: "muted" }, `Showing the first ${words.length} of ${total} words.`));
    } catch (error) {
      if (!isAbort(error)) replace(body, problem(error, load));
    }
  };
  load();
}

/** Photographed pages, so a bad one can still be taken out later. */
function pagesAdded(hand) {
  const pages = hand.sources.filter((s) => s.kind === "photo" || s.kind === "sheet");
  if (!pages.length) return null;
  const when = (iso) => new Date(iso).toLocaleDateString(undefined, { day: "numeric", month: "long", year: "numeric" });
  return h("section", { class: "pages-added" }, h("h2", {}, "Pages added"),
    h("ul", { class: "rows" }, pages.map((page) => {
      const kind = page.kind === "sheet" ? "Sheet" : "Photo";
      const words = count(page.words, "word");
      const remove = button("Remove", {
        "aria-label": `Remove the ${kind.toLowerCase()} from ${when(page.added)}`,
        onclick: async () => {
          const sure = await confirmDialog({
            title: "Remove this page?", danger: true, confirm: "Remove page",
            text: `This takes out every word learned from it (${words}).`,
          });
          if (!sure) return;
          await whileBusy(remove, "Removing", async () => {
            try {
              const { removed } = await api.deleteSource(hand.id, page.id);
              toast(`Removed ${count(removed, "word")}.`);
              go(link("hands", hand.id));
            } catch (error) {
              toastError(error);
            }
          });
        },
      });
      return h("li", {}, h("span", {}, `${kind}, ${when(page.added)}`, h("span", { class: "muted" }, `, ${words}`)), remove);
    })));
}

function editDetails(hand, onSaved) {
  const details = { side: hand.side, style: hand.style };
  const name = field("Name", h("input", { type: "text", maxlength: 80, value: hand.name, autocomplete: "off" }));
  const writer = field("Written by", h("input", { type: "text", maxlength: 80, value: hand.writer, autocomplete: "off" }), {
    hint: "Leave this empty if it is your own.",
  });
  const save = button("Save", { kind: "primary", type: "submit", form: "edit-hand" });
  const form = h("form", {
    id: "edit-hand", class: "form", novalidate: true,
    onsubmit: (e) => {
      e.preventDefault();
      whileBusy(save, "Saving", async () => {
        try {
          onSaved(await api.updateHand(hand.id, { ...details, name: name.input.value, writer: writer.input.value }));
          dialog.close();
        } catch (error) {
          name.showError(error.message);
        }
      });
    },
  }, name, writer,
  choices("Hand", [["right", "Right"], ["left", "Left"]], hand.side, (v) => { details.side = v; }),
  choices("Style", [["print", "Print"], ["cursive", "Cursive"], ["mixed", "A mix"], ["", "Not sure"]], hand.style, (v) => { details.style = v; }));
  const dialog = openDialog("Edit details", form, { actions: [save, button("Cancel", { onclick: () => dialog.close() })] });
}

function exportHand(hand, btn) {
  return whileBusy(btn, "Exporting", async () => {
    try {
      const { blob } = await api.exportHand(hand.id);
      saveFile(blob, `${hand.name}.zip`);
    } catch (error) {
      toastError(error);
    }
  });
}

async function deleteHand(hand) {
  const words = hand.words + hand.needs_review;
  const exportFirst = button("Export first", { onclick: () => exportHand(hand, exportFirst) });
  const sure = await confirmDialog({
    title: `Delete ${hand.name}?`,
    text: words
      ? `All ${count(words, "word")} written for it will be gone, and there is no way to get them back. Pages already downloaded are not affected.`
      : "It has no writing in it yet.",
    confirm: "Delete handwriting",
    danger: true,
    extra: words > 0 && exportFirst,
  });
  if (!sure) return;
  try {
    await api.deleteHand(hand.id);
    // A new handwriting can get the same id, so nothing meant for this one may be left behind.
    strokeQueue(hand.id).discard();
    for (const way of ["paper", "existing"]) device.remove(`photo:${hand.id}:${way}`);
    toast(`Deleted ${hand.name}.`);
    go(link("hands"));
  } catch (error) {
    toastError(error);
  }
}
