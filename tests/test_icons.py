"""The app icon exports (site/assets/brand/export.py): served by the app, linked by every page, carried by `docs export`."""
import re
import struct
from argparse import Namespace
from pathlib import Path

import pytest

from lorekeeper import cli

REPO = Path(__file__).resolve().parents[1]
STATIC = REPO / "src/lorekeeper/web/static"
ICO = {"image/vnd.microsoft.icon", "image/x-icon"}
PNG = {"image/png"}
SVG = {"image/svg+xml"}
# Every URL a page links for an icon, with the types it may be served as. /icons/ is the docs pages' ../icons/.
SERVED = {
    "/favicon.ico": ICO,
    "/static/icons/favicon.ico": ICO,
    "/static/icons/icon-192.png": PNG,
    "/static/icons/icon-512.png": PNG,
    "/static/icons/apple-touch-icon.png": PNG,
    "/static/icons/mark.svg": SVG,
    "/static/icons/mark-small.svg": SVG,
    "/icons/favicon.ico": ICO,
    "/icons/apple-touch-icon.png": PNG,
}


@pytest.mark.parametrize("auth", [True, False])
def test_icons_are_served_with_their_types(tmp_path, auth):
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient
    from lorekeeper.web import app as web_app
    # With sign-in on and no session: the sign-in page shows the mark and the tab shows the favicon.
    app = web_app.create_app(tmp_path / "data", [], [], ollama_url="http://127.0.0.1:9",
                             allowed_hosts=("testserver",), auth=auth, log=lambda *_: None)
    c = TestClient(app)
    for url, types in SERVED.items():
        r = c.get(url)
        assert r.status_code == 200, url
        assert r.headers["content-type"].split(";")[0] in types, (url, r.headers["content-type"])
        assert r.content, url
    assert c.get("/icons/nothing.png").status_code == 404


def test_png_exports_have_their_sizes():
    for name, n in (("icon-192.png", 192), ("icon-512.png", 512), ("apple-touch-icon.png", 180)):
        head = (STATIC / "icons" / name).read_bytes()[:24]
        assert head[:8] == b"\x89PNG\r\n\x1a\n", name
        assert struct.unpack(">II", head[16:24]) == (n, n), name
    og = (REPO / "site/assets/brand/og-image.png").read_bytes()[:24]
    assert struct.unpack(">II", og[16:24]) == (1200, 630)


def test_favicon_ico_holds_16_32_48():
    data = (STATIC / "icons/favicon.ico").read_bytes()
    reserved, kind, count = struct.unpack("<HHH", data[:6])
    assert (reserved, kind) == (0, 1)
    sizes = {(data[6 + 16 * i] or 256, data[7 + 16 * i] or 256) for i in range(count)}
    assert sizes == {(16, 16), (32, 32), (48, 48)}


def pages():
    yield STATIC / "index.html", "/"
    for f in sorted((STATIC / "docs").glob("*.html")):
        yield f, "/docs/"
    yield REPO / "site/index.html", "/"


@pytest.mark.parametrize("page,base", list(pages()), ids=lambda v: getattr(v, "name", v))
def test_pages_link_icon_files_not_data_uris(page, base):
    html = page.read_text()
    links = re.findall(r'<link rel="(?:icon|apple-touch-icon)" href="([^"]+)"', html)
    assert links, page
    assert not any(h.startswith("data:") for h in links), page
    if page.parent.name == "site":
        # The landing page only works exported, where static/icons lands at icons/ beside it.
        for h in links + re.findall(r'<img class="brand-mark" src="([^"]+)"', html):
            assert h.startswith("icons/") and (STATIC / h).is_file(), h
        return
    for h in links:
        url = h if h.startswith("/") else base + h
        url = re.sub(r"/[^/]+/\.\./", "/", url)   # /docs/../icons/x -> /icons/x
        assert url in SERVED, (page.name, h)


def test_docs_export_carries_the_icons(tmp_path):
    out = tmp_path / "build"
    assert cli.cmd_docs_export(Namespace(dir=str(out), force=False)) == 0
    for name in ("favicon.ico", "icon-192.png", "icon-512.png", "apple-touch-icon.png", "mark.svg", "mark-small.svg"):
        assert (out / "icons" / name).read_bytes() == (STATIC / "icons" / name).read_bytes(), name
    assert (out / "assets/brand/og-image.png").is_file()
    # The exported docs pages' ../icons/ and the landing page's icons/ resolve inside the export.
    assert (out / "docs" / "../icons/favicon.ico").resolve().is_file()
    assert (out / "index.html").is_file() and (out / "icons/favicon.ico").is_file()
