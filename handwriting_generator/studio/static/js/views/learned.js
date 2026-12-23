// What was learned from a page or a writing session, and what to do next.

import { api } from "../api.js";
import { h } from "../dom.js";
import { count, inkInLine, isUsable } from "../handwriting.js";
import { link } from "../router.js";
import { button, linkButton, list, pageHead, toast, toastError, whileBusy } from "../ui.js";

/** result: a LearnResult. onMore() goes back for more; onRemoved() follows a successful undo. */
export function learnedPage(result, { what, onMore, onRemoved }) {
  const { added, skipped, hand } = result;
  const review = added.filter((w) => w.status === "review").length;
  const sources = [...new Set(added.map((w) => w.source))];
  const back = { label: hand.name, href: link("hands", hand.id) };

  if (!added.length) {
    return h("div", {},
      pageHead("No words were learned", { back }),
      h("p", { class: "lead" }, skipped.length
        ? "None of the words could be matched to the writing."
        : "No writing was found to learn from."),
      skippedList(skipped),
      h("div", { class: "actions" }, button("Try again", { kind: "primary", onclick: onMore })));
  }

  const next = hand.needs_review
    ? linkButton(`Check ${count(hand.needs_review, "word")}`, link("hands", hand.id, "check"), { kind: "primary" })
    : isUsable(hand) && linkButton("Write something", `${link("write")}?hand=${encodeURIComponent(hand.id)}`, { kind: "primary" });

  const more = button(what === "page" ? "Add another page" : "Write more words", {
    kind: next ? "plain" : "primary", onclick: onMore,
  });

  const undo = button(what === "page" ? "Remove this page" : "Remove these words", {
    kind: "quiet",
    onclick: () => whileBusy(undo, "Removing", async () => {
      try {
        for (const source of sources) await api.deleteSource(hand.id, source);
        toast(`Removed ${count(added.length, "word")}.`);
        await onRemoved();
      } catch (error) {
        toastError(error);
      }
    }),
  });

  return h("div", {},
    pageHead(`${count(added.length, "word")} learned`, { back }),
    review > 0 && h("p", { class: "lead" },
      `${review === 1 ? "One of them needs" : `${review} of them need`} checking before ${review === 1 ? "it is" : "they are"} used.`),
    h("ul", { class: "ink-strip learned" }, added.slice(0, 60).map((w) => h("li", {}, inkInLine(hand.id, w, 18)))),
    added.length > 60 && h("p", { class: "muted" }, `And ${added.length - 60} more.`),
    skippedList(skipped),
    h("div", { class: "actions" }, next, more,
      next && hand.needs_review > 0 && isUsable(hand)
        && linkButton("Write something", `${link("write")}?hand=${encodeURIComponent(hand.id)}`)),
    h("div", { class: "aside-action" }, undo));
}

function skippedList(skipped) {
  if (!skipped.length) return null;
  const byReason = new Map();
  for (const { text, reason } of skipped) byReason.set(reason, [...(byReason.get(reason) || []), text]);
  return h("section", { class: "skipped" },
    h("h2", {}, `${count(skipped.length, "word")} skipped`),
    list([...byReason].map(([reason, words]) => [h("strong", {}, words.join(", ")), h("br"), reason])));
}
