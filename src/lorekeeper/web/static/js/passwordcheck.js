// The change-password form's checks (auth.js): every field is checked at once and each gets its own message, so a
// too-short new password is reported even while Current password is empty. Dependency-free; tested by
// tests/js/run_passwordcheck.mjs. The server (web/auth.py check_password) is the one that counts.

export const MIN = 12;
export const MAX = 128;

/** The message for each field that fails, as {current?, next?, confirm?}; an empty object when all pass. */
export function passwordProblems({ current = "", next = "", confirm = "", requireCurrent = true } = {}) {
  const out = {};
  if (requireCurrent && !current) out.current = "Enter your current password.";
  if (!next) out.next = "Enter a new password.";
  else if (next.length < MIN) out.next = `Use at least ${MIN} characters.`;
  else if (next.length > MAX) out.next = `Use at most ${MAX} characters.`;
  else if (requireCurrent && current && next === current) out.next = "Choose a password different from the current one.";
  if (!confirm) { if (next) out.confirm = "Type the new password again."; }
  else if (confirm !== next) out.confirm = "The passwords don't match.";
  return out;
}

/** Which field a server refusal belongs to: a wrong current password to Current password, anything else to New. */
export const fieldFor = (message) => (/current/i.test(message || "") ? "current" : "next");
