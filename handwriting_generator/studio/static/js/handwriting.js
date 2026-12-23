// What the interface knows about a handwriting: its picture, its facts and its gaps.

import { urls } from "./api.js";
import { h, setStyle } from "./dom.js";

const LOWER = "abcdefghijklmnopqrstuvwxyz";
const UPPER = LOWER.toUpperCase();
const DIGITS = "0123456789";
const COMMON = "aeiourtnshdl";
const CHARSET = new Set(`${LOWER}${UPPER}${DIGITS}.,!?'"-:;()&@#/$%`);

/** Everyday typing that is written the same way by hand. */
const SAME_BY_HAND = { "\u2018": "'", "\u2019": "'", "\u201c": '"', "\u201d": '"', "\u2013": "-", "\u2014": "-" };

/** Marks too small to make out on their own, or that screen readers skip. */
const NAMES = {
  ".": "period", ",": "comma", "'": "apostrophe", '"': "quotation mark", "-": "hyphen", ":": "colon", ";": "semicolon",
};
export const charName = (c) => NAMES[SAME_BY_HAND[c] || c] || c;

const SPECIMENS = [
  "the quick brown fox", "written by hand", "one fine morning", "a long letter", "hello again", "on and on",
];

/** Enough letters that ordinary text comes out in this handwriting, bar the odd rare one. */
export function isUsable(hand) {
  const gaps = [...LOWER].filter((c) => hand.missing.includes(c));
  return gaps.length <= 4 && !gaps.some((c) => COMMON.includes(c));
}

/** A line to show this handwriting with, avoiding letters it doesn't have. */
export function specimenText(hand) {
  const gaps = (text) => [...text].filter((c) => hand.missing.includes(c)).length;
  return SPECIMENS.reduce((best, text) => (gaps(text) < gaps(best) ? text : best));
}

/** Learned ink as an image. `size` is a class that sets the height in CSS. */
export function specimen(hand, { text = specimenText(hand), size = "row", alt } = {}) {
  const height = { row: 56, picker: 40, title: 96 }[size] * (devicePixelRatio > 2 ? 3 : 2);
  return h("img", {
    class: `ink specimen ${size}`, src: urls.specimen(hand, text, height), decoding: "async",
    alt: alt ?? `\u201c${text}\u201d in ${hand.name}`,
    onerror: (e) => { e.target.hidden = true; },
  });
}

export function inkImage(handId, word, props = {}) {
  return h("img", {
    class: "ink", src: urls.ink(handId, word.id), alt: word.text, width: word.w, height: word.h,
    loading: "lazy", decoding: "async", ...props,
  });
}

/** A word's ink at a common size, `unit` pixels to the x-height, sitting on its baseline like type. */
export function inkInLine(handId, word, unit, props) {
  const scale = unit / word.x_height;
  return setStyle(inkImage(handId, word, props), {
    height: `${word.h * scale}px`, width: "auto", "margin-bottom": `${(word.baseline - word.h) * scale}px`,
  });
}

const STYLE = { print: "Print", cursive: "Cursive", mixed: "Print and cursive" };
export const count = (n, one, many = `${one}s`) => `${n.toLocaleString()} ${n === 1 ? one : many}`;

/** "Cursive, right hand. 51 of 62 letters, 3 words to check." */
export function facts(hand) {
  const how = [STYLE[hand.style], hand.side && `${hand.side} hand`].filter(Boolean).join(", ");
  const lead = how && `${how[0].toUpperCase()}${how.slice(1)}. `;
  if (!hand.words && !hand.needs_review) return `${lead}No writing yet.`;
  const learned = `${hand.letters_learned} of ${hand.letters_total} letters`;
  return `${lead}${learned}${hand.needs_review ? `, ${count(hand.needs_review, "word")} to check` : ""}.`;
}

/** "Joins 86% of its letters and leans 12 degrees to the right." */
export function traitsLine(traits) {
  const joined = Math.round(traits.joined * 100);
  const lean = Math.round(Math.abs(traits.slant_deg));
  const joins = joined < 5 ? "Letters are written separately" : `Joins ${joined}% of its letters`;
  const leans = lean < 2
    ? "stands upright" : `leans ${lean} degrees to the ${traits.slant_deg > 0 ? "right" : "left"}`;
  return joined < 5 ? `${joins}. The writing ${leans}.` : `${joins} and ${leans}.`;
}

export function suggestName({ writer, side, style }, taken = []) {
  const what = { print: "print", cursive: "cursive" }[style] || "handwriting";
  const base = `${writer ? `${writer}'s` : "My"} ${side === "left" ? "left-hand " : ""}${what}`;
  let name = base;
  for (let n = 2; taken.includes(name); n += 1) name = `${base} ${n}`;
  return name;
}

/** Missing characters in the order people think of them. */
export function missingGroups(hand) {
  const gaps = [...hand.missing];
  const pick = (set) => gaps.filter((c) => set.includes(c));
  return [
    ["Lowercase", pick(LOWER)], ["Capitals", pick(UPPER)], ["Numbers", pick(DIGITS)],
    ["Punctuation", gaps.filter((c) => !(LOWER + UPPER + DIGITS).includes(c))],
  ].filter(([, letters]) => letters.length);
}

/** Characters in `text` that this handwriting has no example of, letters before punctuation. */
export function notLearned(hand, text) {
  const out = new Set();
  for (const raw of text) {
    if (/\s/.test(raw)) continue;
    const c = SAME_BY_HAND[raw] || raw;
    if (hand.missing.includes(c) || !CHARSET.has(c)) out.add(raw);
  }
  const isLetter = (c) => /[\p{L}\p{N}]/u.test(c);
  return [...out].sort((a, b) => isLetter(b) - isLetter(a));
}
