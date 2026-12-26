import { locale, reason, t } from "./i18n.js";

// The only module that talks to the server. Shapes are described in docs/studio-api.md.

export class ApiError extends Error {
  constructor(code, message, status = 0, retryAfter = 0) {
    super(message);
    this.code = code;
    this.status = status;
    this.retryAfter = retryAfter;
  }

  /** Worth sending again unchanged: the network dropped, or the server was busy. */
  get temporary() {
    return this.status === 0 || this.status === 429 || this.status >= 500;
  }
}

export const isAbort = (error) => error?.name === "AbortError";

const OFFLINE = t("Can't connect. Check your internet connection and try again.");
const SLOW = t("That took too long. Try again.");
const BROKEN = t("Something went wrong. Try again.");

let signInAgain = async () => {
  throw new ApiError("signed_out", t("Sign in to continue."), 401);
};

/** `handler` resolves once the same person has signed back in, so requests can carry on. */
export function onSignedOut(handler) {
  signInAgain = handler;
}

function toError(status, body, retryAfter) {
  const known = body?.error;
  const delay = Number(retryAfter) || 0;
  let message = known?.message ? reason(known.message) : BROKEN;
  if (locale !== "en-US" && known?.message && message === known.message) {
    const reference = /^Something went wrong on our side\. \(([0-9a-f]{8})\)$/.exec(message);
    message = reference ? t("Something went wrong on our side. ({reference})", { reference: reference[1] })
      : delay ? t("Try again in {seconds} seconds.", { seconds: delay })
        : t("This request could not be completed. Check your input and try again.");
  }
  return new ApiError(known?.code || "server", message, status, delay);
}

async function send(method, path, { json, body, type, signal, keepalive, timeout = 30000 } = {}) {
  const headers = {};
  if (method !== "GET") headers["X-Studio"] = "1";
  if (json !== undefined) headers["Content-Type"] = "application/json";
  else if (type) headers["Content-Type"] = type;

  const limit = new AbortController();
  const timer = setTimeout(() => limit.abort("timeout"), timeout);
  const cancel = () => limit.abort("cancelled");
  signal?.addEventListener("abort", cancel, { once: true });
  if (signal?.aborted) cancel();
  let response;
  try {
    response = await fetch(path, {
      method, headers, keepalive, signal: limit.signal, credentials: "same-origin",
      body: json !== undefined ? JSON.stringify(json) : body,
    });
    if (response.ok) return await read(response);
    const detail = await response.json().catch(() => null);
    throw toError(response.status, detail, response.headers.get("Retry-After"));
  } catch (error) {
    if (error instanceof ApiError) throw error;
    if (signal?.aborted) throw new DOMException("Cancelled", "AbortError");
    throw new ApiError("offline", limit.signal.aborted ? SLOW : OFFLINE);
  } finally {
    clearTimeout(timer);
    signal?.removeEventListener("abort", cancel);
  }
}

async function read(response) {
  if (response.status === 204) return null;
  const type = response.headers.get("Content-Type") || "";
  if (type.includes("application/json")) return response.json();
  return { blob: await response.blob(), headers: response.headers };
}

/** Send once, and once more after signing back in if the session had ended. */
async function request(method, path, options = {}) {
  try {
    return await send(method, path, options);
  } catch (error) {
    if (error.code !== "signed_out") throw error;
    await signInAgain();
    if (options.signal?.aborted) throw new DOMException("Cancelled", "AbortError");
    return send(method, path, options);
  }
}

/** Upload with progress, which fetch can't report. */
function upload(path, file, { onProgress, signal } = {}) {
  const attempt = () => new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("POST", path);
    xhr.setRequestHeader("X-Studio", "1");
    xhr.setRequestHeader("Content-Type", file.type || "application/octet-stream");
    xhr.responseType = "json";
    xhr.upload.onprogress = (e) => e.lengthComputable && onProgress?.(e.loaded / e.total);
    xhr.onload = () => (xhr.status < 300
      ? resolve(xhr.response)
      : reject(toError(xhr.status, xhr.response, xhr.getResponseHeader("Retry-After"))));
    xhr.onerror = () => reject(new ApiError("offline", OFFLINE));
    xhr.onabort = () => reject(new DOMException("Cancelled", "AbortError"));
    signal?.addEventListener("abort", () => xhr.abort(), { once: true });
    xhr.send(file);
  });
  return attempt().catch(async (error) => {
    if (error.code !== "signed_out") throw error;
    await signInAgain();
    return attempt();
  });
}

export const seg = encodeURIComponent;
const query = (params) => new URLSearchParams(
  Object.entries(params).filter(([, v]) => v !== undefined && v !== null && v !== ""),
).toString();

const hand = (id) => `/api/hands/${seg(id)}`;
const LONG = 240000;

export const api = {
  me: () => request("GET", "/api/me"),

  signIn: (email, password) => send("POST", "/api/session", { json: { email, password } }),
  signOut: () => send("DELETE", "/api/session"),
  createAccount: (details) => send("POST", "/api/accounts", { json: details }),
  resetPassword: (token, password) => send(
    "POST", "/api/password-reset", { json: { token, new_password: password } },
  ),
  updateAccount: (changes) => request("PATCH", "/api/account", { json: changes }),
  deleteAccount: (password) => request("DELETE", "/api/account", { json: { password } }),
  devices: () => request("GET", "/api/account/devices"),
  removeDevice: (id) => request("DELETE", `/api/account/devices/${seg(id)}`),
  link: (handId, to) => request("POST", "/api/link", { json: { hand: handId, to } }),

  hands: () => request("GET", "/api/hands").then((r) => r.hands),
  hand: (id, options) => request("GET", hand(id), options),
  createHand: (details) => request("POST", "/api/hands", { json: details }),
  updateHand: (id, changes) => request("PATCH", hand(id), { json: changes }),
  deleteHand: (id) => request("DELETE", hand(id)),
  exportHand: (id) => request("GET", `${hand(id)}/export`, { timeout: LONG }),
  importHand: (file) => request(
    "POST", "/api/hands/import", { body: file, type: "application/zip", timeout: LONG },
  ),

  words: (id, filter, options) => request("GET", `${hand(id)}/words?${query(filter)}`, options),
  saveWord: (id, word, changes) => request("PATCH", `${hand(id)}/words/${seg(word)}`, { json: changes }),
  deleteWord: (id, word) => request("DELETE", `${hand(id)}/words/${seg(word)}`, { keepalive: true }),
  deleteSource: (id, source) => request("DELETE", `${hand(id)}/sources/${seg(source)}`),

  prompts: (id, params) => request("GET", `${hand(id)}/prompts?${query(params)}`).then((r) => r.words),
  passage: (id) => request("GET", `${hand(id)}/passage`).then((r) => r.lines),
  learnStrokes: (id, words, source) => request(
    "POST", `${hand(id)}/strokes`, { json: source ? { words, source } : { words }, timeout: 60000 },
  ),
  addPhoto: (file, options) => upload("/api/photos", file, options),
  readPhoto: (photo, area) => request(
    "POST", `/api/photos/${seg(photo)}/text`, { json: area, timeout: LONG },
  ).then((r) => r.text),
  learnPhoto: (id, body) => request("POST", `${hand(id)}/learn`, { json: body, timeout: LONG }),

  sheet: (style) => request("GET", urls.sheet(style)),

  render: (body, signal) => request("POST", "/api/render", { json: body, signal, timeout: 60000 }),
  export: (body) => request("POST", "/api/export", { json: body, timeout: LONG }),
};

/** Addresses for images the browser loads by itself. */
export const urls = {
  specimen: (h, text, height) => `${hand(h.id)}/specimen.png?${query({
    text, height, ink: "#000000", v: h.revision,
  })}`,
  ink: (handId, word) => `${hand(handId)}/words/${seg(word)}/ink.png`,
  letter: (h, word, index) => `${hand(h.id)}/words/${seg(word)}/letter/${index}.png?v=${h.revision}`,
  photo: (id) => `/api/photos/${seg(id)}/preview.jpg`,
  sheet: (style) => `/api/sheet.pdf?${query({ style })}`,
};
