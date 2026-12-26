// Learn from a photo: of a passage just copied onto paper, or of something written earlier.

import { ApiError, api, isAbort, urls } from "../api.js";
import { Cropper, turned } from "../cropper.js";
import { h, replace } from "../dom.js";
import { count } from "../handwriting.js";
import { PHOTO_KEPT } from "../kept.js";
import { saveFile } from "../save-file.js";
import { device, session } from "../session.js";
import {
  button, clearWaitingToast, field, filePicker, loading, problem, toast, toastError, whileBusy,
} from "../ui.js";
import { phoneButton } from "./phone-link.js";

const ACCEPT = "image/*,application/pdf";
const PHOTO_LIFETIME = 55 * 60 * 1000; // the server keeps photos for an hour

/** Pages being learned right now, by draft. Coming back to one waits for it instead of offering to learn it again. */
const learning = new Map();

function loadImage(src) {
  const img = new Image();
  img.src = src;
  return img.decode().then(() => img, () => {
    throw new ApiError("offline", "The photo was sent, but it couldn\u2019t be shown here. Check your connection and try again.");
  });
}

export async function photoWriting({ hand, way, showResult }) {
  const paper = way === "paper";
  const draftName = `photo:${hand.id}:${way}`;
  const upload = new AbortController();
  const el = h("section", { class: "photo-writing" });

  // What has been done so far. Kept on the device so an error or a reload loses nothing.
  let draft = { photo: null, turn: 0, crop: null, text: null, lines: null, at: 0, ...device.get(draftName, {}) };
  let image = null;

  const save = (changes) => {
    draft = { ...draft, ...changes };
    device.set(draftName, draft);
  };
  const show = (...content) => {
    replace(el, content);
    if (el.isConnected) {
      el.querySelector("h2")?.focus({ preventScroll: true });
      scrollTo(0, 0);
    }
  };
  const heading = (text) => h("h2", { tabindex: "-1" }, text);

  // The page being copied stays the same until its photo has been learned.
  if (paper && !draft.lines) save({ lines: await api.passage(hand.id) });
  const lines = draft.lines || [];
  const passage = lines.join("\n");

  // -- 1. choose a photo ---------------------------------------------------------------

  function chooseStep(error, { sheet = false, retry = null } = {}) {
    const touch = matchMedia("(pointer: coarse)").matches;
    const pick = filePicker(touch ? "Take or choose a photo" : "Choose a photo", {
      accept: ACCEPT, onpick: (file) => sendPhoto(file),
    });
    const trouble = error && problem(error, retry);
    if (paper) {
      show(
        heading("Write this on paper by hand"),
        h("p", {}, `Use any paper and a dark pen. ${hand.writer
          ? `Ask ${hand.writer} to write it the way they normally write.`
          : "Write the way you normally write."} A new line can start anywhere.`),
        h("div", { class: "passage" }, lines.map((line) => h("p", {}, line))),
        h("h2", {}, "Then take a photo of the page"),
        h("p", {}, "Put the page flat, in even light. The whole page must be in the photo."),
        !sheet && trouble,
        h("div", { class: "actions" }, pick, phoneButton(hand.id, "Use your phone\u2019s camera", way)),
        h("p", { class: "muted" }, PHOTO_KEPT),
        sheetOffer(sheet && trouble),
      );
    } else {
      show(
        heading("Use a letter, a list or a notebook page"),
        h("p", {}, "Choose a photo or scan of something already handwritten. A page of ordinary sentences works best."),
        trouble,
        h("div", { class: "actions" }, pick, phoneButton(hand.id, "Use your phone\u2019s camera", way)),
        h("p", { class: "muted" }, PHOTO_KEPT),
      );
    }
    if (trouble) trouble.scrollIntoView({ block: "center" });
  }

  /** The photo is with the server already; only its picture has to arrive. */
  async function openPhoto() {
    show(heading("Opening the photo"), h("progress", { max: 1, "aria-label": "Opening the photo" }));
    try {
      image = await loadImage(urls.photo(draft.photo.id));
      cropStep();
    } catch (error) {
      if (!upload.signal.aborted) chooseStep(error, { retry: openPhoto });
    }
  }

  const sheetStyle = hand.style === "cursive" ? "cursive" : "print";

  /** Opened from an iPad home screen there is no download, and following the link would lose the page. */
  async function getSheet(e) {
    if (!navigator.standalone) return;
    e.preventDefault();
    try {
      const { blob } = await api.sheet(sheetStyle);
      saveFile(blob, "Handwriting sheet.pdf");
    } catch (error) {
      toastError(error);
    }
  }

  function sheetOffer(trouble) {
    return h("div", { class: "aside-action" },
      h("p", {}, "If you want lines to write on, ",
        h("a", { href: urls.sheet(sheetStyle), download: "", onclick: getSheet }, "download a sheet to print"),
        ". Write on it, take a photo that shows all four black corner squares, and add that photo here."),
      trouble && [trouble, h("p", {}, "If the page in the photo is not the printed sheet, use the button above this part instead.")],
      filePicker("Add a photo of the sheet", { accept: ACCEPT, kind: "plain", onpick: (file) => sendPhoto(file, true) }));
  }

  async function sendPhoto(file, sheet = false) {
    const refuse = (message) => (image ? toast(message, { stay: true }) : chooseStep(new Error(message), { sheet }));
    const { image_bytes: most } = session.me.limits;
    clearWaitingToast(); // it was about the last file
    if (file.type && !/^image\/|^application\/pdf$/.test(file.type)) {
      refuse("That file is not a photo or a PDF. Choose one of those.");
      return;
    }
    if (file.size > most) {
      refuse(`That file is ${Math.ceil(file.size / 1048576)} MB. Use one under ${Math.floor(most / 1048576)} MB.`);
      return;
    }
    const bar = h("progress", { max: 1, value: 0, "aria-label": "Sending the photo" });
    const label = heading("Sending the photo");
    const attempt = new AbortController();
    upload.signal.addEventListener("abort", () => attempt.abort());
    show(label, bar, h("div", { class: "actions" }, button("Cancel", { onclick: () => attempt.abort() })));
    try {
      const photo = await api.addPhoto(file, {
        signal: attempt.signal,
        onProgress: (part) => {
          bar.value = part;
          if (part === 1) { label.textContent = "Opening the photo"; bar.removeAttribute("value"); }
        },
      });
      if (sheet) {
        const status = h("div", {});
        show(heading("Learning from the sheet"), status);
        await learn({ photo: photo.id, sheet: true }, status);
        return;
      }
      // Text typed for another letter doesn't fit this one. A retake of the copied page keeps its corrections.
      save({ photo, turn: 0, crop: null, at: Date.now(), ...(image && !paper ? { text: null } : {}) });
      image = null;
      await openPhoto();
    } catch (error) {
      if (upload.signal.aborted) return;
      if (image) {
        cropStep(); // the photo that was open is still there
        toastError(error);
      } else chooseStep(isAbort(error) ? null : error, { sheet });
    }
  }

  // -- 2. turn and crop -----------------------------------------------------------------

  function cropStep() {
    const cropper = new Cropper(image, { turn: draft.turn, crop: draft.crop, onChange: () => save(cropper.value) });
    const status = h("div", {});
    const learnNow = button("Learn from this page", {
      kind: "primary",
      onclick: () => whileBusy(learnNow, "Learning", () => learn(request(), status)),
    });
    const toText = button(paper ? "Edit the words" : "Next", {
      kind: paper ? "plain" : "primary", onclick: () => textStep(),
    });
    show(
      heading("Show where the writing is"),
      h("p", {}, "Turn the photo until the writing is the right way up. Then drag the corners until only the writing is inside the frame."),
      h("div", { class: "actions crop-tools" },
        button("Turn left", { onclick: () => cropper.rotate(-1) }),
        button("Turn right", { onclick: () => cropper.rotate(1) })),
      cropper.el,
      status,
      h("div", { class: "actions sticky-actions" }, paper ? [learnNow, toText] : toText),
      startOver(),
    );
    if (innerHeight <= 500) cropper.el.scrollIntoView(); // a phone held sideways
  }

  /** Everything done to this photo stays until another one has been picked. */
  const startOver = () => h("div", {}, filePicker("Choose another photo", {
    accept: ACCEPT, kind: "quiet", onpick: (file) => sendPhoto(file),
  }));

  const request = () => {
    const body = { photo: draft.photo.id, text: draft.text ?? passage, turn: draft.turn };
    if (draft.crop) body.crop = draft.crop;
    return body;
  };

  // -- 3. what the page says --------------------------------------------------------------

  async function textStep() {
    const picture = turned(image, draft.turn, draft.crop);
    picture.setAttribute("role", "img");
    picture.setAttribute("aria-label", "The part of the photo you marked");
    const pane = h("div", { class: "photo-pane", tabindex: "0", role: "group", "aria-label": "Photo" }, picture);
    const larger = button("Zoom in", {
      onclick: () => {
        const on = pane.classList.toggle("zoomed");
        larger.textContent = on ? "Zoom out" : "Zoom in";
      },
    });
    const area = h("textarea", {
      rows: 12, spellcheck: "false", autocapitalize: "off", autocomplete: "off",
      value: draft.text ?? passage,
      oninput: () => save({ text: area.value }),
      onselect: follow, onclick: follow, onkeyup: follow,
    });
    // Keep the photo near the line being checked.
    function follow() {
      const before = area.value.slice(0, area.selectionStart).split("\n").length - 0.5;
      const part = before / Math.max(1, area.value.split("\n").length);
      pane.scrollTop = part * pane.scrollHeight - pane.clientHeight / 2;
    }
    const text = field("What the page says", area, {
      hint: paper
        ? "If you wrote a word differently, change it here to what you wrote."
        : "Type every word exactly as it is written, line by line. Do not type words that are crossed out.",
    });
    const reading = h("div", {});
    const status = h("div", {});
    const learnNow = button("Learn from this page", {
      kind: "primary",
      onclick: () => {
        text.showError("");
        if (!area.value.trim()) return text.showError("Type what the page says first.");
        save({ text: area.value });
        return whileBusy(learnNow, "Learning", () => learn(request(), status));
      },
    });
    show(
      heading("Check the words"),
      reading,
      h("div", { class: "photo-text" }, h("div", { class: "photo-side" }, pane, h("div", { class: "actions" }, larger)), h("div", {}, text)),
      status,
      h("div", { class: "actions sticky-actions" }, learnNow, button("Back to the photo", { onclick: cropStep })),
      startOver(),
    );
    if (draft.text !== null || paper) return;
    if (!session.me.features.read_photos) return;
    await readText(area, reading);
  }

  async function readText(area, status) {
    replace(status, loading("Reading the photo"));
    area.readOnly = true;
    try {
      const { turn, crop } = draft;
      const found = await api.readPhoto(draft.photo.id, crop ? { turn, crop } : { turn });
      if (!area.value) area.value = found;
      if (found) save({ text: area.value });
      replace(status, h("p", { role: "status" }, found
        ? "This is a guess at what the photo says. Some words will be wrong or missing, so correct them before you go on."
        : "The photo couldn\u2019t be read. Type what it says, line by line."));
    } catch (error) {
      if (error.code === "not_found") return photoGone();
      replace(status, problem(error, () => readText(area, status), "Read it again"));
    } finally {
      area.readOnly = false;
    }
    return undefined;
  }

  // -- 4. learn -----------------------------------------------------------------------------

  async function learn(body, status, work = api.learnPhoto(hand.id, body)) {
    replace(status, loading("Learning the letters. A full page takes a few seconds."));
    if (!body.sheet) learning.set(draftName, work);
    try {
      const result = await work;
      if (!body.sheet && result.added.length) device.remove(draftName);
      if (el.isConnected) showResult(result, { what: "page" });
      else toast(`${count(result.added.length, "word")} learned in ${hand.name}.`);
    } catch (error) {
      if (!el.isConnected) toastError(error);
      else if (body.sheet) chooseStep(error, { sheet: true });
      else if (error.code === "not_found") photoGone();
      else replace(status, problem(error));
    } finally {
      if (learning.get(draftName) === work) learning.delete(draftName);
    }
  }

  async function keepLearning() {
    const status = h("div", {});
    show(heading("Learning from this page"), status);
    await learn({}, status, learning.get(draftName));
    if (status.querySelector(".problem")) status.append(button("Back to the photo", { onclick: () => (image ? cropStep() : chooseStep()) }));
  }

  function photoGone() {
    save({ photo: null, turn: 0, crop: null });
    image = null;
    chooseStep(new Error("Photos are deleted after about an hour, and this one is gone. Choose it again. Any text you typed is still here."));
  }

  // -- start, or carry on -----------------------------------------------------------------------

  if (draft.photo && Date.now() - draft.at < PHOTO_LIFETIME) {
    try {
      image = await loadImage(urls.photo(draft.photo.id));
    } catch {
      if (navigator.onLine) save({ photo: null });
    }
  } else if (draft.photo) save({ photo: null });

  if (learning.has(draftName)) keepLearning();
  else if (image) {
    if (draft.text !== null) textStep();
    else cropStep();
  } else chooseStep();

  el.addEventListener("dragover", (e) => e.preventDefault());
  el.addEventListener("drop", (e) => {
    e.preventDefault();
    const [file] = e.dataTransfer.files;
    if (file && !image) sendPhoto(file);
  });

  return { el, leave: () => upload.abort() };
}
