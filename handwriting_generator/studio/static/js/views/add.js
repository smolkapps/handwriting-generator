// Three ways to add writing, as tabs that share one address each.

import { t } from "../i18n.js";
import { api } from "../api.js";
import { h, replace } from "../dom.js";
import { link } from "../router.js";
import { pageHead, toastError } from "../ui.js";
import { screenWriting } from "./add-screen.js";
import { photoWriting } from "./add-photo.js";
import { learnedPage } from "./learned.js";

const WAYS = [["screen", t("On this screen")], ["paper", t("On paper")], ["existing", t("Already written")]];

/** Fingers and pencils write well on glass; a mouse doesn't, so start those people on paper. */
const usualWay = () => (matchMedia("(pointer: coarse)").matches ? "screen" : "paper");

export async function addView({ id, way }, { words = "" } = {}) {
  if (!WAYS.some(([key]) => key === way)) {
    const { writer } = await api.hand(id); // someone else is more likely to have left a letter than to be here
    return { redirect: link("hands", id, "add", writer ? "existing" : usualWay()) };
  }
  let wanted = words.split(" ").filter(Boolean);
  const el = h("div", { class: "page add-page" });
  let part;

  const showResult = (result, options) => {
    part?.leave?.();
    part = null;
    replace(el, learnedPage(result, {
      ...options, onMore: () => start().catch(toastError), onRemoved: start,
    }));
    el.querySelector("h1").focus();
    scrollTo(0, 0);
  };
  const start = async () => {
    const context = { hand: await api.hand(id), way, wanted, showResult };
    wanted = []; // asked for once
    part = way === "screen" ? await screenWriting(context) : await photoWriting(context);
    const { hand } = context;
    replace(el,
      pageHead(t("Add writing"), { back: { label: hand.name, href: link("hands", id) } }),
      h("nav", { class: "tabs", "aria-label": t("Ways to add writing") }, WAYS.map(([key, label]) => h("a", {
        href: link("hands", id, "add", key), "aria-current": key === way ? "page" : null,
      }, label))),
      part.el);
    if (el.isConnected) part.ready?.();
  };
  await start();
  return { title: t("Add writing"), el, mounted: () => part?.ready?.(), leave: () => part?.leave?.() };
}
