// Shared interface pieces: buttons, fields, dialogs, messages.

import { t } from "./i18n.js";
import { add, h, replace, svg, uid } from "./dom.js";
import { isAbort } from "./api.js";

// -- buttons -------------------------------------------------------------------

/** kind: "primary", "plain" (outlined, the default), "quiet" (text only) or "danger". */
export function button(label, { kind = "plain", ...props } = {}) {
  return h("button", { type: "button", class: `btn ${kind}`, ...props }, label);
}

export function linkButton(label, href, { kind = "plain", ...props } = {}) {
  return h("a", { href, class: `btn ${kind}`, ...props }, label);
}

/** Run async work from a button: no double presses, and a changed label while it runs. */
export async function whileBusy(btn, label, work) {
  if (btn.getAttribute("aria-disabled") === "true") return undefined;
  const before = [...btn.childNodes];
  btn.setAttribute("aria-disabled", "true");
  clearWaitingToast(); // it was about the last try
  if (label) replace(btn, label);
  try {
    return await work();
  } finally {
    btn.removeAttribute("aria-disabled");
    if (label) replace(btn, before);
  }
}

export function chevron(direction) {
  const d = direction === "left" ? "M12.5 4.5 7 10l5.5 5.5" : "M7.5 4.5 13 10l-5.5 5.5";
  return svg("svg", { class: "chevron", viewBox: "0 0 20 20", "aria-hidden": "true" }, svg("path", { d }));
}

export function backLink(label, href) {
  return h("a", { class: "back", href }, chevron("left"), h("span", {}, label));
}

// -- page furniture --------------------------------------------------------------

/** Optional way back, the page title, and any actions that belong beside it. */
export function pageHead(title, { back, actions } = {}) {
  return h("header", { class: "page-head" },
    back && backLink(back.label, back.href),
    h("div", { class: "page-title" }, h("h1", { tabindex: "-1" }, title), actions));
}

export const loading = (text = t("Loading")) => h("p", { class: "loading muted", role: "status" }, text);

export function problem(error, retry, label = t("Try again")) {
  return h("div", { class: "problem", role: "alert" },
    h("p", {}, error.message),
    retry && button(label, { onclick: retry }));
}

// -- fields ------------------------------------------------------------------------

export function field(label, input, { hint, after } = {}) {
  input.id ||= uid("field");
  if (input.type === "text" && !input.hasAttribute("dir")) input.dir = "auto";
  const error = h("p", { class: "field-error", id: `${input.id}-error`, role: "alert", hidden: true });
  const describedBy = [`${input.id}-error`];
  const note = hint && h("p", { class: "hint", id: `${input.id}-hint` }, hint);
  if (note) describedBy.push(note.id);
  input.setAttribute("aria-describedby", describedBy.join(" "));
  const el = h("div", { class: "field" }, h("label", { for: input.id }, label), note, input, after, error);
  el.input = input;
  el.showError = (message) => {
    error.textContent = message || "";
    error.hidden = !message;
    input.setAttribute("aria-invalid", String(Boolean(message)));
    if (message) input.focus();
  };
  input.addEventListener("input", () => !error.hidden && el.showError(""));
  return el;
}

/** One choice out of a few, as real radio buttons. options: [value, label, content?] */
export function choices(legend, options, value, onchange, { className = "", hideLegend = false } = {}) {
  const name = uid("choice");
  return h("fieldset", { class: `choices ${className}` },
    h("legend", { class: hideLegend ? "visually-hidden" : null }, legend),
    h("div", { class: "choice-row" }, options.map(([option, label, content]) => h("label", { class: "choice" },
      h("input", {
        type: "radio", name, value: option, checked: option === value,
        "aria-label": content ? label : null,
        onchange: () => onchange(option),
      }),
      h("span", {}, content || label)))));
}

export function slider(label, { min, max, step, value, describe, onchange }) {
  const id = uid("range");
  const out = h("output", { for: id, class: "muted" }, describe(value));
  const input = h("input", {
    id, type: "range", min, max, step, value: String(value), "aria-valuetext": describe(value),
    oninput: () => {
      const now = Number(input.value);
      out.textContent = describe(now);
      input.setAttribute("aria-valuetext", describe(now));
      onchange(now);
    },
  });
  return h("div", { class: "field slider" }, h("div", { class: "slider-head" }, h("label", { for: id }, label), out), input);
}

/** A button that opens the file picker, or the camera on phones. */
export function filePicker(label, { accept, kind = "primary", onpick }) {
  const input = h("input", {
    type: "file", accept, class: "visually-hidden",
    onchange: () => {
      const [file] = input.files;
      input.value = "";
      if (file) onpick(file);
    },
  });
  return h("label", { class: `btn ${kind} file` }, input, label);
}

// -- dialogs -------------------------------------------------------------------------

export function openDialog(title, content, { actions = [], className = "", onclose } = {}) {
  const heading = h("h2", { id: uid("dialog"), tabindex: "-1" }, title);
  const el = h("dialog", { class: `dialog ${className}`, "aria-labelledby": heading.id },
    h("div", { class: "dialog-body" },
      h("div", { class: "dialog-head" }, heading,
        h("button", { type: "button", class: "close", "aria-label": t("Close"), onclick: () => el.close() },
          svg("svg", { viewBox: "0 0 20 20", "aria-hidden": "true" }, svg("path", { d: "m5 5 10 10M15 5 5 15" })))),
      content,
      actions.length > 0 && h("div", { class: "actions" }, actions)));
  const opener = document.activeElement;
  el.addEventListener("click", (e) => e.target === el && el.close());
  el.addEventListener("close", () => {
    if (el.contains(region)) document.body.append(region);
    el.remove();
    onclose?.();
    if (opener?.isConnected) opener.focus({ preventScroll: true });
  });
  document.body.append(el);
  el.showModal();
  if (!el.querySelector("[autofocus]")) heading.focus();
  return el;
}

export function confirmDialog({ title, text, confirm, danger = false, extra = [] }) {
  return new Promise((resolve) => {
    let answer = false;
    const el = openDialog(title, h("p", {}, text), {
      onclose: () => resolve(answer),
      actions: [
        button(confirm, {
          kind: danger ? "danger" : "primary",
          onclick: () => { answer = true; el.close(); },
        }),
        button(t("Cancel"), { onclick: () => el.close() }),
        extra,
      ],
    });
  });
}

// -- messages --------------------------------------------------------------------------

const region = h("div", { class: "toasts", role: "status", "aria-live": "polite" });
const quietRegion = h("div", { class: "visually-hidden", role: "status", "aria-live": "polite" });
document.body.append(region, quietRegion);
let toastTimer;

/** A short message about something that just happened, with an optional way to reverse it. Returns a way to take it down. */
export function toast(text, { action, stay = false } = {}) {
  clearTimeout(toastTimer);
  // An open dialog covers the rest of the page, so the message goes inside it.
  const home = document.querySelector("dialog[open]") || document.body;
  if (region.parentElement !== home) home.append(region);
  const close = () => el.remove();
  const el = h("div", { class: "toast" }, h("p", {}, text),
    action && h("button", {
      type: "button", class: "btn quiet",
      onclick: () => { close(); action.run(); },
    }, action.label),
    stay && h("button", { type: "button", class: "btn quiet", onclick: close }, t("Dismiss")));
  replace(region, el);
  region.dataset.stay = stay ? "yes" : "";
  if (!stay) toastTimer = setTimeout(close, action ? 8000 : 5000);
  return close;
}

/** A message that waits to be dismissed is about the screen it appeared on, so it goes when that does. */
export function clearWaitingToast() {
  if (region.dataset.stay) region.replaceChildren();
}

export function toastError(error) {
  if (isAbort(error)) return;
  toast(error.message, { stay: true });
  if (error.code === "offline") addEventListener("online", clearWaitingToast, { once: true });
}

/** Tell screen readers without changing what is on screen. */
export function announce(text) {
  quietRegion.textContent = "";
  setTimeout(() => { quietRegion.textContent = text; }, 50);
}

export function list(items) {
  return add(h("ul", { class: "plain-list" }), items.map((item) => h("li", {}, item)));
}
