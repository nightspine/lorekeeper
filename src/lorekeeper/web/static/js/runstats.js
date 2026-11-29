// The Runs page's numbers, dependency-free so Node can test them (tests/js/run_runstats.mjs).
//
// A run can take several attempts (stopped, then resumed; or cut off by a server restart, then resumed). Each attempt
// starts with a "running" event, and its model counts usage from zero, so a part's `usage` is that attempt's total so
// far. The stats line shows whole-run totals: time summed over the attempts, speed over every part done, tokens and
// cost summed over the attempts. Every number on the line describes the same span: the whole run.

/** An empty tally. Feed it every event of the run in order with `addEvent`, read it with `runTotals`. */
export function newTally() {
  return { closed: 0, open: null, words: 0, seconds: 0, done: [], usage: null, prior: emptyUsage(), lastN: -1 };
}

function emptyUsage() { return { output_tokens: 0, seconds: 0, cost_usd: 0, refusals: 0 }; }

const num = (v) => (typeof v === "number" && isFinite(v) && v > 0 ? v : 0);

function plusUsage(a, u) {
  if (!u) return a;
  return { output_tokens: a.output_tokens + num(u.output_tokens), seconds: a.seconds + num(u.seconds),
    cost_usd: a.cost_usd + num(u.cost_usd), refusals: a.refusals + num(u.refusals) };
}

function close(tally) {
  if (tally.open) tally.closed += Math.max(0, tally.open.last - tally.open.start);
  tally.open = null;
  tally.prior = plusUsage(tally.prior, tally.usage);
  tally.usage = null;
}

/** Fold one event into the tally (mutates and returns it). */
export function addEvent(tally, e) {
  if (!e || typeof e !== "object") return tally;
  // Each event once: a stream that reconnects is sent the whole log again (every event carries its place `n`).
  if (typeof e.n === "number") { if (e.n <= tally.lastN) return tally; tally.lastN = e.n; }
  const t = typeof e.t === "number" && isFinite(e.t) ? e.t : null;
  switch (e.type) {
    case "queued": close(tally); break;   // waiting in the queue is not time spent on the run
    case "running": close(tally); if (t != null) tally.open = { start: t, last: t }; break;
    case "start":
      // A resume starts again from the last checkpoint: parts after it were not kept, so their words and time go.
      if (typeof e.done === "number" && e.done >= 0 && e.done < tally.done.length) {
        for (const p of tally.done.splice(e.done)) { tally.words -= p.words; tally.seconds -= p.seconds; }
      }
      break;
    case "chunk_done": {
      const p = { words: num(e.words), seconds: num(e.seconds) };
      tally.done.push(p); tally.words += p.words; tally.seconds += p.seconds;
      if (e.usage && typeof e.usage === "object") tally.usage = e.usage;
      break;
    }
    default: break;
  }
  if (tally.open && t != null && t > tally.open.last) tally.open.last = t;
  // The end of an attempt: nothing after it (a late log line) counts as time spent.
  if (["done", "stopped", "failed"].includes(e.type)) close(tally);
  return tally;
}

/** The whole-run totals. `now` (unix seconds) and `live` (the run is working now) let the open attempt's clock run.
 *  `elapsed` is null when no attempt has started; `rate` (words a second) is 0 until a part is done; `usage` is null
 *  when no part has reported any. */
export function runTotals(tally, { now = 0, live = false } = {}) {
  let elapsed = tally.open || tally.closed ? tally.closed : null;
  if (tally.open) elapsed += Math.max(0, (live && now ? Math.max(now, tally.open.last) : tally.open.last) - tally.open.start);
  const u = plusUsage(tally.prior, tally.usage);
  const anyUsage = u.output_tokens || u.seconds || u.cost_usd || u.refusals;
  return {
    elapsed,
    words: tally.words,
    seconds: tally.seconds,
    rate: tally.seconds > 0 ? tally.words / tally.seconds : 0,
    usage: anyUsage ? u : null,
  };
}

/** The Started cell: date and time, always ("Oct 28, 14:05"), so two runs of one book on the same day differ. The
 *  locale's own order and 12/24-hour clock; the year only when it is not this year. */
export function startedLabel(t, { now = Date.now() / 1000, locale, timeZone } = {}) {
  if (!(typeof t === "number" && isFinite(t) && t > 0)) return "";
  const d = new Date(t * 1000);
  const year = (x) => new Intl.DateTimeFormat("en", { year: "numeric", timeZone }).format(x);
  const day = { month: "short", day: "numeric", timeZone };
  if (year(d) !== year(new Date(now * 1000))) day.year = "numeric";
  // The date and the time formatted apart and joined with a comma: Safari's en-US joins them with " at ", which the
  // column has no room for.
  const time = new Intl.DateTimeFormat(locale, { hour: "numeric", minute: "2-digit", timeZone }).format(d);
  return `${new Intl.DateTimeFormat(locale, day).format(d)}, ${time}`;
}

/** The full date and time, for the cell's tooltip. */
export function startedTitle(t, { locale, timeZone } = {}) {
  if (!(typeof t === "number" && isFinite(t) && t > 0)) return "";
  return `Started ${new Intl.DateTimeFormat(locale, { dateStyle: "full", timeStyle: "medium", timeZone }).format(new Date(t * 1000))}`;
}

/** The phone jump row: the sections this run's page has, in page order. `side` is a run that only draws (pictures
 *  or style previews), which has only its progress and its log. */
export function runSections({ side = false } = {}) {
  return side ? [["progress", "Progress"], ["log", "Log"]]
    : [["progress", "Progress"], ["totals", "Totals"], ["found", "Discoveries"], ["parts", "Parts"], ["log", "Log"]];
}
