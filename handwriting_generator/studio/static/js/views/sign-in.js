// Getting in: sign in, join with an invite, choose a new password.

import { api } from "../api.js";
import { h, replace } from "../dom.js";
import { go, link } from "../router.js";
import { session } from "../session.js";
import { forgetQueues } from "../stroke-queue.js";
import { keptDetails } from "../kept.js";
import { button, field, linkButton, whileBusy } from "../ui.js";

const MIN_PASSWORD = 10;

const email = (value = "") => field("Email", h("input", {
  type: "email", autocomplete: "username", inputmode: "email", autocapitalize: "off", spellcheck: "false", value,
}));

function newPassword(label = "Password") {
  return field(label, h("input", { type: "password", autocomplete: "new-password" }), {
    hint: `At least ${MIN_PASSWORD} characters.`,
  });
}

/** A form whose failure message sits under the field it is about, or at the end. */
function entryForm({ title, lead, fields, label, busy, check, submit, footer }) {
  const failure = h("p", { class: "field-error", role: "alert" });
  const go1 = button(label, { kind: "primary", type: "submit" });
  return h("div", { class: "page narrow entry" },
    h("h1", { tabindex: "-1" }, title),
    lead && h("p", { class: "lead" }, lead),
    h("form", {
      class: "form", novalidate: true,
      onsubmit: (e) => {
        e.preventDefault();
        failure.textContent = "";
        fields.forEach((f) => f.showError(""));
        const [wrong, message] = check() || [];
        if (wrong) return wrong.showError(message);
        return whileBusy(go1, busy, async () => {
          try {
            await submit();
          } catch (error) {
            failure.textContent = error.message;
          }
        });
      },
    }, fields, failure, h("div", { class: "actions" }, go1)),
    footer);
}

/** Shown over whatever was open, so it is still there afterwards. */
export function signInForm({ again, onDone }) {
  if (session.me?.mode === "local") {
    return h("div", { class: "page narrow entry" },
      h("h1", { tabindex: "-1" }, "This device isn\u2019t connected"),
      h("p", { class: "lead" }, "On the computer running the studio, open Add writing and choose \u201cUse a phone or iPad instead\u201d. Then scan the new code with this device."),
      h("div", { class: "actions" }, button("Check again", { kind: "primary", onclick: () => location.reload() })));
  }
  const who = email(session.me?.account?.email || "");
  const password = field("Password", h("input", { type: "password", autocomplete: "current-password" }));
  const signup = session.me?.signup;
  return entryForm({
    title: "Sign in",
    lead: again && "You were signed out. Sign in to carry on where you were.",
    fields: [who, password],
    label: "Sign in",
    busy: "Signing in",
    check: () => (!who.input.value.trim() && [who, "Enter your email."])
      || (!password.input.value && [password, "Enter your password."]),
    submit: async () => onDone(await api.signIn(who.input.value.trim(), password.input.value)),
    footer: h("div", { class: "aside-action muted" },
      signup === "open" && h("p", {}, "New here? ", h("a", { href: link("join") }, "Create an account")),
      signup === "invite" && h("p", {}, "To create an account, open the invite link you were sent."),
      h("p", {}, "Forgot your password? Ask whoever runs this site for a reset link.")),
  });
}

/** An invite makes a new, empty account, which looks like lost work to someone who already has one. */
function alreadyIn(account) {
  return {
    title: "You already have an account",
    el: h("div", { class: "page narrow entry" },
      h("h1", { tabindex: "-1" }, "You already have an account"),
      h("p", { class: "lead" }, `You are signed in as ${account.email}. To create another account, sign out on the Account page first, then open the invite again.`),
      h("div", { class: "actions" }, linkButton("Go to handwritings", link("hands"), { kind: "primary" }), linkButton("Account", link("account")))),
  };
}

export async function joinView({ token = "" }) {
  const me = await api.me(); // this tab may not know yet that it was signed out
  if (me.account) return alreadyIn(me.account);
  forgetQueues(); // words the last person wrote must not go to the new account
  session.me = me;
  const name = field("Your name (optional)", h("input", { type: "text", autocomplete: "name", maxlength: 80 }));
  const who = email();
  const password = newPassword();
  return {
    title: "Create an account",
    el: entryForm({
      title: "Create an account",
      fields: [name, who, password],
      label: "Create account",
      busy: "Creating",
      check: () => (!/^\S+@\S+$/.test(who.input.value.trim()) && [who, "Enter an email address."])
        || (password.input.value.length < MIN_PASSWORD && [password, `Use at least ${MIN_PASSWORD} characters.`]),
      submit: async () => {
        session.me = await api.createAccount({
          name: name.input.value.trim(), email: who.input.value.trim(), password: password.input.value, invite: token,
        });
        go("#/", { replace: true });
      },
      footer: [keptDetails(), h("p", { class: "aside-action muted" }, "Already have an account? ", h("a", { href: "#/" }, "Sign in"))],
    }),
  };
}

export async function resetView({ token }) {
  const password = newPassword("New password");
  const el = h("div", {});
  replace(el, entryForm({
    title: "Choose a new password",
    fields: [password],
    label: "Save password",
    busy: "Saving",
    check: () => password.input.value.length < MIN_PASSWORD && [password, `Use at least ${MIN_PASSWORD} characters.`],
    submit: async () => {
      await api.resetPassword(token, password.input.value);
      replace(el, h("div", { class: "page narrow entry" },
        h("h1", { tabindex: "-1" }, "Password changed"),
        h("div", { class: "actions" }, h("a", { class: "btn primary", href: "#/" }, "Sign in"))));
      el.querySelector("h1").focus();
    },
  }));
  return { title: "Choose a new password", el };
}
