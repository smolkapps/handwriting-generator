// Plain answers about what happens to someone's writing. Each line has to stay true:
// docs/studio-api.md and studio/photos.py say what is stored and for how long.

import { h } from "./dom.js";
import { inAccountsMode } from "./session.js";
import { list } from "./ui.js";

export const PHOTO_KEPT = "While this studio is running, the photo is deleted once its words are learned, or after about an hour. Pictures of the single words, and the text typed for them, are kept.";

export function whatIsKept() {
  const accounts = inAccountsMode();
  return list([
    "A picture of each word you add, what it says, and which letter is where. The words of a letter or page stay in their order. All of it is kept until you delete it.",
    "While this studio is running, photos of whole pages are deleted once their words are learned, or after about an hour. If the studio is closed first, leftover photo files stay until the studio is started again. On that next start, photos older than about an hour are removed.",
    accounts
      ? "What you type to make a page is kept in this browser, even after you sign out. It is sent to this site to draw the page, and is not saved there."
      : "What you type to make a page is kept in this browser.",
    `What you typed for a photo is kept in this browser until its words are learned${accounts ? ", even after you sign out" : ""}.`,
    accounts && "Your name, your email address, and which devices are signed in.",
    accounts
      ? "Other people who sign in can\u2019t see any of this. The person who runs this site can open the files on the server, and may keep backup copies."
      : "All of it stays on the computer that runs this app. It is not sent anywhere else.",
    accounts && "This app uses it only to make your pages, and sends it to no one else.",
    accounts
      ? "A word, a handwriting or your account is deleted from this site at once when you delete it. Backup copies can last longer."
      : "A word or a handwriting is deleted at once when you delete it.",
  ].filter(Boolean));
}

/** The same answers behind one line, for screens that have something else to do. */
export const keptDetails = () => h("details", { class: "kept" }, h("summary", {}, "What is kept, and who can see it"), whatIsKept());
