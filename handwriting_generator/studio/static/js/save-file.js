// Hand a finished file to the person. Apps opened from the iPhone or iPad home screen
// can't download, so those get the share sheet, where the file can be saved or sent.

import { t } from "./i18n.js";
import { h } from "./dom.js";
import { button, openDialog, toastError } from "./ui.js";

const fromHomeScreen = () => navigator.standalone === true;

export const canShare = (file) => Boolean(navigator.canShare?.({ files: [file] }));

export function saveFile(blob, name) {
  const file = new File([blob], name.replace(/[/\\:]+/g, "-"), { type: blob.type });
  if (fromHomeScreen() && canShare(file)) {
    offerShare(file);
    return;
  }
  const url = URL.createObjectURL(file);
  const a = h("a", { href: url, download: file.name, hidden: true });
  document.body.append(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 60000);
}

/** Sharing must start from a tap, and making the file took too long for the first one to count. */
export function offerShare(file) {
  const dialog = openDialog(t("Your file is ready"), h("p", {}, file.name), {
    actions: [button(t("Save or share"), {
      kind: "primary",
      onclick: async () => {
        try {
          await navigator.share({ files: [file] });
          dialog.close();
        } catch (error) {
          if (error.name !== "AbortError") toastError(error);
        }
      },
    })],
  });
}
