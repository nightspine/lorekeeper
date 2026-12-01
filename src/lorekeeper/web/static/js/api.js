import { floorP, positionPairs } from "./serverat.js";

/**
 * The query string of a mentions request. `fin` is "key,key" of the finished earlier books, "" for none (sent as
 * `fin=`, never left out); null only outside a series, where it is not sent.
 */
export function mentionsQuery({ entity, seq, order = null, fin = null }) {
  return `entity=${encodeURIComponent(entity)}&seq=${seq}${order ? `&order=${encodeURIComponent(order)}` : ""}${fin != null ? `&fin=${encodeURIComponent(fin)}` : ""}`;
}
/** What a repaint is remembered by: a change in any part asks the server again. `rev` is the index's `provenance.updated` (an edit changes it; a merge does not, which is why `generation()` below also exists). */
export const mentionsSig = (key, id, seq, order = null, fin = null, rev = "") =>
  `${key}\n${id}\n${seq}\n${order ?? ""}\n${fin == null ? "-" : `fin:${fin}`}\n${rev ?? ""}`;

/** May the "Counting mentions…" line show? Only for the newest section whose request has not settled and whose box is still hidden. */
export const loadingMayShow = ({ current, settled, hidden }) => Boolean(current && !settled && hidden);

/**
 * Which mentions request is the newest. `next()` starts one; `invalidate()` (an edit or merge reloaded the index)
 * makes every request still pending or in flight stale, so its answer is neither painted nor remembered.
 */
export function generation() {
  let n = 0;
  return { next: () => ++n, invalidate: () => { n++; }, current: (g) => g === n };
}

async function request(method, url, body, opts = {}) {
  // A FormData body (a file) goes as multipart: the browser sets its own Content-Type with the boundary.
  const form = typeof FormData !== "undefined" && body instanceof FormData;
  const res = await fetch(url, {
    method,
    // Required on every change; other websites can't send it (CSRF protection on the server).
    headers: { "X-Lorekeeper": "1", ...(body && !form ? { "Content-Type": "application/json" } : {}) },
    body: form ? body : body ? JSON.stringify(body) : undefined,
    signal: opts.signal,
  });
  if (!res.ok) {
    let detail = res.statusText, code = "", why = "";
    try { const j = await res.json(); detail = j.detail || detail; code = j.code || ""; why = typeof j.why === "string" ? j.why : ""; } catch {}
    if (!opts.auth) {
      if (res.status === 401) redirectToLogin();
      else if (res.status === 403 && code === "password-change-required") redirectTo("#/password");
    }
    const err = new Error(detail);
    err.status = res.status;
    err.code = code;
    if (why) err.why = why;
    throw err;
  }
  return res.json();
}

/** Only same-page hashes are ever followed after sign-in; never a URL, never the sign-in pages themselves. */
export function safeNext(next) {
  if (typeof next !== "string" || !next.startsWith("#/")) return "";
  const route = next.slice(2).split(/[/?]/)[0];
  return route === "login" || route === "password" ? "" : next;
}
function redirectTo(hash) {
  if (location.hash !== hash) location.hash = hash;
}
/** app.js sets `hooks.unauthorized` so a 401 on a stale cookie also marks the page as signed out. */
export const hooks = { unauthorized: null };
function redirectToLogin() {
  hooks.unauthorized?.();
  const here = location.hash;
  if (/^#\/login(\?|$)/.test(here)) return;
  const next = safeNext(here);
  redirectTo("#/login" + (next ? "?next=" + encodeURIComponent(next) : ""));
}

/** A multipart body holding one file as `file` (a Blob without a name gets one from its type). */
function fileForm(file) {
  const form = new FormData();
  const ext = { "image/png": "png", "image/jpeg": "jpg", "image/webp": "webp" }[file?.type] || "bin";
  form.append("file", file, typeof file?.name === "string" && file.name ? file.name : `reference.${ext}`);
  return form;
}

let catalogCache = null;
let aboutCache = null;
/** The Reader's position as query pairs (`p`, and `finished` as "key,key", sent as `finished=` when none is finished so
 *  the request never leans on a server default); none without a position. */
const atPairs = (at, key = null) => positionPairs(at, key);
const atQuery = (at) => { const q = new URLSearchParams(atPairs(at)).toString(); return q ? `?${q}` : ""; };
/** Book ids and index keys whose "I've read this book" flag is set here (`lk-reveal-<id>` = 1): the Runs page sends them as
 *  `read=` so the server shows those books' runs whole and every other run with unread chapters by number. */
function readBooks() {
  const out = [];
  try {
    for (let i = 0; i < localStorage.length; i++) {
      const k = localStorage.key(i);
      if (k && k.startsWith("lk-reveal-") && localStorage.getItem(k) === "1") out.push(k.slice(10));
    }
  } catch {}
  return out;
}
const atBody = (at) => (at && at.p != null ? { p: at.p, finished: at.finished || [] } : {});

export const api = {
  /** The server's version ({version}), asked once per page load. Plain fetch, never redirects: signed out, a failed
   *  request or an older server without the route answer null (and a later call asks again). */
  about: () => {
    if (!aboutCache) {
      aboutCache = fetch("/api/about").then((res) => (res.ok ? res.json() : null)).catch(() => null)
        .then((d) => (d && typeof d.version === "string" && /^[\w.+-]{1,40}$/.test(d.version) ? d : null));
      aboutCache.then((d) => { if (!d) aboutCache = null; });
    }
    return aboutCache;
  },
  /** Who is signed in. Plain fetch, never redirects; a 404 or a failed request means an older server with no sign-in. */
  session: async () => {
    try {
      const res = await fetch("/api/auth/session");
      if (!res.ok) return { auth: false };
      return await res.json();
    } catch { return { auth: false }; }
  },
  login: (username, password) => request("POST", "/api/auth/login", { username, password }, { auth: true }),
  logout: () => request("POST", "/api/auth/logout", undefined, { auth: true }),
  changePassword: (current, next) => request("POST", "/api/auth/password", { current, new: next }, { auth: true }),
  ollama: () => request("GET", "/api/ollama"),
  // Cloud model providers (Claude, OpenAI, Gemini, ...): status, models and prices; keys are only ever returned masked.
  providers: (fresh = false) => request("GET", `/api/providers${fresh ? "?fresh=true" : ""}`),
  setProvider: (id, body) => request("PUT", `/api/providers/${encodeURIComponent(id)}`, body),
  deleteProvider: (id) => request("DELETE", `/api/providers/${encodeURIComponent(id)}`),
  claude: (fresh = false) => request("GET", `/api/claude${fresh ? "?fresh=true" : ""}`),   // legacy alias, kept for the older build dialog
  /** The uploaded books. `build` is the build form only (it chooses what to index, so section titles come whole); everything else asks without. */
  books: ({ build = false } = {}) => request("GET", `/api/books${build ? "?build=1" : ""}`),
  deleteBook: (id) => request("DELETE", `/api/books/${id}`),
  jobs: () => { const read = readBooks().filter((x) => /^[\w.:-]{1,200}$/.test(x)); return request("GET", `/api/jobs${read.length ? `?read=${encodeURIComponent(read.join(","))}` : ""}`); },
  /** One run; `all` says the person has read the whole book ("I've read this book"), so its chapter names and totals come whole. */
  job: (id, { all = false } = {}) => request("GET", `/api/jobs/${id}${all ? "?finished=all" : ""}`),
  /** The run's event stream address (same rule as `job`). */
  jobEventsUrl: (id, { all = false } = {}) => `/api/jobs/${id}/events${all ? "?finished=all" : ""}`,
  /** Tell the server where the reader is, as a hint for what it holds back (it never moves the Reader). `at` = { p, finished: [keys] }. */
  putReading: (key, at) => request("PUT", `/api/library/${encodeURIComponent(key)}/reading`, { p: at.p, finished: at.finished || [] }),
  createJob: (book_id, config) => request("POST", "/api/jobs", { book_id, config }),
  stopJob: (id) => request("POST", `/api/jobs/${id}/stop`),
  resumeJob: (id) => request("POST", `/api/jobs/${id}/resume`),
  deleteJob: (id) => request("DELETE", `/api/jobs/${id}`),
  library: () => request("GET", "/api/library"),
  /** The catalog, fresh. Its answer also fills the shared copy below. */
  catalog: () => {
    const promise = request("GET", "/api/catalog");
    catalogCache = { at: Date.now(), promise };
    promise.catch(() => { if (catalogCache?.promise === promise) catalogCache = null; });
    return promise;
  },
  /** The catalog no older than `maxAge` ms: one request shared by the rail's count, the palette and a page opening
   *  at the same moment (an answer still on its way counts). */
  catalogShared: (maxAge = 60000) => (catalogCache && Date.now() - catalogCache.at < maxAge ? catalogCache.promise : api.catalog()),
  book: (key) => request("GET", `/api/catalog/books/${encodeURIComponent(key)}`),
  preflight: (key) => request("GET", `/api/catalog/books/${encodeURIComponent(key)}/preflight`),
  prepare: (key) => request("POST", `/api/catalog/books/${encodeURIComponent(key)}/prepare`),
  setDefault: (key, version) => request("PUT", `/api/catalog/books/${encodeURIComponent(key)}/default`, { version }),
  setSeries: (key, name, index) => request("PUT", `/api/catalog/books/${encodeURIComponent(key)}/series`, { name, index }),
  buildMany: (keys, config) => request("POST", "/api/catalog/build", { keys, config }),
  bookorbit: () => request("GET", "/api/sources/bookorbit"),
  connectBookOrbit: (url, username, password) => request("POST", "/api/sources/bookorbit", { url, username, password }),
  syncBookOrbit: () => request("POST", "/api/sources/bookorbit/sync"),
  bookorbitLibraries: (ids) => request("PUT", "/api/sources/bookorbit/libraries", { ids }),
  disconnectBookOrbit: () => request("DELETE", "/api/sources/bookorbit"),
  askStatus: () => request("GET", "/api/ask"),
  /** One question, answered from the index's gated view; `signal` lets the person cancel the wait. */
  ask: (key, body, signal) => request("POST", `/api/library/${encodeURIComponent(key)}/ask`, body, { signal }),
  index: (key) => request("GET", `/api/library/${encodeURIComponent(key)}`),
  duplicates: (key) => request("GET", `/api/library/${encodeURIComponent(key)}/duplicates`),
  checkDuplicates: (key) => request("POST", `/api/library/${encodeURIComponent(key)}/duplicates/check`),
  /** `manual: true` marks a merge the person picked (the server records it so a rebuild keeps it). */
  merge: (key, pairs, { manual = false } = {}) => request("POST", `/api/library/${encodeURIComponent(key)}/merge`, manual ? { pairs, manual: true } : { pairs }),
  undoMerge: (key, id) => request("POST", `/api/library/${encodeURIComponent(key)}/merge/${encodeURIComponent(id)}/undo`),
  markDistinct: (key, a, b) => request("POST", `/api/library/${encodeURIComponent(key)}/distinct`, { a, b }),
  /** One change to an index built here (see editor.js); the response carries an undo id. */
  edit: (key, op) => request("POST", `/api/library/${encodeURIComponent(key)}/edits`, op),
  /** Undo the latest change, edit or merge. */
  undo: (key, id) => request("POST", `/api/library/${encodeURIComponent(key)}/undo/${encodeURIComponent(id)}`),
  /** Paragraphs around `seq` in an edition on disk, for choosing a reveal point. */
  // Only the edit form's paragraph picker and reveal line ask for these (`edit=1`: the paragraph the person is choosing a reveal
  // point at, which may lie past the position); the position (`at`) names the chapter for them. Nothing else sends `edit`.
  blocks: (hash, seq, before = 2, after = 2, indexKey = null, at = null) =>
    request("GET", `/api/editions/${encodeURIComponent(hash)}/blocks?${new URLSearchParams([["seq", String(seq)], ["before", String(before)], ["after", String(after)], ["edit", "1"], ...atPairs(at, indexKey)])}`),
  /** Mentions of one entry per chapter, up to block `seq` (finished). Null when the server has nothing to count (no EPUB, older server, entry not visible). */
  mentions: async (key, entity, seq, { order = null, fin = null } = {}) => {
    // order and fin are the Reader's own URL values, so the server gates with the view the drawer shows.
    const res = await fetch(`/api/library/${encodeURIComponent(key)}/mentions?${mentionsQuery({ entity, seq, order, fin })}`);
    if (!res.ok) return null;
    return res.json();
  },
  /** The book's table of contents for the reading steps; chapters past `at` come named by number only. Null when the server has none. */
  readToc: async (key, at = null) => {
    const res = await fetch(`/api/library/${encodeURIComponent(key)}/read/toc${atQuery(at)}`, { headers: { "X-Lorekeeper": "1" } });
    return res.ok ? res.json() : null;
  },
  /** One chapter of the book's own text for the reading view, by `chapter` (n of the chapter map) or by the `seq` of a block in it. */
  readChapter: (key, { chapter = null, seq = null, at = null } = {}) =>
    request("GET", `/api/library/${encodeURIComponent(key)}/read?${new URLSearchParams([chapter != null ? ["chapter", String(chapter)] : ["seq", String(seq)], ...atPairs(at)])}`),
  /** The EPUB this index was built from, as a Blob, for the Book view (404 `no-book-file` when it is not here). */
  bookFile: async (key) => {
    const res = await fetch(`/api/library/${encodeURIComponent(key)}/book.epub`);
    if (!res.ok) {
      let detail = res.statusText, code = "";
      try { const j = await res.json(); detail = j.detail || detail; code = j.code || ""; } catch {}
      if (res.status === 401) redirectToLogin();
      const err = new Error(detail);
      err.status = res.status;
      err.code = code;
      throw err;
    }
    return res.blob();
  },
  /** The EPUB's spine with the seqs each item holds: {items: [{spineChild, href, linear, first, count}], blocks}. */
  /** The person's own bookmarks of this book (oldest first), kept on this server, never in an index. */
  bookmarks: (key) => request("GET", `/api/library/${encodeURIComponent(key)}/bookmarks`),
  addBookmark: (key, b) => request("POST", `/api/library/${encodeURIComponent(key)}/bookmarks`, b),
  noteBookmark: (key, id, note) => request("PUT", `/api/library/${encodeURIComponent(key)}/bookmarks/${encodeURIComponent(id)}`, { note }),
  deleteBookmark: async (key, id) => {
    const res = await fetch(`/api/library/${encodeURIComponent(key)}/bookmarks/${encodeURIComponent(id)}`, { method: "DELETE", headers: { "X-Lorekeeper": "1" } });
    if (!res.ok && res.status !== 404) { const e = new Error(res.statusText); e.status = res.status; throw e; }
  },
  bookSpine: (key) => request("GET", `/api/library/${encodeURIComponent(key)}/book/spine`),
  /** Start an empty index for a library book, to write by hand. */
  handmade: (catalogKey, license = null) => request("POST", `/api/catalog/books/${encodeURIComponent(catalogKey)}/handmade`, license ? { license } : {}),
  /** Book Orbit's reading position for this index. A 404 means an older server: treated as "not synced", no message. */
  position: async (key) => {
    try {
      const res = await fetch(`/api/library/${encodeURIComponent(key)}/position`);
      if (res.status === 404) return { synced: false, reason: "no-route" };
      if (!res.ok) return { synced: false, reason: "unreachable" };
      return await res.json();
    } catch { return { synced: false, reason: "unreachable" }; }
  },
  // ---- community indexes (the server talks to the registry; the browser never does) ----
  communityConfig: () => request("GET", "/api/community"),
  setCommunity: (enabled, url) => request("PUT", "/api/community", url ? { enabled, url } : { enabled }),
  communityBook: (catalogKey) => request("GET", `/api/community/books/${encodeURIComponent(catalogKey)}`),
  communityFetch: (catalogKey, id, digest) => request("POST", "/api/community/fetch", { catalogKey, id, digest }),
  communityPreview: (hex) => request("GET", `/api/community/preview/${encodeURIComponent(hex)}`),
  communityInstall: (catalogKey, id, digest) => request("POST", "/api/community/install", { catalogKey, id, digest }),
  communityUninstall: (libraryKey) => request("DELETE", `/api/community/installed/${encodeURIComponent(libraryKey)}`),
  communityAudit: (digest) => request("POST", "/api/community/audit", { digest }),
  shareCheck: (libraryKey) => request("POST", `/api/community/share/${encodeURIComponent(libraryKey)}/check`),
  shareAudit: (libraryKey) => request("POST", `/api/community/share/${encodeURIComponent(libraryKey)}/audit`),
  shareBundleUrl: (libraryKey) => `/api/community/share/${encodeURIComponent(libraryKey)}/bundle`,
  // ---- pictures (art sets beside an index; the Reader gates them by `from`, see art.js) ----
  /** The art set of an index in one style (the server's default without one): the manifest, the styles present, `screened`.
   *  Null when the index has no art set or the server has no picture routes (an older server). */
  art: async (key, style = null, at = null) => {
    const q = new URLSearchParams([...(style ? [["style", style]] : []), ...atPairs(at)]).toString();
    const res = await fetch(`/api/library/${encodeURIComponent(key)}/art${q ? `?${q}` : ""}`);
    if (res.status === 404) return null;
    if (!res.ok) throw new Error(res.statusText);
    return res.json();
  },
  /** Write the prompt for one picture (one text call, nothing drawn). `p` is the reader's frontier anchor. */
  artPrompt: (key, body, signal) => request("POST", `/api/library/${encodeURIComponent(key)}/art/prompt`, body, { signal }),
  /** Draw a picture from the given (possibly edited) prompt and file it; a refusal is a 422 with code "refused". */
  /** Rewrite a prompt the image provider refused, so the same moment can be drawn: the prompt route's body plus the refused
   *  `text` and the provider's `reason`; answers the prompt route's shape. */
  artSoften: (key, body, signal) => request("POST", `/api/library/${encodeURIComponent(key)}/art/soften`, body, { signal }),
  artDraw: (key, body, signal) => request("POST", `/api/library/${encodeURIComponent(key)}/art/draw`, body, { signal }),
  /** Pictures taken out that can still be restored (newest first, gated by the position). Null on an older server. */
  artRemoved: async (key, at = null) => {
    const q = new URLSearchParams(atPairs(at, key)).toString();
    const res = await fetch(`/api/library/${encodeURIComponent(key)}/art/removed${q ? `?${q}` : ""}`);
    if (!res.ok) return null;
    return res.json();
  },
  artDelete: (key, id) => request("DELETE", `/api/library/${encodeURIComponent(key)}/art/${encodeURIComponent(id)}`),
  /** Draw the saved prompt again. The record's own reference pictures (`userRefs`) go again unless `refs` is given
   *  ([{ sha, note? }], [] for none). */
  artRedraw: (key, id, note, p = null, refs = null) => request("POST", `/api/library/${encodeURIComponent(key)}/art/${encodeURIComponent(id)}/redraw`,
    { note, ...(typeof p === "string" && p ? { p } : {}), ...(Array.isArray(refs) ? { refs } : {}) }),
  /** Upload one of the person's own reference pictures for a drawing: { sha, ext, width, height, bytes, url }; 413
   *  `too-large`, 422 `bad-image` with the server's sentence. Kept beside the edition's pictures, never in the index. */
  artRefUpload: (key, file, signal) => request("POST", `/api/library/${encodeURIComponent(key)}/art/refs`, fileForm(file), { signal }),
  /** Change a drawn picture's own reference pictures (what a redraw sends) without drawing: the record back, with `undo`. */
  artRefsPut: (key, id, refs) => request("PUT", `/api/library/${encodeURIComponent(key)}/art/${encodeURIComponent(id)}/refs`, { refs }),
  /** Look at a picture for drawing faults: { faults: [{ what, where, severity, kind }], cost, model: { provider, model } }. `at` is { p, finished }; `picker` an
   *  optional { provider, model } (the lightbox sends none: the server picks its strong checker). 409 "no-vision" when no model here can see pictures. */
  artCheck: (key, id, at = {}, picker = null, signal) => request("POST", `/api/library/${encodeURIComponent(key)}/art/${encodeURIComponent(id)}/check`,
    { ...at, ...(picker ? { picker } : {}) }, { signal }),
  /** Fix a picture's drawing faults with one edit by the model that drew it: { faults, note? } plus { p, finished };
   *  answers like a redraw (the new record, `replaces`, `undo`, `cost`) plus `verified` and `beforeUrl`; 422 "unchanged" when the fix changed nothing (nothing filed). */
  artFix: (key, id, body) => request("POST", `/api/library/${encodeURIComponent(key)}/art/${encodeURIComponent(id)}/fix`, body),
  /** Fix one panel of a comic page: { k, text?, note? } plus { p, finished }; answers like the fix route. 422 "unchanged" when nothing changed. */
  artPanel: (key, id, body) => request("POST", `/api/library/${encodeURIComponent(key)}/art/${encodeURIComponent(id)}/panel`, body),
  /** Edit the world note of one style's art set (the style's slug: each style has its own manifest). */
  artWorld: (key, text, style = null) => request("PUT", `/api/library/${encodeURIComponent(key)}/art/world`, style ? { text, style } : { text }),
  /** { pictures, price, chapters } for the Pictures choices; `key` may be empty before a first build (the server then counts roughly or 404s). */
  // `chapters` is a list of plan numbers, sent as "1,3,4"; an empty list is sent as "chapters=" (no chapter), absent as all.
  artEstimate: (q) => request("GET", `/api/art/estimate?${new URLSearchParams(Object.entries(q)
    .map(([k, v]) => [k, Array.isArray(v) ? v.join(",") : (k === "p" || k === "until") ? floorP(v) : v])
    .filter(([k, v]) => v != null && (v !== "" || Array.isArray(q[k]))).map(([k, v]) => [k, String(v)]))}`),
  /** The standalone "Add pictures" run on an existing index: a job of kind "art". */
  artRun: (key, art) => request("POST", `/api/library/${encodeURIComponent(key)}/art/run`, { art }),
  /** The picture styles: the built-in ones first, then the custom ones saved on this server.
   *  { styles: [{ slug, name, text, builtin, preview, stale }] } (styles.js checks every field). */
  styles: () => request("GET", "/api/styles"),
  styleCreate: (body) => request("POST", "/api/styles", body),
  styleUpdate: (slug, body) => request("PUT", `/api/styles/${encodeURIComponent(slug)}`, body),
  styleDelete: (slug) => request("DELETE", `/api/styles/${encodeURIComponent(slug)}`),
  /** Draw a custom style's preview of the shared scene ({ provider?, model?, quality? }); replaces the old one. */
  stylePreview: (slug, body = {}) => request("POST", `/api/styles/${encodeURIComponent(slug)}/preview`, body),
  /** Give a custom style its reference picture (a PNG, JPEG or WebP File or Blob), replacing any old one: the row back. */
  styleReference: (slug, file) => request("PUT", `/api/styles/${encodeURIComponent(slug)}/reference`, fileForm(file)),
  styleReferenceDelete: (slug) => request("DELETE", `/api/styles/${encodeURIComponent(slug)}/reference`),
  /** Describe a picture's drawing style in a sentence, storing nothing: { text, provider, model, cost }.
   *  409 `no-vision-model` when no configured model can see pictures. */
  styleDescribe: (file, opts = {}) => request("POST", "/api/styles/describe", fileForm(file), opts),
  // ---- a book's own style previews: one scene of the book in every style, per image provider (web/previews.py) ----
  // `at` is the Reader's position ({ p, finished }) when there is one: the moments then reach up to it, and a scene drawn
  // further on shows only at a position that reaches it. Without it only the opening's moments are offered.
  /** { scene, providers: { gemini: { slug: { url, model, quality, stale } } }, moments: [{ kind, target, chapter, storyChapter, summary }], drawing, hidden, bookStyle }. */
  previews: (key, at = null) => request("GET", `/api/library/${encodeURIComponent(key)}/previews${atQuery(at)}`),
  /** { pictures, price (null: unknown), styles, providers: [{ provider, label, model, quality, price, pictures }] }. */
  previewsEstimate: (key, { scene = null, redraw = false, at = null } = {}) => request("GET", `/api/library/${encodeURIComponent(key)}/previews/estimate?${new URLSearchParams([
    ...(scene ? [["scene", scene]] : []), ...(redraw ? [["redraw", "true"]] : []),
    ...atPairs(at)])}`),
  /** Queue the previews job ({ scene?, redraw?, styles?, providers? }, plus the position as `at`): the job back. */
  previewsDraw: (key, body = {}, at = null) => request("POST", `/api/library/${encodeURIComponent(key)}/previews`, { ...body, ...atBody(at) }),
  /** The book's picture style, the one new pictures of this book start from: { style: slug | null, name, text, builtin }. */
  bookStyle: (key) => request("GET", `/api/library/${encodeURIComponent(key)}/art/style`),
  /** Set it (a live style's slug), or clear it with null: the same shape back. */
  setBookStyle: (key, style) => request("PUT", `/api/library/${encodeURIComponent(key)}/art/style`, { style: style || null }),
  previewsRemove: (key) => request("DELETE", `/api/library/${encodeURIComponent(key)}/previews`),
  /** Every art set on disk, per book: [{ key, title, textHash, styles: [{ style, slug, pictures, bytes }], bytes }]. */
  artSets: () => request("GET", "/api/art"),
  /** Remove a book's pictures (one style with `style`); 409 while a run draws them; undoable. */
  artRemove: (textHash, style = null) => request("DELETE", `/api/art/${encodeURIComponent(textHash)}${style ? `?style=${encodeURIComponent(style)}` : ""}`),
  /** The edition's chapter map. `at` is the reader's position ({ p, finished }) and `indexKey` the index it is read for: chapters past it
   *  come named by number only. */
  edition: async (hash, { at = null, indexKey = null } = {}) => {
    const q = new URLSearchParams(atPairs(at, indexKey)).toString();
    const res = await fetch(`/api/editions/${hash}${q ? `?${q}` : ""}`);
    return res.ok ? res.json() : null;
  },
  /** Upload with progress (fetch has no upload progress events). */
  upload(file, onProgress) {
    return new Promise((resolve, reject) => {
      const xhr = new XMLHttpRequest();
      const form = new FormData();
      form.append("file", file);
      xhr.open("POST", "/api/books");
      xhr.setRequestHeader("X-Lorekeeper", "1");
      xhr.upload.onprogress = (e) => e.lengthComputable && onProgress(e.loaded / e.total);
      xhr.onload = () => {
        let data = null;
        try { data = JSON.parse(xhr.responseText); } catch {}
        if (xhr.status >= 200 && xhr.status < 300) resolve(data);
        else reject(new Error((data && data.detail) || `Upload failed (${xhr.status})`));
      };
      xhr.onerror = () => reject(new Error("Upload failed: network error"));
      xhr.send(form);
    });
  },
};
