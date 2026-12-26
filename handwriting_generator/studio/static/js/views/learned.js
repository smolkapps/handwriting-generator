// What was learned from a page or a writing session, and what to do next.

import { reason as localizedReason, t } from "../i18n.js";
import { api } from "../api.js";
import { deleteWithUndo, finishDeletes } from "../delete-word.js";
import { h, replace } from "../dom.js";
import { count, inkInLine, isUsable } from "../handwriting.js";
import { link } from "../router.js";
import { SplitEditor } from "../split-editor.js";
import { HOW_TO_CHECK } from "./check.js";
import {
  button, confirmDialog, field, linkButton, list, openDialog, pageHead, toast, toastError, whileBusy,
} from "../ui.js";

/** result: a LearnResult. onMore() goes back for more; onRemoved() follows a successful undo. */
export function learnedPage(result, { what, onMore, onRemoved }) {
  const { added, skipped, hand } = result;
  const review = added.filter((w) => w.status === "review").length;
  const sources = [...new Set(added.map((w) => w.source))];
  const back = { label: hand.name, href: link("hands", hand.id) };

  if (!added.length) {
    return h("div", {},
      pageHead(t("No words were learned"), { back }),
      h("p", { class: "lead" }, skipped.length
        ? t("None of the words could be matched to the writing.")
        : t("No writing was found to learn from.")),
      skippedList(skipped),
      h("div", { class: "actions" }, button(t("Try again"), { kind: "primary", onclick: onMore })));
  }

  let toCheck = hand.needs_review;
  const actions = h("div", { class: "actions sticky-actions" });
  const showActions = () => {
    const page = (kind) => isUsable(hand)
      && linkButton("Make a page", `${link("write")}?hand=${encodeURIComponent(hand.id)}`, { kind });
    const next = toCheck > 0
      ? linkButton(t("Check {words}", { words: count(toCheck, "word") }), link("hands", hand.id, "check"), { kind: "primary" })
      : page("primary");
    replace(actions, next,
      button(what === "page" ? t("Add another page") : t("Write more words"), { kind: next ? "plain" : "primary", onclick: onMore }),
      toCheck > 0 && page("plain"));
  };
  showActions();

  const undo = button(what === "page" ? t("Remove this page") : t("Remove these words"), {
    kind: "quiet",
    onclick: async () => {
      const sure = await confirmDialog({
        title: what === "page" ? t("Remove this page?") : t("Remove these words?"), danger: true, confirm: t("Remove {words}", { words: count(left, "word") }),
        text: t("There is no way to get them back."),
      });
      if (!sure) return;
      await whileBusy(undo, t("Removing"), async () => {
        try {
          await finishDeletes();
          for (const source of sources) await api.deleteSource(hand.id, source);
          toast(t("Removed {words}.", { words: count(left, "word") }));
          await onRemoved();
        } catch (error) {
          toastError(error);
        }
      });
    },
  });

  // A word can be learned with a piece missing or with a piece of its neighbor, which only a person can see.
  let left = added.length;
  const learnedWord = (word) => {
    const item = h("li", {}, h("button", {
      type: "button", class: "learned-word", "aria-label": word.text, onclick: () => openWord(word, item),
    }, inkInLine(hand.id, word, 18, { alt: "" })));
    return item;
  };
  function openWord(word, item) {
    const change = (by) => {
      left += by;
      if (word.status === "review") toCheck += by;
      showActions();
      item.hidden = by < 0;
      undo.hidden = !left;
      title.textContent = t("{words} learned", { words: count(left, "word") });
    };
    const remove = button(t("Delete this word"), {
      kind: "danger",
      onclick: () => {
        dialog.close();
        change(-1);
        deleteWithUndo(hand.id, word, () => change(1));
      },
    });
    let editor;
    let moved = false; // the lines are new, so leaving them as they are is an answer too
    const note = h("p", { class: "check-reason", role: "status" });
    const stage = h("div", { class: "check-stage" });
    const said = field(t("This says"), h("input", {
      type: "text", maxlength: 40, autocomplete: "off", autocapitalize: "off", spellcheck: "false", value: word.text,
      oninput: () => {
        if (sameLength()) editor.relabel(typed());
        offerSave();
      },
    }));
    const typed = () => said.input.value.trim();
    const sameLength = () => [...typed()].length === [...word.text].length;
    const offerSave = () => { save.disabled = !moved && !editor.changed && typed() === word.text; };
    const show = () => {
      editor = new SplitEditor(hand.id, word, { onChange: offerSave });
      replace(stage, editor.el);
      offerSave();
    };
    const save = button(t("Save changes"), {
      kind: "primary",
      onclick: () => {
        if (!typed() || /\s/.test(typed())) return said.showError(t("Type one word, without spaces."));
        return whileBusy(save, t("Saving"), async () => {
          const finished = sameLength();
          const changes = { text: typed() };
          if (finished) changes.cuts = editor.cuts.map((c) => Number(c.toFixed(2)));
          try {
            const saved = await api.saveWord(hand.id, word.id, changes);
            if (word.status === "review") toCheck -= 1;
            Object.assign(word, saved);
            item.firstChild.setAttribute("aria-label", word.text);
            showActions();
            if (finished) {
              dialog.close();
              toast(t("Saved."));
            } else {
              moved = true;
              note.textContent = t("Saved. The lines have moved, so check them.");
              show();
            }
          } catch (error) {
            if (error.code === "not_found") { // deleted somewhere else
              dialog.close();
              change(-1);
              toast(error.message);
            } else said.showError(error.message);
          }
        });
      },
    });
    show();
    const dialog = openDialog(t("Look at this word"), [h("p", {}, HOW_TO_CHECK), note, stage, said], { actions: [save, remove] });
  }

  const title = h("span", {}, t("{words} learned", { words: count(left, "word") }));
  return h("div", {},
    pageHead(title, { back }),
    review > 0 && h("p", { class: "lead" },
      t("Check before use: {words}.", { words: count(review, "word") }),
      hand.needs_review > review ? ` ${t("Total to check: {words}.", { words: count(hand.needs_review, "word") })}` : ""),
    h("p", {}, t("If part of a word is cut off, or it has a piece of another word on it, choose that word to delete or correct it.")),
    h("ul", { class: "ink-strip learned" }, added.map(learnedWord)),
    skippedList(skipped),
    actions,
    h("div", { class: "aside-action" }, undo));
}

function skippedList(skipped) {
  if (!skipped.length) return null;
  const byReason = new Map();
  for (const { text, reason } of skipped) byReason.set(reason, [...(byReason.get(reason) || []), text]);
  return h("section", { class: "skipped" },
    h("h2", {}, t("{words} not learned", { words: count(skipped.length, "word") })),
    list([...byReason].map(([reason, words]) => [h("strong", {}, words.join(", ")), h("br"), localizedReason(reason)])));
}
