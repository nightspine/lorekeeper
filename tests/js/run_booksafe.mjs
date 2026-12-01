// booksafe.js: what the Book view takes out of an EPUB before foliate shows it (nothing in a book may run).
//   node tests/js/run_booksafe.mjs
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import assert from "node:assert/strict";
import { parseXhtml } from "./dom_shim.mjs";

const here = dirname(fileURLToPath(import.meta.url));
const web = join(here, "../../src/lorekeeper/web/static/js");
const { activeType, activeUrl, cleanCss, cleanDocument, unescapeCss } = await import(join(web, "booksafe.js"));
const { blocksFromDocument } = await import(join(web, "lorekeeper-client.js"));
let failed = 0;
const test = (name, fn) => { try { fn(); console.log(`ok   ${name}`); } catch (e) { failed++; console.log(`FAIL ${name}\n${e.stack}`); } };

// A small serializer for the shim's tree (the browser uses XMLSerializer).
const esc = (s) => s.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
function serialize(n) {
  if (n.nodeType === 3 || n.nodeType === 4) return esc(n.data);
  if (n.nodeType === 7) return `<?${n.target} ${n.data}?>`;
  if (n.nodeType === 9) return n.childNodes.map(serialize).join("");
  const attrs = n.attributes.map(({ name, value }) => ` ${name}="${esc(value).replace(/"/g, "&quot;")}"`).join("");
  const inner = (n.content ? n.content.childNodes : n.childNodes).map(serialize).join("");
  return `<${n.nodeName}${attrs}>${inner}</${n.nodeName}>`;
}
const all = (n, out = []) => { for (const c of n.childNodes) { out.push(c); all(c, out); if (c.content) all(c.content, out); } return out; };
const text = (doc) => all(doc).filter((n) => n.nodeType === 3).map((n) => n.data).join("");

const HOSTILE = `<?xml version="1.0" encoding="utf-8"?>
<?xml-stylesheet type="text/xsl" href="evil.xsl"?>
<?xml-stylesheet type="text/css" href="book.css"?>
<html xmlns="http://www.w3.org/1999/xhtml" xmlns:xlink="http://www.w3.org/1999/xlink"><head>
<title>Chapter</title>
<base href="https://evil.example/"/>
<meta http-equiv="refresh" content="0;url=javascript:alert(1)"/>
<meta charset="utf-8"/>
<link rel="stylesheet" href="blob:http://x/style"/>
<link rel="import" href="evil.html"/>
<script>fetch('/api/library')</script>
<style>@import "https://evil.example/x.css"; @import "blob:http://x/ok.css"; @import "local.css"; p { background: url(javascript:alert(1)); color: red }</style>
</head><body onload="steal()">
<p onclick="steal()">The first paragraph stays.</p>
<p>A <a href="javascript:alert(1)">bad link</a>, a <a href=" java&#x09;script:alert(1)">tabbed one</a> and a <a href="#ch2">good one</a>.</p>
<iframe src="evil.html" srcdoc="&lt;script&gt;x()&lt;/script&gt;"><p>inside a frame</p></iframe>
<object data="evil.svg"><p>object fallback</p></object>
<embed src="evil.swf"/>
<img src="pic.png" onerror="steal()" srcset="a.png 1x, javascript:alert(1) 2x"/>
<img src="data:image/svg+xml;base64,PHN2Zz4=" alt="svg as data"/>
<a href="data:text/html,&lt;script&gt;x()&lt;/script&gt;">data link</a>
<form action="javascript:alert(1)"><p>The form's text stays.</p><button formaction="javascript:x()">Go</button></form>
<video poster="javascript:alert(1)" src="clip.mp4"></video>
<svg xmlns="http://www.w3.org/2000/svg"><script>steal()</script><foreignObject><p>foreign</p></foreignObject>
<a xlink:href="javascript:alert(1)"><text>svg link</text></a><set attributeName="href" to="javascript:alert(1)"/></svg>
<p style="background:url(javascript:alert(1));color:blue">Styled paragraph.</p>
<applet code="x"></applet><frameset><frame src="evil.html"/></frameset>
<div><template shadowrootmode="open" shadowrootdelegatesfocus=""><img src="x" onerror="steal()"/><script>steal()</script><p>Shadow text stays.</p></template></div>
<style>@\\69 mport "https://evil.example/esc.css"; .e { background: url("\\6a avascript:alert(1)"); color: green }</style>
</body></html>`;

test("every active vector is taken out", () => {
  const doc = parseXhtml(HOSTILE, { instructions: true });
  const r = cleanDocument(doc);
  const nodes = all(doc);
  const names = nodes.filter((n) => n.nodeType === 1).map((n) => n.localName.toLowerCase());
  for (const bad of ["script", "iframe", "object", "embed", "base", "foreignobject", "applet", "frameset", "frame", "form", "set"]) {
    assert.ok(!names.includes(bad), `${bad} left`);
  }
  assert.ok(!nodes.some((n) => n.nodeType === 1 && n.localName === "meta" && n.getAttribute("http-equiv") != null), "meta http-equiv left");
  assert.ok(!nodes.some((n) => n.nodeType === 1 && n.localName === "link" && n.getAttribute("rel") === "import"), "non-stylesheet link left");
  assert.ok(nodes.some((n) => n.nodeType === 1 && n.localName === "link" && n.getAttribute("rel") === "stylesheet"), "the style sheet link went");
  for (const n of nodes.filter((x) => x.nodeType === 1)) {
    for (const { name, value } of n.attributes) {
      assert.ok(!/^on/i.test(name), `${n.localName} keeps ${name}`);
      assert.ok(name !== "srcdoc", "srcdoc left");
      assert.ok(!/^shadowroot/i.test(name), `${n.localName} keeps ${name}`);
      assert.ok(!activeUrl(value), `${n.localName} ${name}=${value}`);
    }
  }
  const pis = nodes.filter((n) => n.nodeType === 7);
  assert.deepEqual(pis.map((p) => p.data), ['type="text/css" href="book.css"']);
  const out = serialize(doc);
  assert.doesNotMatch(out, /javascript|<script|steal\(|evil\.example|data:text\/html|svg\+xml/i);
  assert.match(out, /blob:http:\/\/x\/ok\.css/);
  assert.match(out, /@import "local\.css"/);
  assert.match(out, /href="#ch2"/);
  assert.match(out, /The form's text stays\./);
  assert.match(out, /Styled paragraph\./);
  assert.match(out, /Shadow text stays\./);
  assert.match(out, /color: green/);
  assert.doesNotMatch(out, /6a avascript|69 mport|esc\.css/);
  assert.ok(r.elements > 0 && r.attributes > 0 && r.urls > 0 && r.instructions === 1);
});

const CHAPTER = `<?xml version="1.0" encoding="utf-8"?>
<html xmlns="http://www.w3.org/1999/xhtml"><head><title>CHAPTER I</title>
<link href="0.css" rel="stylesheet" type="text/css"/><style>p { text-indent: 1em } .c { background: url(blob:http://x/bg) }</style></head>
<body class="x-ebookmaker"><div class="chapter" id="c1">
<h2><a id="chap01"/>CHAPTER I<br/><small>JONATHAN HARKER’S JOURNAL</small></h2>
<p class="nind"><i>3 May. Bistritz.</i>—Left Munich at 8:35 <span class="sc">p.m.</span>, on 1st May, arriving at <a href="notes.xhtml#n1">Vienna</a> early.</p>
<p> </p>
<blockquote><p>“Mem., get recipe for Mina.”</p></blockquote>
<ul><li>one</li><li>two</li></ul>
<img src="blob:http://x/plate" alt="A plate" style="width: 80%"/>
<table><tr><td>a cell</td></tr></table>
</div></body></html>`;

test("an ordinary chapter keeps every character of its text and every block", () => {
  const before = parseXhtml(CHAPTER);
  const after = parseXhtml(CHAPTER);
  const r = cleanDocument(after);
  assert.deepEqual(r, { elements: 0, attributes: 0, urls: 0, instructions: 0 });
  assert.equal(text(after), text(before));
  assert.equal(serialize(after), serialize(before));
  const a = blocksFromDocument(before), b = blocksFromDocument(after);
  assert.equal(b.length, a.length);
  assert.deepEqual(b.map((x) => x.raw), a.map((x) => x.raw));
});

test("tagging counts stay the same after cleaning a hostile chapter (scripts and handlers are never blocks)", () => {
  // A chapter whose blocks are ordinary but which carries scripts and handlers around them.
  const src = CHAPTER.replace("<body class=\"x-ebookmaker\">", "<body class=\"x-ebookmaker\" onload=\"x()\"><script>x()</script>")
    .replace("<p class=\"nind\">", "<p class=\"nind\" onclick=\"x()\">").replace("</div></body>", "<svg><script>x()</script></svg></div></body>");
  const raw = parseXhtml(src), clean = parseXhtml(src);
  cleanDocument(clean);
  assert.equal(blocksFromDocument(clean).length, blocksFromDocument(raw).length);
  assert.equal(blocksFromDocument(clean).length, blocksFromDocument(parseXhtml(CHAPTER)).length);
});

test("CSS: only imports from outside the book and active URLs go", () => {
  assert.equal(cleanCss('@import "https://e.x/a.css"; p{}'), " p{}");
  assert.equal(cleanCss("@import url(//e.x/a.css); p{}"), " p{}");
  assert.equal(cleanCss('@import "blob:http://h/1";'), '@import "blob:http://h/1";');
  assert.equal(cleanCss('@import "sub/a.css";'), '@import "sub/a.css";');
  assert.equal(cleanCss("a{background:url( 'javascript:x()' )}"), "a{}");
  assert.equal(cleanCss("a{background:url(blob:http://h/2)}"), "a{background:url(blob:http://h/2)}");
  assert.equal(cleanCss("a{width:expression(alert(1))}"), "a{}");
  assert.equal(cleanCss("a{-moz-binding:url(x)}"), "a{}");
  assert.equal(cleanCss("a{color:red;behavior:url(x.htc);margin:0}"), "a{color:red;margin:0}");
  assert.equal(cleanCss("p { color: red; font-style: italic }"), "p { color: red; font-style: italic }");
  assert.equal(cleanCss('p{x:url("a;b")} q{}'), 'p{x:url("a;b")} q{}');   // a ; inside a string is not a cut
});

test("CSS escapes are read as a CSS parser reads them", () => {
  assert.equal(unescapeCss(String.raw`@\69 mport`), "@import");
  assert.equal(unescapeCss(String.raw`\6a avascript:`), "javascript:");
  assert.equal(unescapeCss(String.raw`a\:b /* note */ c`), "a:b  c");
  assert.equal(cleanCss(String.raw`@\69 mport "https://evil.example/x.css"; p{color:red}`), " p{color:red}");
  assert.equal(cleanCss(String.raw`a{background:url("\6a avascript:alert(1)");color:red}`), "a{color:red}");
  assert.equal(cleanCss(String.raw`a{background:u\72l(javascript:x)}`), "a{}");
  assert.equal(cleanCss(String.raw`a{b\65 havior:url(x)}`), "a{}");
  assert.equal(cleanCss(String.raw`@im/**/port "https://e.x/a.css";`), "");
  assert.equal(cleanCss(String.raw`p::before{content:"\201C"}`), String.raw`p::before{content:"\201C"}`);   // an ordinary escape stays
});

test("active URLs and types", () => {
  for (const v of ["javascript:x", " JaVaScRiPt:x", "java\nscript:x", "vbscript:x", "data:text/html,<p>", "data:image/svg+xml,<svg>", "a.png 1x, javascript:x 2x"]) assert.ok(activeUrl(v), v);
  for (const v of ["#c2", "notes.xhtml#n1", "https://example.org/", "mailto:a@b", "blob:http://h/x", "data:image/png;base64,AA", "a.png 1x, b.png 2x", null]) assert.ok(!activeUrl(v), String(v));
  for (const t of ["text/html; charset=utf-8", "application/xml", "text/xsl", "application/javascript", "application/xhtml+xml;q=1"]) assert.ok(activeType(t), t);
  for (const t of ["application/xhtml+xml", "text/html", "image/svg+xml", "text/css", "image/png", "font/woff2"]) assert.ok(!activeType(t), t);
});

if (failed) { console.log(`${failed} failed`); process.exit(1); }
