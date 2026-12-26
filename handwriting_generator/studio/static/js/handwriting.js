// What the interface knows about a handwriting: its picture, its facts and its gaps.

import { locale, number, t } from "./i18n.js";
import { urls } from "./api.js";
import { h, setStyle } from "./dom.js";

const LOWER = "abcdefghijklmnopqrstuvwxyz";
const UPPER = LOWER.toUpperCase();
const DIGITS = "0123456789";
const COMMON = "aeiourtnshdl";
/** Everything a handwriting can learn. */
const CHARSET = new Set(`${LOWER}${UPPER}${DIGITS}.,!?'"-:;()&@#/$%`);

/** Everyday typing that is written the same way by hand. */
const SAME_BY_HAND = { "\u2018": "'", "\u2019": "'", "\u201c": '"', "\u201d": '"', "\u2013": "-", "\u2014": "-" };

/** What the built-in style can draw. Anything else is left off the page. */
// Coverage of Shadows Into Light, including the engine’s common typing substitutions.
const DRAWABLE = /[\u0020-\u007e\u00a0-\u010e\u0112-\u0122\u0124-\u0129\u012b-\u0131\u0134-\u0137\u0139-\u013d\u013f-\u0149\u014c-\u0164\u0166\u0168-\u017e\u0192\u01fc-\u01ff\u0218-\u0219\u02c6-\u02c7\u02d8-\u02dd\u1e80-\u1e85\u1ef2-\u1ef3\u2013-\u2014\u2018-\u201a\u201c-\u201e\u2020-\u2022\u2026\u2039-\u203a\u2044\u20ac\u2122\u2212\uf6c3\ufb00-\ufb04]/;
export const canBeDrawn = (c) => DRAWABLE.test(c);
export const canBeLearned = (c) => CHARSET.has(SAME_BY_HAND[c] || c);

/** Marks too small to make out on their own, or that screen readers skip. */
const NAMES = {
  ".": t("period"), ",": t("comma"), "'": t("apostrophe"), '"': t("quotation mark"), "-": t("hyphen"), ":": t("colon"), ";": t("semicolon"),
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
    alt: alt ?? t("“{text}” in {name}", { text, name: hand.name }),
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

const STYLE = { print: t("Print"), cursive: t("Cursive"), mixed: t("Print and cursive") };
const counts = {
  word: ["{count} word", "{count} words"],
  sample: ["{count} sample", "{count} samples"],
  handwriting: ["{count} handwriting", "{count} handwritings"],
};
const forms = {
  ar: {
    two: { word: "كلمتان", sample: "عيّنتان", handwriting: "خطّان" },
    few: { word: "كلمات", sample: "عيّنات", handwriting: "خطوط" },
  },
  pl: {
    few: { word: "słowa", sample: "próbki", handwriting: "charaktery pisma" },
    many: { word: "słów", sample: "próbek", handwriting: "charakterów pisma" },
  },
  ru: {
    few: { word: "слова", sample: "образца", handwriting: "почерка" },
    many: { word: "слов", sample: "образцов", handwriting: "почерков" },
  },
};
const plural = new Intl.PluralRules(locale);
export function count(n, kind) {
  const category = plural.select(n);
  const noun = forms[locale]?.[category]?.[kind];
  if (noun) return locale === "ar" && category === "two" ? noun : `${number(n)} ${noun}`;
  return t(counts[kind][category === "one" ? 0 : 1], { count: n });
}

/** "Cursive, right hand. 51 of 62 letters and numbers, 3 words to check." */
export function facts(hand) {
  const sideLabel = { right: t("Right hand"), left: t("Left hand") }[hand.side];
  const side = sideLabel && `${sideLabel[0].toLocaleLowerCase(locale)}${sideLabel.slice(1)}`;
  const how = [STYLE[hand.style], side].filter(Boolean).join(", ");
  const lead = how && `${how[0].toLocaleUpperCase(locale)}${how.slice(1)}. `;
  if (!hand.words && !hand.needs_review) return lead + t("No writing yet.");
  const learned = t("{count} of {total} letters and numbers", { count: hand.letters_learned, total: hand.letters_total });
  return lead + (hand.needs_review
    ? t("{learned}, {words} to check.", { learned, words: count(hand.needs_review, "word") })
    : `${learned}.`);
}

/** "The letters are 86% joined. The writing leans 12 degrees to the right." */
export function traitsLine(traits) {
  const joined = Math.round(traits.joined * 100);
  const lean = Math.round(Math.abs(traits.slant_deg));
  const joins = joined < 5 ? t("The letters are not joined.") : t("The letters are {percent} joined.", {
    percent: number(joined / 100, { style: "percent" }),
  });
  const leans = lean < 2 ? t("The writing stands upright.") : traits.slant_deg > 0
    ? t("The writing leans {degrees} degrees to the right.", { degrees: lean })
    : t("The writing leans {degrees} degrees to the left.", { degrees: lean });
  return `${joins} ${leans}`;
}

export function suggestName({ writer, side, style }, taken = []) {
  const what = side === "left" ? {
    print: t("left-hand print"), cursive: t("left-hand cursive"),
  }[style] || t("left-hand handwriting") : {
    print: t("print"), cursive: t("cursive"),
  }[style] || t("handwriting");
  const base = (writer ? t("{writer}'s {style}", { writer, style: what }) : t("My {style}", { style: what }))
    .replace(/[\u2068\u2069]/g, "");
  return freeName(base, taken);
}

/** `base`, or `base 2`, `base 3` and so on when that is taken. */
export function freeName(base, taken) {
  let name = base;
  for (let n = 2; taken.includes(name); n += 1) name = `${base.slice(0, 76)} ${n}`;
  return name;
}

/** Missing characters in the order people think of them. */
export function missingGroups(hand) {
  const gaps = [...hand.missing];
  const pick = (set) => gaps.filter((c) => set.includes(c));
  return [
    [t("Lowercase"), pick(LOWER)], [t("Capitals"), pick(UPPER)], [t("Numbers"), pick(DIGITS)],
    [t("Punctuation"), gaps.filter((c) => !(LOWER + UPPER + DIGITS).includes(c))],
  ].filter(([, letters]) => letters.length);
}

/** The shortest words of `text` that between them have every character the handwriting still lacks. */
export function wordsToWrite(hand, text, most = 30) {
  const plain = [...text].map((c) => SAME_BY_HAND[c] || c).join("");
  const words = [...new Set(plain.split(/\s+/))]
    .filter((word) => word && [...word].every((c) => CHARSET.has(c)))
    .sort((a, b) => a.length - b.length);
  const gaps = new Set(hand.missing);
  return words.filter((word) => {
    const useful = [...word].some((c) => gaps.has(c));
    [...word].forEach((c) => gaps.delete(c));
    return useful;
  }).slice(0, most);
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
