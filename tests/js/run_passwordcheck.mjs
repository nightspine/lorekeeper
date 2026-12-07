// node tests/js/run_passwordcheck.mjs: the change-password form's per-field checks (static/js/passwordcheck.js).
import assert from "node:assert/strict";
import { passwordProblems, fieldFor, MIN, MAX } from "../../src/lorekeeper/web/static/js/passwordcheck.js";

const good = "a sentence I remember";
let n = 0;
const t = (name, fn) => { fn(); n++; console.log(`ok   ${name}`); };

t("all good: no problems", () => assert.deepEqual(passwordProblems({ current: "old one here!", next: good, confirm: good }), {}));
t("every failing field is reported at once", () => {
  const p = passwordProblems({ current: "", next: "short", confirm: "" });
  assert.equal(p.current, "Enter your current password.");
  assert.equal(p.next, `Use at least ${MIN} characters.`);
  assert.equal(p.confirm, "Type the new password again.");
});
t("too long", () => assert.equal(passwordProblems({ current: "x", next: "y".repeat(MAX + 1), confirm: "y".repeat(MAX + 1) }).next, `Use at most ${MAX} characters.`));
t("exact limits pass", () => {
  assert.deepEqual(passwordProblems({ current: "x", next: "y".repeat(MIN), confirm: "y".repeat(MIN) }), {});
  assert.deepEqual(passwordProblems({ current: "x", next: "y".repeat(MAX), confirm: "y".repeat(MAX) }), {});
});
t("mismatch is the confirm field's", () => assert.deepEqual(passwordProblems({ current: "x", next: good, confirm: `${good}!` }), { confirm: "The passwords don't match." }));
t("same as current is the new field's", () => assert.deepEqual(passwordProblems({ current: good, next: good, confirm: good }), { next: "Choose a password different from the current one." }));
t("empty new password", () => {
  const p = passwordProblems({ current: "x" });
  assert.equal(p.next, "Enter a new password.");
  assert.equal(p.confirm, undefined);
});
t("no current field when not required", () => assert.deepEqual(passwordProblems({ next: good, confirm: good, requireCurrent: false }), {}));
t("server refusals go to the right field", () => {
  assert.equal(fieldFor("Wrong current password"), "current");
  assert.equal(fieldFor("Use at least 12 characters."), "next");
  assert.equal(fieldFor("Choose a different password."), "next");
  assert.equal(fieldFor(undefined), "next");
});
console.log(`${n} passed`);
