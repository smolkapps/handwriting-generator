// Account details, password, signed-in devices and storage. Not used in local mode.

import { api } from "../api.js";
import { h, replace } from "../dom.js";
import { count } from "../handwriting.js";
import { whatIsKept } from "../kept.js";
import { go, link } from "../router.js";
import { device, loadSession, session, tellOtherTabsDeleted } from "../session.js";
import { forgetQueues } from "../stroke-queue.js";
import {
  button, field, loading, openDialog, pageHead, problem, toast, toastError, whileBusy,
} from "../ui.js";

const megabytes = (bytes) => `${(bytes / 1048576).toLocaleString(undefined, { maximumFractionDigits: bytes < 10485760 ? 1 : 0 })} MB`;

const passwordField = (label, autocomplete = "current-password") => field(
  label, h("input", { type: "password", autocomplete }),
);

/** One small form that saves by itself. */
function section(title, fields, label, save) {
  const failure = h("p", { class: "field-error", role: "alert" });
  const submit = button(label, { type: "submit" });
  return h("section", {}, title && h("h2", {}, title), h("form", {
    class: "form", novalidate: true,
    onsubmit: (e) => {
      e.preventDefault();
      failure.textContent = "";
      whileBusy(submit, "Saving", async () => {
        try {
          toast(await save());
        } catch (error) {
          failure.textContent = error.message;
        }
      });
    },
  }, fields, failure, h("div", { class: "actions" }, submit)));
}

export async function accountView() {
  await loadSession();
  const { account, limits } = session.me;
  const name = field("Name", h("input", { type: "text", autocomplete: "name", maxlength: 80, value: account.name || "" }));
  const email = field("Address", h("input", { type: "email", autocomplete: "email", value: account.email }));
  const emailPassword = passwordField("Current password");
  const oldPassword = passwordField("Current password");
  const newPassword = passwordField("New password", "new-password");
  const devices = h("div", {});

  const signOut = button("Sign out", {
    onclick: () => whileBusy(signOut, "Signing out", async () => {
      try {
        await api.signOut();
        signedOut();
      } catch (error) {
        toastError(error);
      }
    }),
  });

  const loadDevices = async () => {
    replace(devices, loading());
    try {
      const { devices: found } = await api.devices();
      replace(devices, h("ul", { class: "rows" }, found.map((one) => deviceRow(one, loadDevices))));
    } catch (error) {
      replace(devices, problem(error, loadDevices));
    }
  };
  loadDevices();

  return {
    title: "Account",
    el: h("div", { class: "page narrow account" },
      pageHead("Account", { actions: signOut }),
      section(null, [name], "Save name", async () => {
        session.me = await api.updateAccount({ name: name.input.value.trim() });
        return "Name saved.";
      }),
      section("Email", [email, emailPassword], "Change email", async () => {
        session.me = await api.updateAccount({ email: email.input.value.trim(), password: emailPassword.input.value });
        emailPassword.input.value = "";
        return "Email changed.";
      }),
      section("Password", [oldPassword, newPassword], "Change password", async () => {
        session.me = await api.updateAccount({ new_password: newPassword.input.value, password: oldPassword.input.value });
        oldPassword.input.value = "";
        newPassword.input.value = "";
        return "Password changed.";
      }),
      h("section", {}, h("h2", {}, "Signed-in devices"), devices),
      h("section", {}, h("h2", {}, "Storage"),
        h("p", {}, `Handwritings use ${megabytes(limits.storage_used)} of ${megabytes(limits.storage_bytes)}.`)),
      h("section", {}, h("h2", {}, "What is kept, and who can see it"), whatIsKept()),
      h("section", {}, h("h2", {}, "Delete account"),
        h("p", {}, "This deletes your handwritings, any photos still here, your name and your email address. What you typed is removed from this browser."),
        h("div", { class: "actions" }, button("Delete account", { onclick: deleteAccount })))),
  };
}

function deviceRow(one, reload) {
  const seen = new Date(one.last_seen);
  const remove = button("Sign out", {
    "aria-label": `Sign out ${one.label}`,
    onclick: () => whileBusy(remove, "Signing out", async () => {
      try {
        await api.removeDevice(one.id);
        await reload();
      } catch (error) {
        toastError(error);
      }
    }),
  });
  return h("li", {}, h("span", {}, one.label, h("span", { class: "muted" },
    one.current ? ", this device" : `, last used ${seen.toLocaleDateString(undefined, { day: "numeric", month: "long" })}`)),
  !one.current && remove);
}

async function deleteAccount() {
  const hands = await api.hands().catch(() => []);
  const password = passwordField("Your password");
  const confirm = button("Delete my account", { kind: "danger", type: "submit", form: "delete-account" });
  const form = h("form", {
    id: "delete-account", class: "form", novalidate: true,
    onsubmit: (e) => {
      e.preventDefault();
      whileBusy(confirm, "Deleting", async () => {
        try {
          await api.deleteAccount(password.input.value);
          tellOtherTabsDeleted(session.me.account.id);
          device.clear();
          dialog.close();
          signedOut();
          toast("Your account was deleted.");
        } catch (error) {
          password.showError(error.message);
        }
      });
    },
  },
  hands.length > 0 && h("p", {}, `${count(hands.length, "handwriting")} will be deleted: ${hands.map((x) => x.name).join(", ")}.`),
  h("p", {}, "Your name, your email address, any photos still here and what you typed in this browser are deleted too. There is no way to get any of it back."),
  password);
  const dialog = openDialog("Delete your account?", form, {
    actions: [confirm, button("Cancel", { onclick: () => dialog.close() }),
      hands.length > 0 && h("a", { class: "btn quiet", href: link("hands"), onclick: () => dialog.close() }, "Export them first")],
  });
}

function signedOut() {
  forgetQueues();
  session.me = { ...session.me, account: null };
  go("#/");
}
