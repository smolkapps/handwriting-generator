// Getting in: sign in, join with an invite, choose a new password.

import { t } from "../i18n.js";
import { api } from "../api.js";
import { h, replace } from "../dom.js";
import { go, link } from "../router.js";
import { session } from "../session.js";
import { forgetQueues } from "../stroke-queue.js";
import { keptDetails } from "../kept.js";
import { button, field, linkButton, whileBusy } from "../ui.js";

const MIN_PASSWORD = 10;

const email = (value = "") => field(t("Email"), h("input", {
  type: "email", autocomplete: "username", inputmode: "email", autocapitalize: "off", spellcheck: "false", value,
}));

function newPassword(label = t("Password")) {
  return field(label, h("input", { type: "password", autocomplete: "new-password" }), {
    hint: t("At least {minimum} characters.", { minimum: MIN_PASSWORD }),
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
      h("h1", { tabindex: "-1" }, t("This device isn\u2019t connected")),
      h("p", { class: "lead" }, t("On the computer running the studio, open Add writing and choose \u201cUse a phone or iPad instead\u201d. Then scan the new code with this device.")),
      h("div", { class: "actions" }, button(t("Check again"), { kind: "primary", onclick: () => location.reload() })));
  }
  const who = email(session.me?.account?.email || "");
  const password = field(t("Password"), h("input", { type: "password", autocomplete: "current-password" }));
  const signup = session.me?.signup;
  return entryForm({
    title: t("Sign in"),
    lead: again && t("You were signed out. Sign in to carry on where you were."),
    fields: [who, password],
    label: t("Sign in"),
    busy: t("Signing in"),
    check: () => (!who.input.value.trim() && [who, t("Enter your email.")])
      || (!password.input.value && [password, t("Enter your password.")]),
    submit: async () => onDone(await api.signIn(who.input.value.trim(), password.input.value)),
    footer: h("div", { class: "aside-action muted" },
      signup === "open" && h("p", {}, t("New here?"), " ", h("a", { href: link("join") }, t("Create an account"))),
      signup === "invite" && h("p", {}, t("To create an account, open the invite link you were sent.")),
      h("p", {}, t("Forgot your password? Ask whoever runs this site for a reset link."))),
  });
}

/** An invite makes a new, empty account, which looks like lost work to someone who already has one. */
function alreadyIn(account) {
  return {
    title: t("You already have an account"),
    el: h("div", { class: "page narrow entry" },
      h("h1", { tabindex: "-1" }, t("You already have an account")),
      h("p", { class: "lead" }, t("You are signed in as {email}. To create another account, sign out on the Account page first, then open the invite again.", { email: account.email })),
      h("div", { class: "actions" }, linkButton(t("Go to handwritings"), link("hands"), { kind: "primary" }), linkButton(t("Account"), link("account")))),
  };
}

export async function joinView({ token = "" }) {
  const me = await api.me(); // this tab may not know yet that it was signed out
  if (me.account) return alreadyIn(me.account);
  forgetQueues(); // words the last person wrote must not go to the new account
  session.me = me;
  const name = field(t("Your name (optional)"), h("input", { type: "text", autocomplete: "name", maxlength: 80 }));
  const who = email();
  const password = newPassword();
  return {
    title: t("Create an account"),
    el: entryForm({
      title: t("Create an account"),
      fields: [name, who, password],
      label: t("Create account"),
      busy: t("Creating"),
      check: () => (!/^\S+@\S+$/.test(who.input.value.trim()) && [who, t("Enter an email address.")])
        || (password.input.value.length < MIN_PASSWORD && [password, t("Use at least {minimum} characters.", { minimum: MIN_PASSWORD })]),
      submit: async () => {
        session.me = await api.createAccount({
          name: name.input.value.trim(), email: who.input.value.trim(), password: password.input.value, invite: token,
        });
        go("#/", { replace: true });
      },
      footer: [keptDetails(), h("p", { class: "aside-action muted" }, t("Already have an account?"), " ", h("a", { href: "#/" }, t("Sign in")))],
    }),
  };
}

export async function resetView({ token }) {
  const password = newPassword(t("New password"));
  const el = h("div", {});
  replace(el, entryForm({
    title: t("Choose a new password"),
    fields: [password],
    label: t("Save password"),
    busy: t("Saving"),
    check: () => password.input.value.length < MIN_PASSWORD && [password, t("Use at least {minimum} characters.", { minimum: MIN_PASSWORD })],
    submit: async () => {
      await api.resetPassword(token, password.input.value);
      replace(el, h("div", { class: "page narrow entry" },
        h("h1", { tabindex: "-1" }, t("Password changed")),
        h("div", { class: "actions" }, h("a", { class: "btn primary", href: "#/" }, t("Sign in")))));
      el.querySelector("h1").focus();
    },
  }));
  return { title: t("Choose a new password"), el };
}
