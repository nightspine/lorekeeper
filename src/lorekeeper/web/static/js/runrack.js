// What the Runs page's cards and monitor rack say, dependency-free so Node can test it (tests/js/run_runrack.mjs).
//
// A run is a count of parts (or pictures), a clock and a price: numbers about the run, never what the book says. Nothing
// here is given a chapter title, an entry name or a piece of the log; the one line that names the chapter being read is
// built by studio.js from its masked title (chaptershown.js), and the rack only carries it through as text.
// A lamp says how far along something is: "lit" (done), "live" (working now), "unlit" (waiting), "bad" (failed). It never
// rests on colour alone: every tile also says the same in words. Only the stage tile goes "bad"; a failed run's other
// tiles are just no longer working (unlit).

const n = (v) => (typeof v === "number" && isFinite(v) ? v : null);
const pos = (v) => (n(v) != null && v > 0 ? v : 0);

/** How far a run is, 0 to 1, from its job record's `progress` (the same counts studio's partLine words); null when there
 *  is no total to say it against (the server leaves it out while it holds back what lies past the reader's position). */
export function runFraction(job) {
  const pr = job?.progress || {};
  const status = job?.status;
  if (status === "done") return 1;
  const art = Array.isArray(pr.art) ? pr.art : Array.isArray(pr.previews) ? pr.previews : null;
  const chunks = pos(pr.chunks);
  if (art && (pr.last === "art" || pr.phase === "art" || !chunks || Array.isArray(pr.previews))) {
    return pos(art[1]) ? Math.max(0, Math.min(1, pos(art[0]) / art[1])) : null;
  }
  if (!chunks) return null;
  const idx = n(pr.index);
  const over = pr.last === "chunk_done" || ["portraits", "arcs", "art", "previews"].includes(pr.last);
  const finished = idx == null ? pos(pr.done) : over ? idx + 1 : idx;
  return Math.max(0, Math.min(1, finished / chunks));
}

const STATE_OF = { queued: "unlit", running: "live", stopping: "live", done: "lit", failed: "bad", stopped: "unlit", interrupted: "unlit" };
/** The lamp for a run's status. */
export const lampOf = (status) => STATE_OF[status] || "unlit";

const money = (v) => `$${v.toFixed(v < 1 ? 3 : 2)}`;
const dur = (s) => { s = Math.max(0, Math.round(s)); const m = Math.floor(s / 60); return m >= 60 ? `${Math.floor(m / 60)}h ${m % 60}m` : m ? `${m}m ${String(s % 60).padStart(2, "0")}s` : `${s}s`; };

/**
 * The tiles of the monitor rack, left to right: where the run is, how much is read (or drawn), the clock, the price.
 * Each is `{ key, label, value, sub, lamp }`; `sub` is "" when there is nothing more to say.
 *  in: status, side (a run that only draws), chapterMode (a part is a whole chapter), steps { at (0-based, -1 when none),
 *  count, label }, parts [done, total], art [done, total, cost], elapsed (s or null), remaining (s or NaN), rate (words/min),
 *  usage { cost_usd, output_tokens, seconds, refusals } or null, local (no cloud provider), now (a masked sentence naming what
 *  is being read, or "").
 */
export function rackTiles(o) {
  const status = o.status;
  const lamp = lampOf(status);
  const steps = o.steps || { at: -1, count: 0, label: "" };
  // Stage
  let stage, stageSub = "";
  if (status === "done") { stage = "Done"; stageSub = steps.count ? `All ${steps.count} steps` : ""; }
  else if (status === "failed") { stage = "Failed"; stageSub = steps.at >= 0 ? `At ${steps.label.toLowerCase()}` : ""; }
  else if (status === "stopped" || status === "interrupted") { stage = status === "stopped" ? "Stopped" : "Interrupted"; stageSub = "Resume picks up where it left off"; }
  else if (status === "queued") { stage = "Queued"; stageSub = "Waiting for its turn"; }
  else { stage = steps.label || "Running"; stageSub = steps.at >= 0 && steps.count > 1 ? `Step ${steps.at + 1} of ${steps.count}` : ""; }
  if (status === "running" && o.now) stageSub = stageSub ? `${stageSub}. ${o.now}` : o.now;
  const tiles = [{ key: "stage", label: "Stage", value: stage, sub: stageSub, lamp }];

  // What is read, or drawn
  if (o.side) {
    const a = o.art || [0, 0, 0];
    tiles.push({ key: "pictures", label: "Pictures", value: pos(a[1]) ? `${pos(a[0])} of ${a[1]}` : String(pos(a[0])),
      sub: pos(a[2]) ? `${money(a[2])} on pictures` : "", lamp: pos(a[1]) && pos(a[0]) >= a[1] ? "lit" : pos(a[0]) || status === "running" ? "live" : "unlit" });
  } else {
    const [d, t] = o.parts || [0, 0];
    const label = o.chapterMode ? "Chapters" : "Parts";
    const total = pos(t);
    const value = total ? `${Math.min(pos(d), total)} of ${total}` : String(pos(d));
    const full = total > 0 && pos(d) >= total;
    tiles.push({ key: "parts", label, value, sub: total ? `${Math.round((Math.min(pos(d), total) / total) * 100)}% done` : "",
      lamp: full || status === "done" ? "lit" : status === "running" || status === "stopping" ? "live" : "unlit" });
  }

  // The clock
  const e = n(o.elapsed);
  let timeSub = "";
  if (status === "running" && n(o.remaining) != null && o.remaining > 0) timeSub = `About ${dur(o.remaining)} left`;
  else if (pos(o.rate)) timeSub = `${Math.round(o.rate).toLocaleString("en-US")} words a minute`;
  tiles.push({ key: "time", label: "Time", value: e == null ? "—" : dur(e), sub: timeSub,
    lamp: status === "done" ? "lit" : status === "running" || status === "stopping" ? "live" : "unlit" });

  // The price
  const u = o.usage;
  const cost = u && pos(u.cost_usd) ? u.cost_usd : o.art && pos(o.art[2]) && o.side ? o.art[2] : 0;
  const sub = [u && pos(u.seconds) && pos(u.output_tokens) ? `${(u.output_tokens / u.seconds).toFixed(1)} tokens a second` : "",
    u && pos(u.refusals) ? `${u.refusals} passage${u.refusals === 1 ? "" : "s"} declined` : ""].filter(Boolean).join(". ");
  tiles.push({ key: "cost", label: "Cost", value: cost ? money(cost) : o.local ? "Local" : "—", sub: cost ? sub : o.local ? "Runs on this computer, no charge" : sub,
    lamp: cost || o.local ? (status === "done" ? "lit" : status === "running" ? "live" : "unlit") : "unlit" });
  return tiles;
}

/** One card of the runs list: the lamp, the words and the fraction for its small lit track (null: no track). */
export function runCard(job, { partText = "", stateLabel = "" } = {}) {
  return { lamp: lampOf(job?.status), state: stateLabel, part: partText, fraction: runFraction(job) };
}
