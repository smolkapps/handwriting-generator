// Who is using the app, and what this device remembers for them.

import { api } from "./api.js";

export const session = { me: null };

export async function loadSession() {
  session.me = await api.me();
  return session.me;
}

export const inAccountsMode = () => session.me?.mode === "accounts";

const DELETED = "handwriting:deleted";

/** An open tab still holds the text of a deleted account, and would write it back into this browser. */
export function tellOtherTabsDeleted(accountId) {
  try {
    localStorage.setItem(DELETED, accountId);
    localStorage.removeItem(DELETED);
  } catch { /* then nothing was stored here either */ }
}

export function onDeletedElsewhere(handler) {
  addEventListener("storage", (e) => {
    if (e.key === DELETED && e.newValue && e.newValue === session.me?.account?.id) handler();
  });
}

/** Values kept in this browser, separate for each account that uses it. */
export const device = {
  key: (name) => `handwriting:${session.me?.account?.id || "local"}:${name}`,

  get(name, fallback = null) {
    try {
      const raw = localStorage.getItem(this.key(name));
      return raw === null ? fallback : JSON.parse(raw);
    } catch {
      return fallback;
    }
  },

  /** False when the browser refuses, for example in private browsing or when full. */
  set(name, value) {
    try {
      localStorage.setItem(this.key(name), JSON.stringify(value));
      return true;
    } catch {
      return false;
    }
  },

  remove(name) {
    try {
      localStorage.removeItem(this.key(name));
    } catch { /* nothing was stored */ }
  },

  clear() {
    try {
      const mine = this.key("");
      Object.keys(localStorage).filter((k) => k.startsWith(mine)).forEach((k) => localStorage.removeItem(k));
    } catch { /* nothing was stored */ }
  },
};
