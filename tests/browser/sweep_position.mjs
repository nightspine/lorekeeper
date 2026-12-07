// The position sweep (SPEC §7.5): the Reader must not ask the server for anything past where it is told the reader is.
//
// Opens the Reader on a series book with the address at 50% and an earlier book unfinished, and a Book Orbit /position stub
// that answers 3% only after the interactions are done (and not before 4 s). Before the answer it dismisses and answers the
// earlier-books question, ticks and unticks Finished, changes the reading order, opens Draw, a style preview and Ask (Index and
// book, Book only), the Read tab, an entry (its mentions) and Runs, recording every request. A second pass turns on Edit, opens an entry
// and "Add a detail" (its reveal line and "Change"), types into the form, lets the answer arrive while the form holds text (the sync
// parks), and confirms "Discard what you wrote?" through a Finished box. The checks go on through the answer. It fails if any request URL or body carries a
// position above 0.03 (a `p`, a `seq` on any route, an anchor id, a chapter more than one past the position), or finished=all for
// the book being read, until the deliberate move it makes last (to 40%, then back to 2%); after each it checks the new position is used.
//
//   node tests/browser/sweep_position.mjs                       # server on :8861, the QA copy of the library
//   LK=http://localhost:8765 KEY=<index key> PW=<dir holding playwright> node tests/browser/sweep_position.mjs
//
// Needs a running server (keys unset, no model calls: the script never presses Draw, Start or Send), a series book with an index,
// its EPUB and an unfinished earlier book, and Playwright (PW, default ~/projects/lorekeeper/.claude/work/qa-review/tools).
// One browser only: it refuses to start while another is running (pgrep -lx), and closes its own in a finally block.
import { createRequire } from "node:module";
import { execFileSync } from "node:child_process";
import { homedir } from "node:os";

const LK = process.env.LK || "http://localhost:8861";
const KEY = process.env.KEY || "generated--empire-of-the-dawn-441b2983d2b1.lore";
const PW = process.env.PW || `${homedir()}/projects/lorekeeper/.claude/work/qa-review/tools/`;
const LIMIT = 0.03, ADDRESS = 500, MOVE_TO = 400;

try {
  const running = execFileSync("pgrep", ["-lx", "chrome-headless-shell|Chromium|Google Chrome for Testing|Playwright"], { encoding: "utf8" }).trim();
  if (running) { console.log(`another browser is running, wait and try again:\n${running}`); process.exit(2); }
} catch { /* pgrep exits 1 when nothing matches */ }

const { chromium } = createRequire(PW)("playwright");
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const short = (u) => u.replace(LK, "").replace(/[0-9a-f]{64}/g, "H").slice(0, 130);

// Anchor ids in a body (the picture sheet and previews send the frontier anchor) are compared by where they sit in the book.
const doc = await (await fetch(`${LK}/api/library/${encodeURIComponent(KEY)}`)).json();
const hash = (doc.editions || []).find((e) => e.builtFrom)?.textHash;
const ed = hash ? await (await fetch(`${LK}/api/editions/${hash}?build=1`)).json() : null;
const cum = []; let tot = 0;
for (const w of ed?.blockWords || []) { tot += w; cum.push(tot); }
const anchorFrac = new Map((doc.anchors || []).filter((a) => Number.isInteger(a.seq) && cum[a.seq] != null).map((a) => [a.id, cum[a.seq] / tot]));

const toc = await (await fetch(`${LK}/api/library/${encodeURIComponent(KEY)}/read/toc?finished=all`)).json();
const rows = (toc.chapters || toc || []).map((c) => ({ n: c.n, from: (cum[Math.max(0, c.firstSeq - 1)] ?? 0) / (tot || 1) }));
const here = rows.filter((c) => c.from <= LIMIT + 1e-9).at(-1)?.n ?? 1;   // the chapter the position is in; the next one may be read ahead
const requests = [];       // { t, phase, method, url, body }
let phase = "before";
const WATCHED = new Set(["before", "after-wait", "form"]);   // every phase up to the deliberate move
const violations = [];
function check(r) {
  const bad = [];
  const u = new URL(r.url);
  const seq = u.searchParams.get("seq");
  if (seq != null && Number.isFinite(+seq) && cum.length && (cum[Math.max(0, +seq - 1)] ?? 0) / tot > LIMIT + 1e-9) bad.push(`seq=${seq} (a block past ${LIMIT})`);
  const ch = u.searchParams.get("chapter");
  if (ch != null && /\/read$/.test(u.pathname) && +ch > here + 1) bad.push(`chapter=${ch} (more than one past chapter ${here})`);
  const p = u.searchParams.get("p");
  if (p != null && p !== "" && Number.isFinite(+p) && +p > LIMIT + 1e-9) bad.push(`p=${p}`);
  if (p != null && anchorFrac.has(p) && anchorFrac.get(p) > LIMIT + 1e-9) bad.push(`anchor ${p}`);
  const fin = (u.searchParams.get("finished") || "").split(",");
  const i = u.searchParams.get("i");
  const own = i === KEY || u.pathname.includes(`/library/${encodeURIComponent(KEY)}`) || u.pathname.includes(`/library/${KEY}`);
  if (fin.includes("all") && (i == null || i === KEY) && (i === KEY || own)) bad.push("finished=all for the book being read");
  let body = null;
  try { body = r.body ? JSON.parse(r.body) : null; } catch { /* not JSON */ }
  if (body && typeof body === "object") {
    for (const k of ["p", "position"]) {
      const v = body[k];
      if (typeof v === "number" && v > LIMIT + 1e-9) bad.push(`body ${k}=${v}`);
      if (typeof v === "string" && anchorFrac.has(v) && anchorFrac.get(v) > LIMIT + 1e-9) bad.push(`body ${k} anchor ${v}`);
    }
    for (const k of ["anchor", "until"]) {
      const v = body[k]?.p ?? body[k];
      if (typeof v === "string" && anchorFrac.has(v) && anchorFrac.get(v) > LIMIT + 1e-9) bad.push(`body ${k} anchor ${v}`);
    }
    if (Array.isArray(body.finished) && body.finished.includes("all")) bad.push("body finished=all");
  }
  return bad;
}

const browser = await chromium.launch();
let exit = 0;
const did = [], skipped = [], marks = [];
try {
  const page = await browser.newPage({ viewport: { width: 1280, height: 900 } });
  const t0 = Date.now();
  page.on("request", (rq) => {
    if (!/\/api\//.test(rq.url())) return;
    const r = { t: Date.now() - t0, phase, method: rq.method(), url: rq.url(), body: rq.postData() };
    requests.push(r);
    if (WATCHED.has(phase)) { const bad = check(r); if (bad.length) violations.push({ ...r, bad }); }
  });
  let gate = null;
  const newGate = () => { let release; const promise = new Promise((res) => { release = res; }); gate = { promise, release }; };
  newGate();
  const release = () => gate.release();
  let answerAt = 0;
  await page.route(`**/api/library/${KEY}/position`, async (route) => {
    const asked = Date.now();
    await Promise.all([sleep(4000), gate.promise]);
    answerAt = Date.now();
    await route.fulfill({ json: { synced: true, source: "bookorbit", finished: false, p: LIMIT, percentage: 3, basis: "percentage", updatedAt: "t1", seq: null } });
  });
  const step = async (name, fn) => { try { const r = await fn(); (r === false ? skipped : did).push(name); } catch (e) { skipped.push(`${name} (${String(e.message).split("\n")[0]})`); if (process.env.SHOTS) await page.screenshot({ path: `${process.env.SHOTS}/fail-${skipped.length}.png` }).catch(() => {}); } };
  const click = async (loc, ms = 2500) => { const n = await loc.count(); if (!n) return false; await loc.first().click({ timeout: ms }); await sleep(400); return true; };
  const wait = (ms) => sleep(ms);

  // Ask needs a model: its two routes are answered by the page's own stub, so nothing reaches (or needs) a model.
  await page.route("**/api/ask", (route) => route.fulfill({ json: { available: true, provider: "claude", label: "Claude", model: "stub", modelLabel: "Stub", local: false, reason: null } }));
  await page.route(`**/api/library/${KEY}/ask`, (route) => route.fulfill({ json: { answer: "Stub.", cites: [], notes: [] } }));
  // Draw needs an image provider: the providers answer is the server's own with Gemini marked as working, and the picture
  // routes that would call a model (prompt, soften, draw) are answered by the page, so nothing reaches (or needs) a model.
  await page.route("**/api/providers", async (route) => {
    if (route.request().method() !== "GET") return route.continue();
    const res = await route.fetch(); const j = await res.json();
    for (const p of j.providers || []) if (p.id === "gemini") { p.ok = true; p.configured = true; }
    await route.fulfill({ response: res, json: j });
  });
  await page.route(/\/art\/(prompt|soften|draw)$/, (route) => route.fulfill({ status: 409, json: { detail: "stub", code: "no-image-key" } }));
  const open = async () => { newGate(); await page.goto(`${LK}/#/reader?i=${encodeURIComponent(KEY)}&p=${ADDRESS}`); await page.waitForSelector("#tab-cast", { timeout: 25000 }); await wait(600); };
  await open();
  // The earlier-books question: dismissed with Escape; then asked again (the answer cleared) and answered with a box and Done.
  await step("earlier-books question: dismiss", async () => { if (!(await page.locator(".fin-ask-sheet").count())) return false; await page.keyboard.press("Escape"); await wait(600); });
  await step("earlier-books question: answer", async () => {
    await page.evaluate(() => { for (const k of Object.keys(localStorage)) if (k.startsWith("lk-finished") || k === "lk-reading") localStorage.removeItem(k); });
    await open(); await wait(400);
    if (!(await page.locator(".fin-ask-sheet").count())) return false;
    await page.locator(".fin-ask-sheet input[type=checkbox]").first().check(); await click(page.getByRole("button", { name: "Done" }));
  });
  await step("Finished: tick", async () => click(page.locator("label.chip").last()));
  await step("Finished: untick", async () => click(page.locator("label.chip").last()));
  await step("reading order", async () => {
    const sel = page.locator(".series-bar select, .series-chips select"); if (!(await sel.count())) return false;
    const opts = await sel.first().locator("option").evaluateAll((os) => os.map((o) => o.value));
    if (opts.length < 2) return false;
    await sel.first().selectOption(opts[1]); await wait(500); await sel.first().selectOption(opts[0]); await wait(500);
  });
  await step("Chapters tab", async () => click(page.locator("#tab-chapters")));
  await step("Cast: open an entry, Draw a picture (opens the sheet, does not draw)", async () => {
    await click(page.locator("#tab-cast")); await wait(500);
    if (!(await click(page.locator("#panel-view li").first(), 3000))) return false;
    await wait(1000);
    const draw = page.getByRole("button", { name: /Draw a picture/ });
    if (await draw.count()) { await draw.first().click(); await wait(1500); await page.keyboard.press("Escape"); await wait(500); }
    else skipped.push("Draw a picture: no button (no image provider here)");
  });
  await step("Picture style: style previews", async () => {
    const b = page.getByRole("button", { name: /Picture style/ });
    if (!(await b.count())) return false;
    await b.first().click(); await wait(1500); await page.keyboard.press("Escape"); await wait(400);
  });
  await step("Read tab", async () => { const ok = await click(page.locator("#tab-read")); await wait(1500); return ok; });
  for (const [label, text] of [["Index and book", /Index and book/], ["Book only", /Book only/]]) {
    await step(`Ask (${label})`, async () => {
      if (!(await click(page.locator("#tab-ask")))) return false;
      await click(page.getByRole("button", { name: text }));
      // The question goes to the page's route only (this server has no keys, so no model is called)
      const f = page.locator(".ask-field");
      if (await f.count()) { await f.fill("Who is this?", { timeout: 3000 }); await click(page.locator(".ask-send")); await wait(1200); }
    });
  }
  await step("Runs", async () => { await page.goto(`${LK}/#/studio`); await wait(2500); });
  // Back to the Reader (a fresh load: the stub holds this answer too), then release.
  phase = "before";
  await open();
  phase = "after-wait";
  release();
  await wait(2500);
  // Second pass: a form with typed text when the answer arrives (the sync parks), then a discard through a Finished box.
  phase = "form";
  await open();
  await step("Edit: entry, Add a detail, Change the reveal line, type", async () => {
    await page.waitForFunction(() => { const b = document.querySelector(".edit-toggle"); return b && !b.disabled; }, null, { timeout: 20000 });
    await click(page.locator(".edit-toggle")); await wait(800);
    await click(page.locator("#tab-cast")); await wait(500);
    if (!(await click(page.locator("#panel-view li").first(), 3000))) return false;
    await wait(1000);
    if (!(await click(page.getByRole("button", { name: "Add a detail" })))) return false;
    await wait(1200);                                         // the form's reveal line asks for the paragraph it points at
    await click(page.locator(".reveal-line button.linkish")); await wait(1200);   // "Change" asks for the paragraphs around it
    await click(page.locator("dialog[open] button", { hasText: "Later" })); await wait(800);                   // and "Later" for the next ones
    await click(page.locator("dialog[open] button", { hasText: "Cancel" })); await wait(500);
    await page.locator(".edit-form textarea").first().click({ timeout: 4000 }); await page.keyboard.type("typed before the answer");   // typed, not filled: the form marks itself dirty on key input
    marks.push(`typed at ${Date.now() - t0}`);
    marks.push(`form: ${await page.evaluate(() => [...document.querySelectorAll(".edit-form, .editing-title")].map((f) => `${f.className}:dirty=${f.dataset.dirty || ""}:${[...f.querySelectorAll("textarea")].map((t) => t.value.slice(0, 10)).join("/")}`).join(" | ") || "none")}`);
  });
  marks.push(`release at ${Date.now() - t0}`);
  release();                                                 // the answer arrives with the form holding text: the reply parks
  await wait(2500);
  await step("Finished box with a dirty form: discard", async () => {
    if (!(await click(page.locator("label.chip").last()))) return false;
    if (!(await click(page.getByRole("button", { name: "Discard" })))) return false;
    await wait(2500);
  });
  // The deliberate move (the percent field in the Jump sheet, opened from the ruler's chapter button), then the new
  // position must be used.
  phase = "move";
  const jumpTo = async (v) => {
    if (!(await click(page.locator(".ruler .jump-btn").first()))) return false;
    const field = page.locator("input.jump-pct").first();
    if (!(await field.count())) return false;
    await field.fill(v); await field.press("Enter");
    return true;
  };
  const moved = await jumpTo("40");
  if (moved) {
    await wait(600);
    await click(page.getByRole("button", { name: "Show me anyway" }));   // Book Orbit's line: past it asks first
    await wait(3500);
  }
  else skipped.push("final move: percent field not found");
  // And back: a move to an earlier position is reported and asked again at that position.
  phase = "back";
  if (moved && (await jumpTo("2"))) await wait(3500);
  const backReqs = requests.filter((r) => r.phase === "back");
  const usedBack = backReqs.some((r) => { const p = new URL(r.url).searchParams.get("p"); let b = null; try { b = JSON.parse(r.body || "null"); } catch {} return (p && Math.abs(+p - 0.02) < 0.006) || (b && Math.abs(b.p - 0.02) < 0.006); });
  const after = requests.filter((r) => r.phase === "move" && /\/(art\?|read\/toc|editions\/)/.test(r.url) || (r.phase === "move" && r.method === "PUT" && /reading/.test(r.url)));
  const used = after.some((r) => { const p = new URL(r.url).searchParams.get("p"); let b = null; try { b = JSON.parse(r.body || "null"); } catch {} return (p && Math.abs(+p - MOVE_TO / 1000) < 0.006) || (b && Math.abs(b.p - MOVE_TO / 1000) < 0.006); });

  console.log(`requests recorded: ${requests.length}; the answer came ${answerAt ? ((answerAt - t0) / 1000).toFixed(1) + " s in" : "never"}`);
  console.log(`did: ${did.join("; ")}`);
  console.log(`marks: ${marks.join(", ")}`);
  if (skipped.length) console.log(`skipped: ${skipped.join("; ")}`);
  const withP = requests.filter((r) => WATCHED.has(r.phase) && /[?&]p=|reading|ask|previews|art\/prompt/.test(r.url + (r.body || "")));
  console.log(`requests with a position up to the deliberate move (${withP.length}):`);
  for (const r of withP) console.log(`  ${String(r.t).padStart(6)} ${r.method.padEnd(4)} ${short(r.url)}${r.body ? "  " + r.body.slice(0, 80) : ""}`);
  if (violations.length) {
    exit = 1;
    console.log(`FAIL: ${violations.length} request(s) went past ${LIMIT} before the deliberate move:`);
    for (const v of violations) console.log(`  ${v.method} ${short(v.url)} ${v.body ? v.body.slice(0, 100) : ""}  -> ${v.bad.join(", ")}`);
  }
  if (!usedBack) { exit = 1; console.log("FAIL: after the move back to 2% no request used it"); }
  if (!used) { exit = 1; console.log(`FAIL: after the deliberate move to 40% no request used it`); }
  else console.log(`after the move: ${after.map((r) => short(r.url)).join("\n  ")}`);
  if (!exit) console.log("OK: nothing past 3% was asked before the deliberate move; the move to 40% and back to 2% were used.");
} finally { await browser.close(); }
process.exit(exit);
