// One handwriting: what it looks like, which letters it has, and what can be done with it.

import { locale, t } from "../i18n.js";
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

const KINDS = { photo: t("Photo"), sheet: t("Printed sheet"), screen: t("Written on a screen") };

const GROUPS = [
  [t("Lowercase"), /[a-z]/], [t("Capitals"), /[A-Z]/], [t("Numbers"), /[0-9]/], [t("Punctuation"), /[^a-zA-Z0-9]/],
];

export async function handView({ id }) {
  let hand = await api.hand(id);
  const leaving = new AbortController();
  const hasWords = hand.words > 0;
  const writeHref = `${link("write")}?hand=${encodeURIComponent(id)}`;
  const title = h("span", { dir: "auto" }, hand.name);
  const line = h("p", { class: "facts muted" }, facts(hand));

  const add = linkButton(t("Add writing"), link("hands", id, "add"), { kind: isUsable(hand) ? "plain" : "primary" });
  const actions = h("div", { class: "actions" },
    hasWords && linkButton(t("Make a page"), writeHref, { kind: isUsable(hand) ? "primary" : "plain" }),
    hand.needs_review > 0 && linkButton(t("Check {words}", { words: count(hand.needs_review, "word") }), link("hands", id, "check")),
    add);

  const edit = button(t("Edit details"), {
    onclick: () => editDetails(hand, (changed) => {
      hand = { ...hand, ...changed };
      title.textContent = hand.name;
      line.textContent = facts(hand);
      document.title = t("{name} · Handwriting", { name: hand.name });
    }),
  });
  const exportButton = button(t("Export"), { onclick: () => exportHand(hand, exportButton) });
  const remove = button(t("Delete"), { onclick: () => deleteHand(hand) });

  return {
    title: hand.name,
    leave: () => leaving.abort(),
    el: h("div", { class: "page" },
      pageHead(title, { back: { label: t("Handwritings"), href: link("hands") } }),
      line,
      hasWords ? tryLine(hand) : h("p", { class: "lead" }, hand.needs_review
        ? t("The words written so far need checking before they can be used.")
        : t("Add some writing and its letters will appear here.")),
      actions,
      hasWords && h("section", { class: "letters" },
        h("h2", {}, t("Letters")),
        hand.traits && h("p", {}, traitsLine(hand.traits)),
        GROUPS.map(([name, test]) => letterGroup(hand, name, hand.coverage.filter((c) => test.test(c.char)), leaving.signal))),
      writingAdded(hand),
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
  return h("div", { class: "try" }, stage, field(t("Try a few words"), input));
}

function letterGroup(hand, name, letters, signal) {
  return h("div", { class: "letter-group" }, h("h3", {}, name),
    h("ul", { class: "letter-grid" }, letters.map((c) => h("li", {}, h("button", {
      type: "button", class: `letter ${c.count ? "" : "missing"}`,
      "aria-label": c.count ? t("{letter}, {samples}", { letter: charName(c.char), samples: count(c.count, "sample") }) : t("{letter}, not learned yet", { letter: charName(c.char) }),
      onclick: () => showLetter(hand, c, signal),
    },
    c.count > 0 && h("img", { class: "ink", src: urls.letter(hand, c.word, c.index), alt: "", loading: "lazy" }),
    h("span", {}, c.char))))));
}

function showLetter(hand, { char, count: samples }, signal) {
  const addLink = linkButton(t("Add writing"), link("hands", hand.id, "add"), { kind: samples ? "plain" : "primary", onclick: () => dialog.close() });
  const body = h("div", {});
  const dialog = openDialog(samples ? charName(char) : t("No {letter} yet", { letter: charName(char) }), body, { className: "wide", actions: [addLink] });
  if (!samples) {
    replace(body, h("p", {}, t("It appears here after you add a word that has it.")));
    return;
  }
  const load = async () => {
    replace(body, loading());
    try {
      const { words, total } = await api.words(hand.id, { letter: char, limit: 60 }, { signal });
      replace(body,
        h("p", { class: "muted" }, t("{samples}. Choose one to see its whole word, or to correct it.", { samples: count(samples, "sample") })),
        h("ul", { class: "sample-list" }, words.flatMap((w) => [...w.text].flatMap((c, i) => (c !== char ? [] : h("li", {},
          h("a", {
            class: "sample", href: `${link("hands", hand.id, "check")}?letter=${encodeURIComponent(char)}&word=${w.id}`,
            onclick: () => dialog.close(),
          },
          h("img", { class: "ink sample-letter", src: urls.letter(hand, w.id, i), alt: "", loading: "lazy" }),
          h("span", { class: "sample-word" }, inkImage(hand.id, w, { alt: "" })),
          h("span", {}, w.text, w.status === "review" && h("span", { class: "muted" }, t(", to check"))))))))),
        total > words.length && h("p", { class: "muted" }, t("Showing the first {total} of {value2} words.", { total: words.length, value2: total })));
    } catch (error) {
      if (!isAbort(error)) replace(body, problem(error, load));
    }
  };
  load();
}

/** Each page and each time at the canvas, so a bad one can still be taken out later. */
function writingAdded(hand) {
  const pages = hand.sources.filter((s) => KINDS[s.kind]);
  if (!pages.length) return null;
  const when = (iso) => new Date(iso).toLocaleString(locale, { dateStyle: "long", timeStyle: "short" });
  return h("section", { class: "pages-added" }, h("h2", {}, t("Writing added")),
    h("ul", { class: "rows" }, pages.map((page) => {
      const kind = KINDS[page.kind];
      const words = count(page.words, "word");
      const remove = button(t("Remove"), {
        "aria-label": t("Remove {source}, {date}, {words}", { source: kind, date: when(page.added), words }),
        onclick: async () => {
          const sure = await confirmDialog({
            title: t("Remove {words}?", { words: words }), danger: true, confirm: t("Remove"),
            text: t("This deletes every word learned from it: {source}, {date}. There is no way to get them back.", { source: kind, date: when(page.added) }),
          });
          if (!sure) return;
          await whileBusy(remove, t("Removing"), async () => {
            try {
              const { removed } = await api.deleteSource(hand.id, page.id);
              toast(t("Removed {words}.", { words: count(removed, "word") }));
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
  const name = field(t("Name"), h("input", { type: "text", maxlength: 80, value: hand.name, autocomplete: "off" }));
  const writer = field(t("Written by"), h("input", { type: "text", maxlength: 80, value: hand.writer, autocomplete: "off" }), {
    hint: t("Leave this empty if it is your own."),
  });
  const save = button(t("Save"), { kind: "primary", type: "submit", form: "edit-hand" });
  const form = h("form", {
    id: "edit-hand", class: "form", novalidate: true,
    onsubmit: (e) => {
      e.preventDefault();
      whileBusy(save, t("Saving"), async () => {
        try {
          onSaved(await api.updateHand(hand.id, { ...details, name: name.input.value, writer: writer.input.value }));
          dialog.close();
        } catch (error) {
          name.showError(error.message);
        }
      });
    },
  }, name, writer,
  choices(t("Written with"), [["right", t("Right hand")], ["left", t("Left hand")]], hand.side, (v) => { details.side = v; }),
  choices(t("Are the letters joined?"), [["print", t("No (print)")], ["cursive", t("Yes (cursive)")], ["mixed", t("Some are")], ["", t("Not sure")]], hand.style, (v) => { details.style = v; }));
  const dialog = openDialog(t("Edit details"), form, { actions: [save, button(t("Cancel"), { onclick: () => dialog.close() })] });
}

function exportHand(hand, btn) {
  return whileBusy(btn, t("Exporting"), async () => {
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
  const exportFirst = button(t("Export first"), { onclick: () => exportHand(hand, exportFirst) });
  const sure = await confirmDialog({
    title: t("Delete {name}?", { name: hand.name }),
    text: words
      ? t("All {words} written for it will be gone, and there is no way to get them back. Pages already downloaded are not affected.", { words: count(words, "word") })
      : t("It has no writing in it yet."),
    confirm: t("Delete handwriting"),
    danger: true,
    extra: words > 0 && exportFirst,
  });
  if (!sure) return;
  try {
    await api.deleteHand(hand.id);
    // A new handwriting can get the same id, so nothing meant for this one may be left behind.
    strokeQueue(hand.id).discard();
    for (const way of ["paper", "existing"]) device.remove(`photo:${hand.id}:${way}`);
    toast(t("Deleted {name}.", { name: hand.name }));
    go(link("hands"));
  } catch (error) {
    toastError(error);
  }
}
