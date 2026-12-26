// Hash routes. A view is an async function that returns { title, el, mounted, leave },
// or { redirect } to go somewhere else instead.

const routes = [];

export function route(pattern, view) {
  const names = [];
  const source = pattern.replace(/:(\w+)/g, (_, name) => {
    names.push(name);
    return "([^/]+)";
  });
  routes.push({ regex: new RegExp(`^${source}$`), names, view });
}

export function currentRoute() {
  const [path, search = ""] = location.hash.replace(/^#\/?/, "").split("?");
  return { path: path.replace(/\/+$/, ""), query: Object.fromEntries(new URLSearchParams(search)) };
}

export function match() {
  const { path, query } = currentRoute();
  for (const { regex, names, view } of routes) {
    const found = regex.exec(path);
    if (!found) continue;
    try {
      const params = Object.fromEntries(names.map((n, i) => [n, decodeURIComponent(found[i + 1])]));
      return { view, params, query };
    } catch {
      return null; // malformed escape in the address
    }
  }
  return null;
}

export const link = (...parts) => `#/${parts.map(encodeURIComponent).join("/")}`;

export function go(hash, { replace = false } = {}) {
  if (hash === location.hash) dispatchEvent(new HashChangeEvent("hashchange"));
  else if (replace) location.replace(hash);
  else location.hash = hash;
}
