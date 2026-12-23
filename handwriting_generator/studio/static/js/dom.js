// Small helpers for building DOM. Text always goes in as text nodes, never as markup.

const SVG_NS = "http://www.w3.org/2000/svg";
const AS_PROPERTY = new Set(["value", "checked", "disabled", "hidden", "readOnly", "inert"]);

function fill(el, props, children) {
  for (const [key, value] of Object.entries(props || {})) {
    if (value === null || value === undefined || value === false) continue;
    if (key.startsWith("on")) el.addEventListener(key.slice(2), value);
    else if (key === "class") el.setAttribute("class", value);
    else if (AS_PROPERTY.has(key)) el[key] = value;
    else el.setAttribute(key, value === true ? "" : value);
  }
  add(el, children);
  return el;
}

/** Append nested arrays of nodes, strings and numbers, skipping empty values. */
export function add(el, ...children) {
  for (const child of children.flat(Infinity)) {
    if (child === null || child === undefined || child === false) continue;
    el.append(child instanceof Node ? child : String(child));
  }
  return el;
}

export function h(tag, props, ...children) {
  return fill(document.createElement(tag), props, children);
}

export function svg(tag, props, ...children) {
  return fill(document.createElementNS(SVG_NS, tag), props, children);
}

export function replace(el, ...children) {
  el.replaceChildren();
  return add(el, ...children);
}

/** Set CSS custom properties or styles through the CSSOM, which the CSP allows. */
export function setStyle(el, styles) {
  for (const [name, value] of Object.entries(styles)) el.style.setProperty(name, value);
  return el;
}

export function debounce(fn, ms) {
  let timer;
  const run = (...args) => {
    clearTimeout(timer);
    timer = setTimeout(fn, ms, ...args);
  };
  run.cancel = () => clearTimeout(timer);
  return run;
}

export const clamp = (value, low, high) => Math.min(high, Math.max(low, value));

let ids = 0;
export const uid = (prefix) => `${prefix}-${++ids}`;
