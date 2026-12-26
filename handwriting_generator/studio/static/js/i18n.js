// Catalogs are bundled with Studio. No translation request leaves this server.
const sourceLocale = "en-US";
const read = async (name) => {
  const response = await fetch(`/locales/${name}.json`);
  if (!response.ok) throw new Error(`Locale resource: ${response.status}`);
  return response.json();
};

let selected = document.documentElement.lang;
let catalog;
export let languages = {};
try {
  const [registry, messages] = await Promise.all([read("index"), read(selected)]);
  languages = registry.languages;
  catalog = messages;
} catch (error) {
  console.error(error);
  selected = sourceLocale;
  document.documentElement.lang = sourceLocale;
  document.documentElement.dir = "ltr";
}

export const locale = selected;
const rtl = document.documentElement.dir === "rtl";
const isolation = /[\u202a-\u202e\u2066-\u2069]/g;

export function t(message, values = {}) {
  const translated = reason(message);
  return translated.replace(/\{([a-z][a-z0-9_]*)\}/gi, (slot, key) => {
    if (!Object.hasOwn(values, key)) return slot;
    const value = values[key];
    const text = typeof value === "number" ? value.toLocaleString(locale) : String(value);
    return rtl ? `\u2068${text.replace(isolation, "")}\u2069` : text;
  });
}

export function reason(message) {
  return catalog && Object.hasOwn(catalog.messages, message) ? catalog.messages[message] : message;
}

export const number = (value, options) => value.toLocaleString(locale, options);
export const date = (value, options) => value.toLocaleDateString(locale, options);
