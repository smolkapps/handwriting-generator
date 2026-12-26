// Create a handwriting: whose it is, which hand, which style.

import { t } from "../i18n.js";
import { api } from "../api.js";
import { freeName, suggestName } from "../handwriting.js";
import { h } from "../dom.js";
import { go, link } from "../router.js";
import { keptDetails } from "../kept.js";
import { button, choices, field, filePicker, pageHead, toast, toastError, whileBusy } from "../ui.js";

export async function newHandView() {
  const hands = await api.hands();
  return newHandPage(hands);
}

export function newHandPage(hands) {
  const taken = hands.map((hand) => hand.name);
  const answers = { mine: true, writer: "", side: "right", style: "" };
  let nameIsTheirs = false;
  let created = false; // a second tap can land after the first one is done and before the screen changes

  const nameInput = h("input", {
    type: "text", maxlength: 80, required: true, autocomplete: "off",
    oninput: () => { nameIsTheirs = nameInput.value.trim() !== ""; },
  });
  const suggest = () => {
    if (!nameIsTheirs) {
      const writer = answers.mine ? "" : answers.writer.trim() || t("Someone");
      nameInput.value = suggestName({ ...answers, writer }, taken);
    }
  };
  const writerInput = h("input", {
    type: "text", maxlength: 80, autocomplete: "off", autocapitalize: "words",
    oninput: () => { answers.writer = writerInput.value; suggest(); },
  });
  const writer = field(t("Their name"), writerInput);
  writer.hidden = true;
  const name = field(t("Name for this handwriting"), nameInput);
  const submit = button(t("Create handwriting"), { kind: "primary", type: "submit" });

  const answer = (key) => (value) => {
    answers[key] = value;
    writer.hidden = answers.mine;
    suggest();
    if (key === "mine" && !value) writerInput.focus();
  };

  const form = h("form", {
    class: "form",
    novalidate: true,
    onsubmit: (e) => {
      e.preventDefault();
      if (created) return undefined;
      writer.showError("");
      name.showError("");
      if (!answers.mine && !answers.writer.trim()) return writer.showError(t("Enter their name."));
      if (!nameInput.value.trim()) return name.showError(t("Enter a name."));
      if (taken.includes(nameInput.value.trim())) return name.showError(t("You already have a handwriting with this name. Choose another name."));
      return whileBusy(submit, t("Creating"), async () => {
        try {
          const hand = await api.createHand({
            name: nameInput.value, writer: answers.mine ? "" : answers.writer.trim(),
            side: answers.side, style: answers.style,
          });
          created = true;
          if (form.isConnected) go(link("hands", hand.id, "add"));
        } catch (error) {
          name.showError(error.message);
        }
      });
    },
  },
  choices(t("Whose handwriting is it?"), [[true, t("Mine")], [false, t("Someone else\u2019s")]], true, answer("mine")),
  writer,
  choices(t("Which hand do they write with?"), [["right", t("Right")], ["left", t("Left")]], "right", answer("side")),
  choices(t("Are the letters joined?"), [
    ["print", t("No (print)")], ["cursive", t("Yes (cursive)")], ["mixed", t("Some are")], ["", t("Not sure")],
  ], null, answer("style")),
  name,
  h("div", { class: "actions" }, submit));

  const sideLegend = form.querySelectorAll("legend")[1];
  const wordSide = () => {
    sideLegend.textContent = answers.mine ? t("Which hand do you write with?") : t("Which hand do they write with?");
  };
  form.addEventListener("change", wordSide);
  wordSide();
  suggest();

  const first = hands.length === 0;
  return {
    title: t("New handwriting"),
    el: h("div", { class: "page narrow" },
      pageHead(t("New handwriting"), { back: !first && { label: t("Handwritings"), href: link("hands") } }),
      first && h("p", { class: "lead" },
        t("First, write a few words by hand. Then type new text to make a page in your handwriting.")),
      h("p", { class: "hint" }, t("Handwriting learning supports A–Z, digits 0–9, and common punctuation. Other scripts are not supported.")),
      form,
      keptDetails(),
      h("div", { class: "aside-action" },
        h("p", { class: "muted" }, t("If you saved a handwriting with Export, you can bring it back.")),
        importPicker(taken))),
  };
}

/** `taken` are the names in use, so a second copy can be told from the first. */
export function importPicker(taken) {
  const picker = filePicker(t("Import a file"), {
    accept: ".zip,application/zip",
    kind: "plain",
    onpick: async (file) => {
      try {
        const hand = await api.importHand(file);
        const name = freeName(hand.name, taken);
        if (name !== hand.name) {
          await api.updateHand(hand.id, { name });
          toast(t("You already have “{original}”, so this copy is called “{name}”.", { original: hand.name, name }));
        }
        if (picker.isConnected) go(link("hands", hand.id));
      } catch (error) {
        toastError(error);
      }
    },
  });
  return picker;
}
