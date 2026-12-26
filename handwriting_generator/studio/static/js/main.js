// Start up, the frame around every screen, and moving between screens.

import { languages, locale, t } from "./i18n.js";
import { ApiError, api, isAbort, onSignedOut } from "./api.js";
import { finishDeletes } from "./delete-word.js";
import { h, replace, svg } from "./dom.js";
import { isUsable } from "./handwriting.js";
import { currentRoute, go, link, match, route } from "./router.js";
import { inAccountsMode, loadSession, onDeletedElsewhere, session } from "./session.js";
import { forgetQueues } from "./stroke-queue.js";
import { announce, clearWaitingToast, linkButton, loading, pageHead, problem } from "./ui.js";
import { accountView } from "./views/account.js";
import { addView } from "./views/add.js";
import { checkView } from "./views/check.js";
import { handView } from "./views/hand.js";
import { handsView } from "./views/hands.js";
import { newHandView } from "./views/new-hand.js";
import { joinView, resetView, signInForm } from "./views/sign-in.js";
import { writeView } from "./views/write.js";
import { MARK } from "./mark.js";

const APP = t("Handwriting");
const SHOW_LOADING_MS = 250;
const PUBLIC = new Set([joinView, resetView]);

route("", homeView);
route("write", writeView);
route("hands", handsView);
route("new", newHandView);
route("hands/:id", handView);
route("hands/:id/add", addView);
route("hands/:id/add/:way", addView);
route("hands/:id/check", checkView);
route("account", accountView);
route("join", joinView);
route("join/:token", joinView);
route("reset/:token", resetView);

const main = document.getElementById("main");
const header = document.getElementById("header");
let open = null; // the screen being shown
let visit = 0; // so a slow screen can't replace one opened after it

/** Writing is home once there is a handwriting to write with. */
async function homeView() {
  const hands = await api.hands();
  return { redirect: hands.some(isUsable) ? link("write") : link("hands") };
}

function languageMenu() {
  return h("details", { class: "language" },
    h("summary", { "aria-label": t("Language"), title: t("Language") }, h("span", { "aria-hidden": "true" }, "🌐")),
    h("ul", {}, Object.entries(languages).map(([code, data]) => h("li", {}, h("a", {
      href: `/?lang=${code}${location.hash}`, lang: code, dir: data.dir,
      "aria-current": code === locale ? "true" : null,
    }, data.name))),
    h("li", {}, h("a", { href: `/${locale}/support/` }, t("Support"))),
    h("li", {}, h("a", { href: `/${locale}/privacy/` }, t("Privacy")))));
}

function drawHeader() {
  const { path } = currentRoute();
  const tab = (label, href, here) => h("a", { href, "aria-current": here ? "page" : null }, label);
  replace(header,
    h("a", { class: "mark", href: "#/", "aria-label": APP },
      svg("svg", { viewBox: "0 0 64 64", "aria-hidden": "true" }, svg("path", { d: MARK }))),
    session.me?.account && h("nav", { "aria-label": t("Main") },
      tab(t("Write"), link("write"), path === "write"),
      tab(t("Handwritings"), link("hands"), path.startsWith("hands") || path === "new"),
      inAccountsMode() && tab(t("Account"), link("account"), path === "account")),
    languageMenu());
}

async function render({ first = false } = {}) {
  visit += 1;
  closeDialogs(); // they were about the last screen, and Back must not leave one behind
  clearWaitingToast();
  const mine = visit;
  const found = match();
  if (!session.me?.account && !PUBLIC.has(found?.view)) {
    leave(); // nothing of the last person's stays behind the form
    main.replaceChildren();
    await signIn({ again: false });
    if (mine === visit) render();
    return;
  }
  closeGate();
  drawHeader();
  const slow = setTimeout(() => {
    leave();
    replace(main, h("div", { class: "page" }, loading()));
  }, SHOW_LOADING_MS);

  let next;
  try {
    await finishDeletes(); // so the next screen doesn't still count them
    next = found ? await found.view(found.params, found.query) : missingPage();
  } catch (error) {
    if (isAbort(error)) return;
    if (!(error instanceof ApiError)) console.error(error);
    next = errorPage(error);
  } finally {
    clearTimeout(slow);
  }
  if (mine !== visit) {
    next.leave?.();
    return;
  }
  if (next.redirect) {
    go(next.redirect, { replace: true });
    return;
  }
  leave();
  announce(""); // what the last screen said no longer applies
  open = next;
  replace(main, next.el);
  document.title = next.title === APP ? APP : `${next.title} \u00b7 ${APP}`;
  scrollTo(0, 0);
  if (!first) main.querySelector("h1")?.focus({ preventScroll: true });
  next.mounted?.();
}

const closeDialogs = () => document.querySelectorAll("dialog[open]").forEach((d) => d.close());

function leave() {
  open?.leave?.();
  open = null;
}

const missingPage = () => ({
  title: t("Page not found"),
  el: h("div", { class: "page narrow" }, pageHead(t("Page not found")),
    h("div", { class: "actions" }, linkButton(t("Go to handwritings"), link("hands"), { kind: "primary" }))),
});

function errorPage(error) {
  const gone = error.code === "not_found";
  const retry = () => render();
  // The browser saying it is online doesn't mean the site can be reached yet, so ask the site itself.
  const waiting = error.code === "offline" && setInterval(() => api.me().then(retry, () => { /* still away */ }), 6000);
  const shown = error instanceof ApiError ? error : new Error(t("Something went wrong on this page."));
  return {
    title: gone ? t("Not found") : t("Problem"),
    leave: () => clearInterval(waiting),
    el: h("div", { class: "page narrow" },
      pageHead(gone ? t("Not found") : t("This page couldn\u2019t open")),
      problem(shown, gone ? null : retry),
      gone && h("div", { class: "actions" }, linkButton(t("Go to handwritings"), link("hands"), { kind: "primary" }))),
  };
}

// -- signing in ------------------------------------------------------------------------
//
// The form covers the open screen instead of replacing it, so anything typed or drawn
// is still there afterwards and the request that was refused can be sent again.

let gate = null;

function closeGate() {
  gate?.el.remove();
  gate = null;
  main.hidden = false;
  header.inert = false;
}

function signIn({ again }) {
  if (gate) return gate.finished;
  const before = again ? session.me?.account?.id : null;
  let finish;
  let refuse;
  const finished = new Promise((resolve, reject) => { finish = resolve; refuse = reject; });
  const form = signInForm({
    again: again && Boolean(before),
    onDone: (me) => {
      session.me = me;
      closeGate();
      drawHeader();
      if (before && before !== me.account.id) {
        // Someone else signed in. Nothing of the last person's may be sent as theirs.
        forgetQueues();
        refuse(new DOMException("Cancelled", "AbortError"));
        go("#/");
      } else finish();
    },
  });
  gate = { el: h("div", { class: "gate" }, form), finished };
  closeDialogs();
  main.hidden = true;
  header.inert = again;
  main.after(gate.el);
  if (!again) drawHeader();
  ([...form.querySelectorAll("input")].find((input) => !input.value) || form.querySelector("h1")).focus();
  return finished;
}

onSignedOut(() => signIn({ again: true }));
onDeletedElsewhere(() => {
  history.replaceState(null, "", "#/");
  location.reload(); // forgets everything this tab was holding
});

// -- start ---------------------------------------------------------------------------------

async function start() {
  drawHeader();
  const slow = setTimeout(() => replace(main, h("div", { class: "page" }, loading())), SHOW_LOADING_MS);
  try {
    await loadSession();
  } catch (error) {
    replace(main, h("div", { class: "page narrow" }, pageHead(APP), problem(error, start)));
    return;
  } finally {
    clearTimeout(slow);
  }
  addEventListener("hashchange", () => render());
  render({ first: true });
}

start();
