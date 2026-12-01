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

/**
 * A style sheet with what may reach outside the book or run taken out: `@import` of anything but a blob: URL (foliate has
 * already turned the book's own relative imports into blob: URLs) or a relative one, and any `url(javascript:…)` or other
 * active URL, `expression(…)`, `behavior:` and `-moz-binding:`.
 */
export function cleanCss(css) {
  let s = String(css ?? "");
  s = s.replace(/@import\s+(?:url\(\s*)?(["']?)([^"')\s;]*)\1\s*\)?[^;]*;?/gi, (m, _q, url) =>
    /^blob:/i.test(url) || (!/^[a-z][a-z0-9+.-]*:/i.test(url) && !url.startsWith("//")) ? m : "");
  s = s.replace(/url\(\s*(?:"([^"]*)"|'([^']*)'|([^)]*?))\s*\)/gi, (m, d, q, bare) => (activeUrl(d ?? q ?? bare) ? "url()" : m));
  s = s.replace(/expression\s*\(/gi, "invalid(").replace(/(-moz-binding|behavior)\s*:/gi, "x-removed:");
  return s;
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
        if (an.startsWith("on")) { c.removeAttribute(a.name); out.attributes++; continue; }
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
