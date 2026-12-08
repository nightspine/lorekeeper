// Sign-in and password pages. Everything is built with h() and textContent; server text never reaches innerHTML.
import { api, safeNext } from "./api.js";
import { parseHash, refreshSession, signOut, state } from "./app.js";
import { h, icon, toast } from "./dom.js";
import { MAX, MIN, fieldFor, passwordProblems } from "./passwordcheck.js";

/** A password input with the same eye toggle as the key fields in Settings, its hint and its own error line. */
function passwordField({ id, label, autocomplete, hint, name = "password" }) {
  let showing = false;
  const word = (hide) => `${hide ? "Hide" : "Show"} ${name}`;
  const input = h("input.input", { id, type: "password", autocomplete, spellcheck: "false", autocapitalize: "off", required: true });
  const reveal = h("button.icon-btn", { type: "button", "aria-label": word(false), title: word(false), "aria-pressed": "false", "aria-controls": id,
    on: { click: () => {
      showing = !showing;
      input.type = showing ? "text" : "password";
      reveal.setAttribute("aria-pressed", String(showing));
      reveal.setAttribute("aria-label", word(showing));
      reveal.title = word(showing);
    } } }, icon("eye"));
  const hintEl = hint ? h("p.hint", { id: `${id}-hint` }, hint) : null;
  const error = h("p.hint.field-error", { id: `${id}-error`, hidden: true });
  const describe = () => {
    const ids = [hintEl?.id, error.hidden ? null : error.id].filter(Boolean).join(" ");
    if (ids) input.setAttribute("aria-describedby", ids); else input.removeAttribute("aria-describedby");
  };
  /** Show a message under this field and mark it invalid, or clear both with an empty one. */
  const setError = (message) => {
    error.textContent = message || "";
    error.hidden = !message;
    if (message) input.setAttribute("aria-invalid", "true"); else input.removeAttribute("aria-invalid");
    describe();
  };
  describe();
  const field = h("div.field", h("label", { for: id }, label), h("div.key-row", input, reveal), hintEl, error);
  return { input, field, setError };
}

/** Disable a submit button while a request runs; returns a function that restores it. */
function busy(button, text) {
  const idle = button.textContent;
  button.disabled = true;
  button.setAttribute("aria-busy", "true");
  button.textContent = text;
  return () => { button.disabled = false; button.removeAttribute("aria-busy"); button.textContent = idle; };
}

/**
 * Change-password form, shared by the forced page and Settings.
 * onSaved runs after the server accepted the new password. requireCurrent=false hides the current-password field.
 */
export const PASSWORD_RULE = `${MIN} to ${MAX} characters, with no other rules`;
/** The one-line rule shown under New password on both forms. */
export const PASSWORD_HINT = `${MIN} to ${MAX} characters.`;

export function passwordForm({ onSaved, requireCurrent = true, currentHint = null, username = state.session.user?.name || "admin" } = {}) {
  const current = passwordField({ id: "pw-current", label: "Current password", autocomplete: "current-password", hint: currentHint, name: "current password" });
  const next = passwordField({ id: "pw-new", label: "New password", autocomplete: "new-password", hint: PASSWORD_HINT, name: "new password" });
  const confirm = passwordField({ id: "pw-confirm", label: "Confirm new password", autocomplete: "new-password", name: "confirm new password" });
  // One live line for screen readers: how many fields need attention; each field says what is wrong itself.
  const status = h("p.sr-only", { role: "alert", id: "pw-status" });
  const save = h("button.btn.primary", { type: "submit" }, "Save password");
  // Password managers file a new password under the account name; the field is there for them, not for people.
  const who = h("input.auth-username", { type: "text", name: "username", autocomplete: "username", value: username, readonly: true, tabindex: "-1", "aria-hidden": "true" });
  const fields = { current, next, confirm };
  /** Mark every field by `problems` ({field: message}), focus the first one that failed, and say how many did. */
  const show = (problems) => {
    for (const [k, f] of Object.entries(fields)) f.setError(problems[k] || "");
    const bad = Object.keys(fields).filter((k) => problems[k]);
    status.textContent = bad.length === 1 ? problems[bad[0]] : bad.length ? `${bad.length} fields need attention.` : "";
    if (bad.length) fields[bad[0]].input.focus();
    return bad.length > 0;
  };
  // Typing in a field clears its own message; the others keep theirs until the next try.
  for (const f of Object.values(fields)) f.input.addEventListener("input", () => { if (f.input.hasAttribute("aria-invalid")) f.setError(""); });

  const form = h("form.stack-12.auth-form", { novalidate: true, on: { submit: async (e) => {
    e.preventDefault();
    if (show(passwordProblems({ current: current.input.value, next: next.input.value, confirm: confirm.input.value, requireCurrent }))) return;
    const restore = busy(save, "Saving…");
    try {
      await api.changePassword(requireCurrent ? current.input.value : "", next.input.value);
    } catch (ex) {
      restore();
      return show({ [requireCurrent ? fieldFor(ex.message) : "next"]: ex.message });
    }
    restore();
    for (const f of Object.values(fields)) f.input.value = "";
    toast("Password saved");
    await onSaved?.();
  } } },
    who, requireCurrent ? current.field : null, next.field, confirm.field, status, h("div.toolbar", save));
  return form;
}

/** The app mark, the same file the rail shows. */
const mark = () => h("img.brand-mark", { src: "/static/icons/mark-small.svg", alt: "", width: "22", height: "22" });

/** Signed out there is no rail, so the brand row at the head of the card carries the theme switch. */
function brand() {
  const dark = (document.documentElement.dataset.theme || "dark") === "dark";
  const label = dark ? "Switch to light theme" : "Switch to dark theme";
  return h("div.auth-brand", mark(), h("span.brand-name", "Lorekeeper"),
    h("button.icon-btn", { type: "button", "data-theme-toggle": "", "aria-label": label, title: label }, icon(dark ? "sun" : "moon")));
}

export function mountLogin(root) {
  const next = safeNext(parseHash().params.get("next") || "");
  const user = h("input.input", { id: "login-user", name: "username", autocomplete: "username", autocapitalize: "off", spellcheck: "false", required: true, value: "admin" });
  const pass = passwordField({ id: "login-pass", label: "Password", autocomplete: "current-password" });
  const err = h("p.hint.field-error", { role: "alert", id: "login-error" });
  const go = h("button.btn.primary.block", { type: "submit" }, "Sign in");
  for (const i of [user, pass.input]) i.addEventListener("input", () => { err.textContent = ""; pass.input.removeAttribute("aria-invalid"); });

  const form = h("form.stack-12.auth-form", { novalidate: true, on: { submit: async (e) => {
    e.preventDefault();
    err.textContent = "";
    if (!user.value.trim()) { err.textContent = "Enter your username."; user.focus(); return; }
    if (!pass.input.value) { err.textContent = "Enter your password."; pass.input.focus(); return; }
    const restore = busy(go, "Signing in…");
    try {
      await api.login(user.value.trim(), pass.input.value);
    } catch (ex) {
      restore();
      err.textContent = ex.message;
      pass.input.setAttribute("aria-invalid", "true");
      pass.input.setAttribute("aria-describedby", err.id);
      pass.input.focus();
      pass.input.select();
      return;
    }
    pass.input.value = "";
    await refreshSession(next);
  } } },
    h("div.field", h("label", { for: "login-user" }, "Username"), user),
    pass.field, go, err);

  const setup = state.session.setup;
  root.append(h("div.auth-page",
    h("div.auth-col",
      h("section.card.raised.auth-card", { "aria-labelledby": "login-title" },
        brand(),
        h("div.stack-12",
          h("div", h("h1#login-title", "Sign in"),
            h("p.muted", "Your library, runs and keys are behind this sign-in.")),
          setup ? h("div.notice.info", h("div", "First time here? Sign in with the password the server printed when it started (",
            h("span.mono", "docker compose logs lorekeeper"), "), then choose your own.")) : null,
          form)),
      h("p.hint.auth-foot", "Forgot the password? Run ", h("span.mono", "lorekeeper reset-password"), " on the server. ",
        h("a", { href: "docs/self-hosting.html#sign-in" }, "How sign-in works")))));
  (user.value ? pass.input : user).focus();
}

export function mountPassword(root) {
  const next = safeNext(parseHash().params.get("next") || "");
  // The change route checks the current password itself (web/app.py auth_password), so the field stays, even right
  // after signing in with the printed one; the lede says why, and the rule is said once, under New password.
  const form = passwordForm({ onSaved: () => refreshSession(next), currentHint: "The one you just signed in with." });
  root.append(h("div.auth-page",
    h("div.auth-col",
      h("section.card.raised.auth-card", { "aria-labelledby": "pw-title" },
        brand(),
        h("div.stack-12",
          h("div", h("h1#pw-title", "Choose a new password"),
            h("p.muted", "Before it changes anything, the server asks once more for the password you signed in with. Then choose your own: a sentence you will remember beats a short scramble.")),
          form,
          h("div.toolbar", h("button.btn", { type: "button", on: { click: () => signOut() } }, "Sign out")))),
      h("p.hint.auth-foot", "Forgot the password? Run ", h("span.mono", "lorekeeper reset-password"), " on the server."))));
  form.querySelector("#pw-current")?.focus();
}
