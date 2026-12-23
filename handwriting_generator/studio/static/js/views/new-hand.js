// Create a handwriting: whose it is, which hand, which style.

import { api } from "../api.js";
import { suggestName } from "../handwriting.js";
import { h } from "../dom.js";
import { go, link } from "../router.js";
import { button, choices, field, filePicker, pageHead, toastError, whileBusy } from "../ui.js";

export async function newHandView() {
  const hands = await api.hands();
  return newHandPage(hands);
}

export function newHandPage(hands) {
  const taken = hands.map((hand) => hand.name);
  const answers = { mine: true, writer: "", side: "right", style: "" };
  let nameIsTheirs = false;

  const nameInput = h("input", {
    type: "text", maxlength: 80, required: true, autocomplete: "off",
    oninput: () => { nameIsTheirs = nameInput.value.trim() !== ""; },
  });
  const suggest = () => {
    if (!nameIsTheirs) {
      const writer = answers.mine ? "" : answers.writer.trim() || "Someone";
      nameInput.value = suggestName({ ...answers, writer }, taken);
    }
  };
  const writerInput = h("input", {
    type: "text", maxlength: 80, autocomplete: "off", autocapitalize: "words",
    oninput: () => { answers.writer = writerInput.value; suggest(); },
  });
  const writer = field("Their name", writerInput);
  writer.hidden = true;
  const name = field("Name for this handwriting", nameInput);
  const submit = button("Create handwriting", { kind: "primary", type: "submit" });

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
      writer.showError("");
      name.showError("");
      if (!answers.mine && !answers.writer.trim()) return writer.showError("Enter their name.");
      if (!nameInput.value.trim()) return name.showError("Enter a name.");
      return whileBusy(submit, "Creating", async () => {
        try {
          const hand = await api.createHand({
            name: nameInput.value, writer: answers.mine ? "" : answers.writer.trim(),
            side: answers.side, style: answers.style,
          });
          go(link("hands", hand.id, "add"));
        } catch (error) {
          name.showError(error.message);
        }
      });
    },
  },
  choices("Whose handwriting is it?", [[true, "Mine"], [false, "Someone else\u2019s"]], true, answer("mine")),
  writer,
  choices("Which hand do they write with?", [["right", "Right"], ["left", "Left"]], "right", answer("side")),
  choices("How is it written?", [
    ["print", "Print"], ["cursive", "Cursive"], ["mixed", "A mix"], ["", "Not sure"],
  ], null, answer("style")),
  name,
  h("div", { class: "actions" }, submit));

  const sideLegend = form.querySelectorAll("legend")[1];
  const wordSide = () => {
    sideLegend.textContent = answers.mine ? "Which hand do you write with?" : "Which hand do they write with?";
  };
  form.addEventListener("change", wordSide);
  wordSide();
  suggest();

  const first = hands.length === 0;
  return {
    title: "New handwriting",
    el: h("div", { class: "page narrow" },
      pageHead("New handwriting", { back: !first && { label: "Handwritings", href: link("hands") } }),
      first && h("p", { class: "lead" },
        "Write some words so your letters can be learned. After that, anything you type can be put on a page in your handwriting."),
      form,
      h("div", { class: "aside-action" },
        h("p", { class: "muted" }, "Already exported one from here?"),
        importPicker())),
  };
}

export function importPicker(kind = "plain") {
  return filePicker("Import a file", {
    accept: ".zip,application/zip",
    kind,
    onpick: async (file) => {
      try {
        const hand = await api.importHand(file);
        go(link("hands", hand.id));
      } catch (error) {
        toastError(error);
      }
    },
  });
}
