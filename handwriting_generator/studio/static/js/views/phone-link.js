// Carry on writing on a phone or tablet by scanning a code.

import { api } from "../api.js";
import { h, replace } from "../dom.js";
import { count } from "../handwriting.js";
import { inAccountsMode, session } from "../session.js";
import { button, loading, openDialog, problem } from "../ui.js";

const POLL_MS = 4000;

/** Nothing on touch devices, which are what this would lead to. */
export function phoneButton(handId, label = "Use a phone or iPad instead", to = "screen") {
  if (matchMedia("(pointer: coarse)").matches) return null;
  return button(label, { kind: "quiet", onclick: () => openPhoneLink(handId, to) });
}

function openPhoneLink(handId, to) {
  const body = h("div", { class: "phone-link" });
  let poll;
  let expiry;
  openDialog(to === "screen" ? "Write on a phone or iPad" : "Use your phone\u2019s camera", body, {
    onclose: () => { clearInterval(poll); clearTimeout(expiry); },
  });
  if (!session.me.features.phone_link && !inAccountsMode()) {
    replace(body,
      to !== "screen" && h("p", {}, "Take the photo with your phone and send it to this computer, by email for example. Then choose it here."),
      h("p", {}, `${to === "screen" ? "" : "Or connect the phone directly. "}Whoever started this app has to stop it and start it again with this command:`),
      h("p", {}, h("code", {}, "handwrite studio --lan")));
    return;
  }
  const arrived = h("p", { class: "muted", role: "status" });
  let before = null;
  const check = async () => {
    const hand = await api.hand(handId).catch(() => null);
    if (!hand) return;
    const words = hand.words + hand.needs_review;
    before ??= words;
    if (words > before) arrived.textContent = `${count(words - before, "word")} added so far.`;
  };

  const show = async () => {
    clearTimeout(expiry);
    replace(body, loading("Making a code"));
    try {
      const { url, qr_svg: picture, expires_in: seconds } = await api.link(handId, to);
      replace(body,
        h("p", {}, inAccountsMode()
          ? "Point its camera at this code."
          : "Point its camera at this code. Both devices need to be on the same network."),
        h("img", { class: "qr", alt: "Code that opens this page on another device", src: `data:image/svg+xml;charset=utf-8,${encodeURIComponent(picture)}` }),
        h("p", { class: "muted" }, `Or open this address there. ${inAccountsMode() ? "It signs that device in to your account. " : ""}It works once, within ${Math.round(seconds / 60)} minutes.`),
        h("p", {}, h("code", {}, url)),
        arrived);
      expiry = setTimeout(() => replace(body,
        h("p", {}, "This code has expired."), button("New code", { kind: "primary", onclick: show })), seconds * 1000);
    } catch (error) {
      replace(body, problem(error, show));
    }
  };
  show();
  check();
  poll = setInterval(check, POLL_MS);
}
