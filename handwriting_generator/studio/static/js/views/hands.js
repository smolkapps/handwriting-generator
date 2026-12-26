// Every handwriting, shown first as handwriting.

import { t } from "../i18n.js";
import { api } from "../api.js";
import { h } from "../dom.js";
import { facts, specimen } from "../handwriting.js";
import { link } from "../router.js";
import { linkButton, pageHead } from "../ui.js";
import { importPicker, newHandPage } from "./new-hand.js";

export async function handsView() {
  const hands = await api.hands();
  if (!hands.length) return newHandPage(hands);
  return {
    title: t("Handwritings"),
    el: h("div", { class: "page" },
      pageHead(t("Handwritings"), { actions: linkButton(t("New handwriting"), link("new"), { kind: "primary" }) }),
      h("ul", { class: "hand-list" }, hands.map((hand) => h("li", {},
        h("a", { href: link("hands", hand.id), class: "hand-row" },
          h("span", { class: "hand-ink" }, hand.words > 0
            ? specimen(hand, { alt: "" })
            : h("span", { class: "blank-line" })),
          h("span", { class: "hand-name", dir: "auto" }, hand.name),
          h("span", { class: "muted" }, facts(hand)))))),
      h("div", { class: "aside-action" }, importPicker(hands.map((hand) => hand.name)))),
  };
}
