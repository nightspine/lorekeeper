"""The KOReader plugin cannot run here, so these tests pin what can be checked without a device:
Lua syntax, the plugin metadata, and that every route and query parameter the plugin uses exists
in the server's protocol (src/lorekeeper/web/protocol.py)."""

import re
import shutil
import subprocess

import pytest

from .conftest import ROOT

PLUGIN = ROOT / "clients/koreader/lorekeeper.koplugin"
PROTOCOL = ROOT / "src/lorekeeper/web/protocol.py"
LUA_FILES = sorted(PLUGIN.glob("*.lua"))
LUA = shutil.which("lua") or shutil.which("luajit")
LUAC = shutil.which("luac")


def code_only(src: str) -> str:
    """Lua source without comments (block and line). Strings are kept."""
    src = re.sub(r"--\[(=*)\[.*?\]\1\]", "", src, flags=re.S)
    return re.sub(r"--[^\n]*", "", src)


def test_plugin_files_exist():
    names = {p.name for p in LUA_FILES}
    assert {"_meta.lua", "main.lua"} <= names


@pytest.mark.skipif(LUAC is None and LUA is None, reason="no Lua binary on PATH")
@pytest.mark.parametrize("path", LUA_FILES, ids=lambda p: p.name)
def test_lua_syntax(path):
    cmd = [LUAC, "-p", str(path)] if LUAC else [LUA, "-e", f"assert(loadfile({str(path)!r}))"]
    r = subprocess.run(cmd, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


@pytest.mark.parametrize("path", LUA_FILES, ids=lambda p: p.name)
def test_lua_51_only(path):
    """KOReader runs LuaJIT (Lua 5.1). A newer luac accepts more than the device does."""
    code = code_only(path.read_text())
    for bad in (r"\bgoto\b", r"::\w+::", r"<const>", r"<close>", r"\butf8\.", r"\btable\.pack\b",
                r"\btable\.unpack\b", r"\bmath\.tointeger\b", r"\bstring\.pack\b"):
        assert not re.search(bad, code), f"{path.name}: {bad} is not Lua 5.1"


def test_meta_fields():
    src = (PLUGIN / "_meta.lua").read_text()
    assert re.search(r'name\s*=\s*"lorekeeper"', src)
    assert re.search(r"fullname\s*=\s*_\(", src)
    assert re.search(r"description\s*=\s*_\(", src)
    assert src.lstrip().startswith("local _ = require(\"gettext\")")
    assert re.search(r"return\s*\{", src)


# ---- the plugin against the server's protocol ------------------------------------------------

def server_routes() -> dict[str, set[str]]:
    """Route path -> query parameter names the server accepts there."""
    src = PROTOCOL.read_text()
    pos = re.search(r"class Position:.*?\) -> None:", src, re.S).group(0)
    position = set(re.findall(r"^\s+(\w+): Annotated\[", pos, re.M))
    lookup_sig = re.search(r"def lookup\((.*?)\n    \):", src, re.S).group(1)
    lookup = set(re.findall(r"^\s+(\w+): Annotated\[", lookup_sig, re.M))
    routes = {m: set() for m in re.findall(r'@router\.get\("([^"]+)"', src)}
    routes["/v0/lookup"] = lookup
    routes["/v0/indexes/{id}/view"] = position
    routes["/v0/indexes/{id}/entities"] = position | {"name"}
    return routes


def plugin_routes() -> dict[str, set[str]]:
    """Route path (with %s as {id}) -> query parameter names the plugin sends there."""
    src = code_only((PLUGIN / "lorekeeper_client.lua").read_text())
    templates = dict(re.findall(r'local (ROUTE_\w+)\s*=\s*"([^"]+)"', src))
    used: dict[str, set[str]] = {t.replace("%s", "{id}"): set() for t in templates.values()}
    for const, body in re.findall(r"(ROUTE_\w+)[^\n]*?qs\(\{(.*?)\}\)", src, re.S):
        names = re.findall(r'\{\s*"(\w+)"\s*,', body)
        used[templates[const].replace("%s", "{id}")] |= set(names)
    return used


def test_every_plugin_route_exists_on_the_server():
    server = server_routes()
    plugin = plugin_routes()
    assert plugin, "no routes found in the client"
    for route in plugin:
        assert route in server, f"plugin calls {route}, which the server does not serve"


def test_every_plugin_query_parameter_exists_on_the_server():
    server = server_routes()
    for route, params in plugin_routes().items():
        assert params <= server[route], f"{route}: server has no parameter {params - server[route]}"


def test_routes_are_only_defined_in_the_client():
    for path in LUA_FILES:
        if path.name == "lorekeeper_client.lua":
            continue
        assert not re.search(r"/v0|\.well-known", code_only(path.read_text())), \
            f"{path.name} builds a server path; routes belong in lorekeeper_client.lua"


def test_plugin_uses_the_documented_actions():
    used = plugin_routes()
    assert used["/v0/lookup"] >= {"fileHash"}
    assert used["/v0/indexes/{id}/view"] >= {"xpointer", "fileHash"}
    assert used["/v0/indexes/{id}/entities"] >= {"name", "xpointer", "fileHash"}


def test_only_xpointer_locators_are_sent():
    """SPEC 3.7: positions never come from percentages or page numbers. Only an XPointer goes out."""
    sent = set().union(*plugin_routes().values())
    assert not sent & {"progress", "spine", "word", "block", "cfi", "anchor", "percentage"}
    for path in LUA_FILES:
        code = code_only(path.read_text())
        assert not re.search(r"percent|progress|getPageCount|getCurrentPage|getLastPercent", code, re.I), \
            f"{path.name} mentions a percentage, progress or page number"


def test_views_are_not_cached():
    """Only capabilities, file hashes and the matched index are kept; never a view or entity answer."""
    main = code_only((PLUGIN / "main.lua").read_text())
    assert not re.search(r"self\.(view|views|cache|last_view)\b", main)
    assert not re.search(r'saveSetting\("(view|entities|story|cast)', main)


# ---- the pure helpers, when a Lua interpreter exists ----------------------------------------

@pytest.mark.skipif(LUA is None, reason="no Lua interpreter on PATH")
def test_format_helpers_run():
    script = r'''
package.path = ARGV_DIR .. "/?.lua;" .. package.path
local f = require("lorekeeper_format")
assert(f.clean_selection('  \226\128\156Holmes,\226\128\157 ') == "Holmes")
assert(f.clean_selection("") == nil)
assert(f.clean_selection(string.rep("a", 200)) == nil)
assert(f.without_possessive("Holmes's") == "Holmes")
assert(f.without_possessive("Holmes\226\128\153s") == "Holmes")
assert(f.without_possessive("Holmes") == nil)
local isbns = f.parse_isbns("urn:uuid:abc\nurn:isbn:978-0-14-043786-9\nisbn:0141439513\n12345")
assert(#isbns == 2 and isbns[1] == "9780140437869" and isbns[2] == "0141439513", table.concat(isbns, ","))
assert(#f.truncate(string.rep("\195\169", 100), 11) <= 14)
local names = { a = "Gabriel de Leon", b = "Forever King" }
assert(f.relation_sentence({ src = "a", dst = "b", label = "killed" }, names) == "Gabriel de Leon killed Forever King")
assert(f.relation_sentence({ src = "a", dst = "zzz", label = "killed" }, names) == nil)
local text = f.entity({ id = "a", name = "Gabriel de Leon", type = "person", aliases = {},
    profile = { id = "p", text = "A silversaint." },
    facets = { { id = "p", text = "A silversaint.", basis = "stated" }, { id = "f", text = "Wields a sword", basis = "inferred" } },
    relations = { { src = "a", dst = "b", label = "killed" } } }, names)
assert(text:find("A silversaint.", 1, true) and text:find("Wields a sword (inferred)", 1, true))
assert(text:find("Gabriel de Leon killed Forever King", 1, true))
local view = { entities = { { id = "a", name = "A", type = "person", facets = {} }, { id = "t", name = "T", type = "place", facets = {} } },
    recap = { id = "r", text = "It began.", book = false }, chapters = {} }
assert(f.character_count(view) == 1)
assert(f.story(view):find("Characters known so far: 1", 1, true))
assert(f.nothing_known("X"):find("Nothing known about", 1, true))
print("ok")
'''
    r = subprocess.run([LUA, "-e", f"ARGV_DIR={str(PLUGIN)!r}\n" + script], capture_output=True, text=True)
    assert r.returncode == 0 and "ok" in r.stdout, r.stdout + r.stderr


# ---- earlier books of a series (SPEC 7.1: none finished until the reader says so) -------------

def test_view_and_entities_send_finished():
    used = plugin_routes()
    assert "finished" in used["/v0/indexes/{id}/view"]
    assert "finished" in used["/v0/indexes/{id}/entities"]
    assert "/v0/series/{id}" in used, "the plugin reads book titles from the series manifest"


def test_every_view_and_entity_call_passes_finished():
    """main.lua never asks for a view or entities without the reader's `finished` answer."""
    main = code_only((PLUGIN / "main.lua").read_text())
    calls = re.findall(r":(view|entities)\(([^()]*)\)", main)
    assert calls
    for name, args in calls:
        assert args.split(",")[-1].strip() == "finished", f":{name}({args}) does not pass finished"


def test_format_module_stays_pure():
    code = code_only((PLUGIN / "lorekeeper_format.lua").read_text())
    assert not re.search(r"\brequire\s*\(", code)


@pytest.mark.skipif(LUA is None, reason="no Lua interpreter on PATH")
def test_earlier_book_helpers_run():
    script = r'''
package.path = ARGV_DIR .. "/?.lua;" .. package.path
local f = require("lorekeeper_format")
local m = { books = { { key = "a", title = "A Study in Scarlet" }, { key = "b", title = "The Sign of the Four" },
                      { key = "c" } },
            orders = { publication = { "a", "b", "c" }, chrono = { "c", "a", "b" } }, defaultOrder = "publication" }
local e = f.earlier_books(m, "c")
assert(#e == 2 and e[1].key == "a" and e[1].title == "A Study in Scarlet" and e[2].key == "b")
assert(#f.earlier_books(m, "a") == 0)
assert(#f.earlier_books(m, "zzz") == 0)          -- not in the order: nothing before it
m.defaultOrder = "chrono"
e = f.earlier_books(m, "a")
assert(#e == 1 and e[1].key == "c" and e[1].title == "c")   -- no title: the key
assert(#f.earlier_books(nil, "a") == 0 and #f.earlier_books({}, "a") == 0)
assert(#f.earlier_books({ orders = { x = "no" }, defaultOrder = "x" }, "a") == 0)
assert(f.series_key("sherlock-holmes", "sign-of-four") == "sherlock-holmes/sign-of-four")
assert(f.finished_param(nil) == "")
assert(f.finished_param({ books = {} }) == "")
assert(f.finished_param({ books = { { key = "a", read = false }, { key = "b", read = true },
                                    { key = "c", read = true }, { key = "x,y", read = true } } }) == "b,c")
print("ok")
'''
    r = subprocess.run([LUA, "-e", f"ARGV_DIR={str(PLUGIN)!r}\n" + script], capture_output=True, text=True)
    assert r.returncode == 0 and "ok" in r.stdout, r.stdout + r.stderr


# main.lua with every KOReader module stubbed: the network is a table of canned answers keyed by
# path, ConfirmBox answers come from ANSWERS in order, and every requested URL is printed.
STUBS = r'''
unpack = unpack or table.unpack   -- LuaJIT (KOReader) has the global; Lua 5.4 here does not
package.path = ARGV_DIR .. "/?.lua;" .. package.path
local shown, urls, settings_store = {}, {}, {}
local answers = ANSWERS
local function stub(name, value) package.preload[name] = function() return value end end
-- HOLD keeps questions on screen (in BOXES) instead of answering them; DEFER keeps scheduled work
-- (the network calls) in PENDING until the test runs it with run_next().
HOLD, DEFER, BOXES, PENDING = false, false, {}, {}
local function run_next() local fn = table.remove(PENDING, 1); if fn then fn() end return fn ~= nil end
local UIManager = { show = function(_s, w) shown[#shown + 1] = w; if w.on_show then w:on_show() end end,
    close = function(_s, w) if w and w.is_question then print("CLOSED " .. w.text:match("^[^\n]*")) end end,
    forceRePaint = function() end,
    scheduleIn = function(_s, _t, fn) if DEFER then PENDING[#PENDING + 1] = fn else fn() end end }
stub("ui/uimanager", UIManager)
stub("ui/widget/confirmbox", { new = function(_s, o)
    o.is_question = true
    o.on_show = function(self)
        print("ASKED " .. self.text:match("^[^\n]*"))
        if HOLD then BOXES[#BOXES + 1] = self; return end
        local a = table.remove(answers, 1)
        if a == "yes" then self.ok_callback() else self.cancel_callback() end
    end
    return o end })
stub("ui/widget/buttondialog", { new = function(_s, o) return o end })
stub("ui/widget/infomessage", { new = function(_s, o) print("INFO " .. o.text); return o end })
stub("ui/widget/inputdialog", { new = function(_s, o) return o end })
stub("ui/widget/textviewer", { new = function(_s, o) print("VIEWER " .. o.title); return o end })
stub("ui/network/manager", { isConnected = function() return true end, runWhenConnected = function(_s, fn) fn() end })
stub("ui/widget/container/widgetcontainer", { extend = function(_s, o) return o end })
stub("datastorage", { getSettingsDir = function() return "/x" end })
stub("luasettings", { open = function() return {
    readSetting = function(_s, k, d) if settings_store[k] == nil then settings_store[k] = d end return settings_store[k] end,
    saveSetting = function(_s, k, v) settings_store[k] = v end, flush = function() end } end })
stub("libs/libkoreader-lfs", { attributes = function() return { size = 1, modification = 1 } end })
stub("logger", { dbg = function() end, warn = function(...) print("WARN", ...) end })
stub("gettext", function(s) return s end)
stub("ffi/util", { template = function(s, a) return (s:gsub("%%1", a)) end })
stub("ffi/sha2", { sha256 = function() return string.rep("a", 64) end })
stub("ltn12", { sink = { table = function(t) return t end } })
stub("socket", {})
stub("socketutil", { set_timeout = function() end, reset_timeout = function() end })
stub("json", { decode = function(s) return ROUTES_JSON[s] end })
stub("socket.http", { request = function(req)
    urls[#urls + 1] = req.url
    print("GET " .. req.url)
    local path = req.url:gsub("^http://srv", ""):gsub("%?.*$", "")
    local body = ROUTES[path]
    if not body then return 1, 404, {}, "404" end
    req.sink[#req.sink + 1] = body
    return 1, 200, {}, "200"
end })
local Plugin = require("main")
local doc = { file = "/books/sign.epub", getXPointer = function() return "/body/DocFragment[3]/body/p[2]" end }
local p = setmetatable({ ui = { document = doc, rolling = {}, menu = { registerToMainMenu = function() end } } },
    { __index = Plugin })
p.settings = nil
p:init()
settings_store.server = "http://srv"
p.hashes[doc.file] = { size = 1, mtime = 1, hash = string.rep("a", 64) }
'''

ROUTES_LUA = r'''
ROUTES = {
  ["/.well-known/lorekeeper"] = "disc", ["/v0/lookup"] = "lookup", ["/v0/series/holmes"] = "series",
  ["/v0/indexes/sign/view"] = "view", ["/v0/indexes/sign/entities"] = "ents",
}
ROUTES_JSON = {
  disc = { lorekeeper = "0.1", capabilities = { "lookup", "view", "view-cfi", "entities", "series" } },
  lookup = { results = { { id = "sign", title = "The Sign of the Four", match = "file",
                           series = { id = SERIES_ID, book = "sign" } } } },
  series = { books = { { key = "scarlet", title = "A Study in Scarlet" }, { key = "valley", title = "The Valley of Fear" },
                       { key = "sign", title = "The Sign of the Four" } },
             orders = { pub = { "scarlet", "valley", "sign" } }, defaultOrder = "pub" },
  view = { entities = {}, chapters = {} }, ents = { entities = {} },
}
'''


def run_plugin(answers: list[str], body: str, series_id: str = "holmes") -> str:
    head = f"ARGV_DIR={str(PLUGIN)!r}\nANSWERS={{{', '.join(repr(a) for a in answers)}}}\nSERIES_ID={series_id!r}\n"
    r = subprocess.run([LUA, "-e", head + ROUTES_LUA + STUBS + body], capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr
    return r.stdout


def gets(out: str, path: str) -> list[str]:
    return [l[4:] for l in out.splitlines() if l.startswith("GET ") and path in l]


@pytest.mark.skipif(LUA is None, reason="no Lua interpreter on PATH")
def test_plugin_asks_once_per_earlier_book_and_sends_the_answers():
    out = run_plugin(["no", "yes"], r'''
p:storySoFar()
p:storySoFar()                                  -- asked once: no question the second time
p:whoIsThis("Holmes", "/body/DocFragment[3]/body/p[2]/text().0")
p.book = nil                                    -- "Look up this book again" keeps the answers
p:storySoFar()
''')
    asked = [l for l in out.splitlines() if l.startswith("ASKED ")]
    assert asked == ["ASKED Have you read A Study in Scarlet?", "ASKED Have you read The Valley of Fear?"]
    assert len(gets(out, "/v0/series/holmes")) == 1
    views, ents = gets(out, "/v0/indexes/sign/view"), gets(out, "/v0/indexes/sign/entities")
    assert len(views) == 3 and len(ents) == 1
    for url in views + ents:
        assert url.endswith("&finished=valley"), url


@pytest.mark.skipif(LUA is None, reason="no Lua interpreter on PATH")
def test_plugin_sends_an_empty_finished_until_answered_yes():
    out = run_plugin(["no", "no"], "p:storySoFar()\n")
    (view,) = gets(out, "/v0/indexes/sign/view")
    assert view.endswith("&finished="), view


@pytest.mark.skipif(LUA is None, reason="no Lua interpreter on PATH")
def test_plugin_sends_no_finished_outside_a_series():
    out = run_plugin([], r'''
ROUTES_JSON.lookup.results[1].series = nil
p:storySoFar()
''')
    assert not [l for l in out.splitlines() if l.startswith("ASKED ")]
    assert not gets(out, "/v0/series/")
    (view,) = gets(out, "/v0/indexes/sign/view")
    assert "finished" not in view


@pytest.mark.skipif(LUA is None, reason="no Lua interpreter on PATH")
def test_plugin_without_the_manifest_reveals_nothing_and_asks_later():
    out = run_plugin(["yes", "no"], r'''
local saved = ROUTES["/v0/series/holmes"]
ROUTES["/v0/series/holmes"] = nil
p:storySoFar()                                  -- manifest missing: nothing finished, nothing stored
ROUTES["/v0/series/holmes"] = saved
p:storySoFar()                                  -- asked now
''')
    views = gets(out, "/v0/indexes/sign/view")
    assert views[0].endswith("&finished=") and views[1].endswith("&finished=scarlet")
    assert len([l for l in out.splitlines() if l.startswith("ASKED ")]) == 2


@pytest.mark.skipif(LUA is None, reason="no Lua interpreter on PATH")
def test_plugin_menu_changes_the_answers():
    out = run_plugin(["no", "no"], r'''
p:storySoFar()
local dialog
UIManager.show = function(_s, w) dialog = w end
p:chooseEarlierBooks()
assert(dialog and #dialog.buttons == 3, "two books and Close")
dialog.buttons[1][1].callback()                 -- tick A Study in Scarlet
UIManager.show = function(_s, w) end
p:storySoFar()
''')
    views = gets(out, "/v0/indexes/sign/view")
    assert views[0].endswith("&finished=") and views[-1].endswith("&finished=scarlet")


@pytest.mark.skipif(LUA is None, reason="no Lua interpreter on PATH")
def test_plugin_asks_when_the_book_opens():
    out = run_plugin(["yes", "yes"], r'''
p:onReaderReady()                               -- the quiet lookup on open asks the questions
p:storySoFar()                                  -- already answered: no question here
''')
    assert len([l for l in out.splitlines() if l.startswith("ASKED ")]) == 2
    (view,) = gets(out, "/v0/indexes/sign/view")
    assert view.endswith("&finished=scarlet%2Cvalley"), view


def lines(out: str) -> list[str]:
    return [l for l in out.splitlines() if l.startswith(("ASKED ", "GET ", "MARK ", "CLOSED "))]


@pytest.mark.skipif(LUA is None, reason="no Lua interpreter on PATH")
def test_a_view_asked_for_during_the_questions_waits_for_them():
    out = run_plugin([], r'''
HOLD = true
p:storySoFar()                                  -- the first question stays on screen
p:storySoFar()                                  -- asked again while it is up: must wait
p:whoIsThis("Holmes", "/body/DocFragment[3]/body/p[2]/text().0")
print("MARK answering")
BOXES[1].ok_callback()                          -- yes, A Study in Scarlet
BOXES[2].cancel_callback()                      -- no, The Valley of Fear
''')
    seq = lines(out)
    mark = seq.index("MARK answering")
    assert not [l for l in seq[:mark] if "/v0/indexes/" in l], "a view went out under the questions"
    views, ents = gets(out, "/v0/indexes/sign/view"), gets(out, "/v0/indexes/sign/entities")
    assert len(views) == 2 and len(ents) == 1
    for url in views + ents:
        assert url.endswith("&finished=scarlet"), url
    assert len(gets(out, "/v0/series/holmes")) == 1


@pytest.mark.skipif(LUA is None, reason="no Lua interpreter on PATH")
def test_a_manifest_that_arrives_after_the_book_closed_is_dropped():
    out = run_plugin([], r'''
DEFER = true
p:storySoFar()
run_next()                                      -- discovery and lookup
p:onCloseDocument()                             -- closed while the series manifest is on its way
p.ui.document = { file = "/books/scarlet.epub", getXPointer = function() return "/body/p[1]" end }
while run_next() do end                         -- the manifest arrives now
for k in pairs(settings_store.finished_books) do print("STORED " .. k) end
''')
    assert gets(out, "/v0/series/holmes"), "the manifest was fetched"
    assert not [l for l in out.splitlines() if l.startswith(("ASKED ", "STORED ", "VIEWER "))], out
    assert not gets(out, "/v0/indexes/")


@pytest.mark.skipif(LUA is None, reason="no Lua interpreter on PATH")
def test_an_answer_after_the_book_closed_is_dropped():
    out = run_plugin([], r'''
HOLD = true
p:storySoFar()                                  -- "Have you read A Study in Scarlet?" is up
p:onCloseDocument()                             -- the question is closed with the book
BOXES[1].ok_callback()                          -- a late tap on it changes nothing
for _i, b in ipairs(settings_store.finished_books["holmes/sign"].books) do
    print("MARK " .. b.key .. "=" .. tostring(b.read))
end
''')
    seq = lines(out)
    assert "CLOSED Have you read A Study in Scarlet?" in seq
    assert [l for l in seq if l.startswith("ASKED ")] == ["ASKED Have you read A Study in Scarlet?"]
    assert "MARK scarlet=false" in seq and "MARK valley=false" in seq
    assert not gets(out, "/v0/indexes/")
    assert "VIEWER" not in out


@pytest.mark.skipif(LUA is None, reason="no Lua interpreter on PATH")
def test_a_view_that_arrives_after_the_book_closed_is_not_shown():
    out = run_plugin(["no", "no"], r'''
p:storySoFar()                                  -- answered; the view is shown
DEFER = true
p:storySoFar()
p:onCloseDocument()
while run_next() do end                         -- the second view arrives after the close
''')
    assert out.count("VIEWER Story so far") == 1
