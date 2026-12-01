// What the Book view takes out of an EPUB before foliate-js shows it (bookview.js), dependency-free and tested by
// tests/js/run_booksafe.mjs.
//
// foliate renders each section in an iframe that is same-origin with the app and allowed to run scripts (it needs both:
// the Book view reads the section document to tag its blocks, and WebKit drops events without allow-scripts). An EPUB is
// untrusted, so nothing in it may run: every document foliate makes a URL for goes through `cleanDocument` (or is made
// inert), and every style sheet through `cleanCss`, before its URL exists. What a book needs to look like itself stays:
// its markup, its <style> and <link rel=stylesheet>, its pictures and its internal links.
//
// The walk uses only the DOM calls a browser document and the Node test shim both have: childNodes, nodeType, localName,
// nodeName, getAttribute/setAttribute/removeAttribute, attributes, parentNode.removeChild/insertBefore, Text.data, and
// processing instructions' target and data.

/** Elements removed with everything inside them. */
export const DROP = new Set(["script", "iframe", "frame", "frameset", "object", "embed", "applet", "base", "foreignobject",
  "portal", "noembed", "param"]);
/** Elements removed but whose children stay (a form's text is the book's). */
export const UNWRAP = new Set(["form"]);
/** Attributes that would attach a shadow root from markup (declarative shadow DOM): its content is the template's. */
export const SHADOW_ATTRS = new Set(["shadowrootmode", "shadowroot", "shadowrootdelegatesfocus", "shadowrootclonable",
  "shadowrootserializable"]);
/** Attributes that hold a URL a browser may follow or load. */
export const URL_ATTRS = new Set(["href", "src", "xlink:href", "action", "formaction", "poster", "srcset", "data", "background",
  "lowsrc", "dynsrc", "codebase", "cite", "longdesc", "ping"]);

const ACTIVE_URL = /^(?:javascript|vbscript|livescript|mocha):|^data:(?:text\/html|application\/xhtml|image\/svg|text\/xml|application\/xml)/i;
// Browsers ignore control characters and whitespace inside a scheme ("java\tscript:"), so they are taken out first.
const squeeze = (v) => String(v ?? "").replace(/[\u0000- \u007f-\u009f]+/g, "");

/** Whether a URL attribute value would run something (a script URL, or an HTML/SVG/XML document as data). */
export function activeUrl(value) {
  const v = squeeze(value);
  if (ACTIVE_URL.test(v)) return true;
  // srcset is a list: any candidate counts.
  return v.includes(",") && String(value).split(",").some((part) => ACTIVE_URL.test(squeeze(part.trim().split(/\s+/)[0])));
}

/** CSS escapes resolved (`\69 ` → "i", `\:` → ":"), and comments taken out, so a rule is judged as a CSS parser reads it. */
export function unescapeCss(text) {
  return String(text ?? "")
    .replace(/\/\*[\s\S]*?\*\//g, "")
    .replace(/\\([0-9a-fA-F]{1,6})(\r\n|[ \t\r\n\f])?|\\([^\r\n\f0-9a-fA-F])/g, (_, hex, _ws, ch) => {
      if (ch != null) return ch;
      const n = parseInt(hex, 16);
      return n === 0 || n > 0x10ffff || (n >= 0xd800 && n <= 0xdfff) ? "�" : String.fromCodePoint(n);
    });
}

/** Whether one rule or declaration (already unescaped) may reach outside the book or run. */
function badRule(u) {
  const t = u.toLowerCase();
  const imp = /@import\s+(?:url\(\s*)?["']?\s*([^"')\s;]*)/.exec(t);
  if (imp) {
    const url = imp[1];
    if (!(/^blob:/.test(url) || (!/^[a-z][a-z0-9+.-]*:/.test(url) && !url.startsWith("//")))) return true;
  }
  for (const m of t.matchAll(/url\(\s*(?:"([^"]*)"|'([^']*)'|([^)"']*))\s*\)/g)) if (activeUrl(m[1] ?? m[2] ?? m[3])) return true;
  return /expression\s*\(|(?:^|[\s;{])behavior\s*:|-moz-binding\s*:/.test(t);
}

/**
 * A style sheet (or a `style` attribute) with every rule or declaration taken out that, read as a CSS parser reads it
 * (escapes resolved), imports from outside the book (foliate has already turned the book's own imports into blob: URLs;
 * relative ones stay), uses a script or document URL in `url()`, or uses `expression()`, `behavior` or `-moz-binding`.
 * Everything else is kept exactly as written.
 */
export function cleanCss(css) {
  const s = String(css ?? "");
  // Cut into pieces at ; { } outside strings and comments; each piece is judged on its own.
  let out = "", piece = "", quote = null;
  const flush = (end) => {
    if (badRule(unescapeCss(piece))) out += end === ";" ? "" : end;
    else out += piece + end;
    piece = "";
  };
  for (let i = 0; i < s.length; i++) {
    const ch = s[i];
    if (ch === "\\" && i + 1 < s.length) { piece += ch + s[++i]; continue; }
    if (quote) { piece += ch; if (ch === quote) quote = null; continue; }
    if (ch === '"' || ch === "'") { quote = ch; piece += ch; continue; }
    if (ch === "/" && s[i + 1] === "*") { const e = s.indexOf("*/", i + 2); const end = e < 0 ? s.length : e + 2; piece += s.slice(i, end); i = end - 1; continue; }
    if (ch === ";" || ch === "{" || ch === "}") flush(ch);
    else piece += ch;
  }
  if (piece) flush("");
  return out;
}

const lname = (n) => String(n.localName || n.nodeName || "").toLowerCase();
const attrList = (el) => (el.attributes ? Array.from(el.attributes, (a) => ({ name: a.name, value: a.value })) : []);

/**
 * Take every way to run code out of a parsed (X)HTML or SVG document, in place.
 * @returns {{elements: number, attributes: number, urls: number, instructions: number}} what was taken out
 */
export function cleanDocument(doc) {
  const out = { elements: 0, attributes: 0, urls: 0, instructions: 0 };
  const remove = (n) => { n.parentNode?.removeChild(n); };
  const walk = (node) => {
    for (const c of Array.from(node.childNodes || [])) {
      if (c.nodeType === 7) {
        // Only a CSS style sheet instruction stays: an XSLT one would let the book rewrite itself into anything.
        const css = c.target === "xml-stylesheet" && /type\s*=\s*["']text\/css["']/i.test(c.data || "") && !activeUrl((/href\s*=\s*["']([^"']*)/i.exec(c.data || "") || [])[1]);
        if (!css) { remove(c); out.instructions++; }
        continue;
      }
      if (c.nodeType !== 1) continue;
      const name = lname(c);
      if (DROP.has(name) || (name === "meta" && c.getAttribute("http-equiv") != null)
        || (name === "link" && !/(^|\s)stylesheet(\s|$)/i.test(c.getAttribute("rel") || ""))
        // SVG animation that sets a link's target (<set attributeName="href" to="javascript:…">).
        || ((name === "set" || name === "animate") && /href$/i.test(c.getAttribute("attributeName") || ""))) {
        remove(c); out.elements++; continue;
      }
      for (const a of attrList(c)) {
        const an = a.name.toLowerCase();
        if (an.startsWith("on") || SHADOW_ATTRS.has(an)) { c.removeAttribute(a.name); out.attributes++; continue; }
        const local = an.includes(":") ? an.split(":").pop() : an;
        if ((URL_ATTRS.has(an) || URL_ATTRS.has(local)) && activeUrl(a.value)) { c.removeAttribute(a.name); out.urls++; continue; }
        if (an === "style") { const v = cleanCss(a.value); if (v !== a.value) c.setAttribute(a.name, v); }
        if (an === "srcdoc") { c.removeAttribute(a.name); out.attributes++; }
      }
      if (name === "style") {
        const texts = Array.from(c.childNodes || []).filter((t) => t.nodeType === 3 || t.nodeType === 4);
        const css = texts.map((t) => t.data).join("");
        const clean = cleanCss(css);
        if (clean !== css && texts.length) { texts[0].data = clean; for (const t of texts.slice(1)) remove(t); }
        continue;
      }
      walk(c);
      // A <template> keeps its markup in a separate fragment (template.content), which a walk of childNodes never sees.
      if (c.content && c.content.childNodes) walk(c.content);
      if (UNWRAP.has(name)) {
        for (const k of Array.from(c.childNodes || [])) c.parentNode.insertBefore(k, c);
        remove(c); out.elements++;
      }
    }
  };
  walk(doc);
  return out;
}

/** The media types foliate parses and rewrites; each is cleaned as a document of that type. */
export const DOCUMENT_TYPES = new Set(["application/xhtml+xml", "text/html", "image/svg+xml"]);
/** A type a browser could render as an active document, other than those (sent as plain text instead). */
export function activeType(type) {
  const t = String(type || "").toLowerCase();
  return /html|xml|svg|xsl|javascript|ecmascript/.test(t) && !DOCUMENT_TYPES.has(t) && t !== "text/css";
}
