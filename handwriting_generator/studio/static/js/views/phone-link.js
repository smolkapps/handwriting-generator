// Carry on writing on a phone or tablet by scanning a code.

import { t } from "../i18n.js";
import { api } from "../api.js";
import { h, replace } from "../dom.js";
import { count } from "../handwriting.js";
import { inAccountsMode, session } from "../session.js";
import { button, loading, openDialog, problem } from "../ui.js";

const POLL_MS = 4000;

/** Nothing on touch devices, which are what this would lead to. */
export function phoneButton(handId, label = t("Use a phone or iPad instead"), to = "screen") {
  if (matchMedia("(pointer: coarse)").matches) return null;
  return button(label, { kind: "quiet", onclick: () => openPhoneLink(handId, to) });
}

function openPhoneLink(handId, to) {
  const body = h("div", { class: "phone-link" });
  let poll;
  let expiry;
  openDialog(to === "screen" ? t("Write on a phone or iPad") : t("Use your phone\u2019s camera"), body, {
    onclose: () => { clearInterval(poll); clearTimeout(expiry); },
  });
  if (!session.me.features.phone_link && !inAccountsMode()) {
    replace(body,
      to !== "screen" && h("p", {}, t("Take the photo with your phone and send it to this computer, by email for example. Then choose it here.")),
      h("p", {}, t("Whoever started this app has to stop it and start it again with this command:")),
      h("p", {}, h("code", { dir: "ltr" }, "handwrite studio --lan")));
    return;
  }
  const arrived = h("p", { class: "muted", role: "status" });
  let before = null;
  const check = async () => {
    const hand = await api.hand(handId).catch(() => null);
    if (!hand) return;
    const words = hand.words + hand.needs_review;
    before ??= words;
    if (words > before) arrived.textContent = t("{words} added so far.", { words: count(words - before, "word") });
  };

  const show = async () => {
    clearTimeout(expiry);
    replace(body, loading(t("Making a code")));
    try {
      const { url, qr_svg: picture, expires_in: seconds } = await api.link(handId, to);
      replace(body,
        h("p", {}, inAccountsMode()
          ? t("Point its camera at this code.")
          : t("Point its camera at this code. Both devices need to be on the same network.")),
        h("img", { class: "qr", alt: t("Code that opens this page on another device"), src: `data:image/svg+xml;charset=utf-8,${encodeURIComponent(picture)}` }),
        h("p", { class: "muted" }, t("Or open this address there. It works once, within {minutes} minutes.", { minutes: Math.round(seconds / 60) }),
          inAccountsMode() ? ` ${t("It signs that device in to your account.")}` : ""),
        h("p", {}, h("code", { dir: "ltr" }, url)),
        arrived);
      expiry = setTimeout(() => replace(body,
        h("p", {}, t("This code has expired.")), button(t("New code"), { kind: "primary", onclick: show })), seconds * 1000);
    } catch (error) {
      replace(body, problem(error, show));
    }
  };
  show();
  check();
  poll = setInterval(check, POLL_MS);
}
