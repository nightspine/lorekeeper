"""Render every icon export from the brand mark's source SVGs, in one command.

    uv run --no-project --with playwright --with pillow python site/assets/brand/export.py

Sources (this folder):
  mark.svg         the mark as a 512 by 512 tile on its own ground; used from 48 pixels up and in page headers
  mark-small.svg   the same mark drawn for 16 and 32 pixels (thicker strokes, no glow)

Writes:
  src/lorekeeper/web/static/icons/  favicon.ico (16, 32, 48), icon-192.png, icon-512.png,
                                    apple-touch-icon.png (180, full bleed: iOS rounds the corners itself),
                                    mark.svg and mark-small.svg (copies of the sources; page headers show the small one)
  site/assets/brand/og-image.png    1200 by 630, the social preview of the landing page

--from DIR/NAME renders another pair instead (NAME.svg and NAME-small.svg), e.g. --from concepts/eclipse, to try a
concept everywhere before copying it over mark.svg. --sheet PATH also writes a contact sheet of every concept in
concepts/ at 16, 32, 64 and 180 pixels on a dark and a white ground. Nothing here is a runtime dependency of the package:
Playwright's Chromium draws the SVGs (gradients and all), Pillow packs the .ico.
"""
import argparse
import asyncio
import base64
import io
from pathlib import Path

from PIL import Image
from playwright.async_api import async_playwright

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
ICONS = REPO / "src/lorekeeper/web/static/icons"
FONT = REPO / "src/lorekeeper/web/static/fonts/manrope-latin.woff2"
GROUND = "#070A10"   # the tile's outer ground colour: fills the corners of the full-bleed exports


def data_url(svg: str) -> str:
    return "data:image/svg+xml;base64," + base64.b64encode(svg.encode()).decode()


async def render(page, svg: str, n: int, bleed: bool = False) -> Image.Image:
    """The SVG drawn at n by n pixels; transparent outside the tile unless bleed fills the corners with the ground."""
    bg = GROUND if bleed else "transparent"
    await page.set_viewport_size({"width": n, "height": n})
    await page.set_content(f"<body style='margin:0;background:{bg}'>"
                           f"<img src='{data_url(svg)}' width='{n}' height='{n}' style='display:block'></body>")
    await page.wait_for_function("document.images[0].complete")
    png = await page.screenshot(omit_background=not bleed)
    return Image.open(io.BytesIO(png)).convert("RGBA")


OG = """<!doctype html><html><head><style>
@font-face {{ font-family: Manrope; src: url(data:font/woff2;base64,{font}) format('woff2'); font-weight: 200 800; }}
body {{ margin: 0; width: 1200px; height: 630px; overflow: hidden; font-family: Manrope, sans-serif;
  background: radial-gradient(ellipse at 30% 40%, #121B2A, {ground} 70%); color: #E7EAEF; }}
.row {{ display: flex; align-items: center; gap: 64px; height: 100%; padding: 0 110px; box-sizing: border-box; }}
img {{ width: 260px; height: 260px; flex: none; }}
h1 {{ font-size: 92px; font-weight: 700; letter-spacing: -.02em; margin: 0 0 18px; }}
p {{ font-size: 34px; color: #A9B1BD; margin: 0; line-height: 1.3; max-width: 640px; }}
</style></head><body><div class="row"><img src="{mark}"><div><h1>Lorekeeper</h1>
<p>A book companion that cannot spoil you.</p></div></div></body></html>"""


async def sheet(page, out: Path) -> None:
    """Every concept in concepts/ at four sizes, on dark and on white: for judging, not shipped."""
    names = sorted(p.stem for p in (HERE / "concepts").glob("*.svg") if not p.stem.endswith("-small"))
    rows = []
    for name in names:
        big = (HERE / "concepts" / f"{name}.svg").read_text()
        small_p = HERE / "concepts" / f"{name}-small.svg"
        small = small_p.read_text() if small_p.exists() else big
        cells = "".join(f"<img src='{data_url(small if n <= 32 else big)}' width='{n}' height='{n}'>" for n in (16, 32, 64, 180))
        rows.append(f"<tr><th>{name}</th><td class='dark'>{cells}</td><td class='light'>{cells}</td></tr>")
    html = ("<style>body{margin:0;font:600 18px sans-serif}td{padding:24px}td img{margin:0 18px;vertical-align:middle}"
            ".dark{background:#0C0E12}.light{background:#fff}th{padding:0 24px;text-align:left}</style>"
            f"<table cellspacing=0>{''.join(rows)}</table>")
    await page.set_viewport_size({"width": 1400, "height": 260 * len(names)})
    await page.set_content(html)
    await page.wait_for_function("[...document.images].every(i => i.complete)")
    await page.screenshot(path=str(out), full_page=True)
    print(f"sheet: {out}")


async def main(src: Path, sheet_out: Path | None) -> None:
    big = src.with_suffix(".svg").read_text()
    small_p = src.parent / f"{src.name}-small.svg"
    small = small_p.read_text() if small_p.exists() else big
    ICONS.mkdir(parents=True, exist_ok=True)
    async with async_playwright() as p:
        browser = await p.chromium.launch()
        page = await browser.new_page()
        # favicon.ico: one bitmap per size, the small drawing below 48 pixels.
        frames = [await render(page, small, 16), await render(page, small, 32), await render(page, big, 48)]
        frames[-1].save(ICONS / "favicon.ico", format="ICO", sizes=[(16, 16), (32, 32), (48, 48)], append_images=frames[:-1])
        for n, name, bleed in ((192, "icon-192.png", False), (512, "icon-512.png", False), (180, "apple-touch-icon.png", True)):
            img = await render(page, big, n, bleed=bleed)
            (img.convert("RGB") if bleed else img).save(ICONS / name, optimize=True)
        (ICONS / "mark.svg").write_text(big)
        (ICONS / "mark-small.svg").write_text(small)
        await page.set_viewport_size({"width": 1200, "height": 630})
        await page.set_content(OG.format(font=base64.b64encode(FONT.read_bytes()).decode(), ground=GROUND, mark=data_url(big)))
        await page.evaluate("document.fonts.ready")
        await page.wait_for_function("document.images[0].complete")
        await page.screenshot(path=str(HERE / "og-image.png"))
        if sheet_out:
            await sheet(page, sheet_out)
        await browser.close()
    for f in ("favicon.ico", "icon-192.png", "icon-512.png", "apple-touch-icon.png", "mark.svg", "mark-small.svg"):
        print(f"wrote {(ICONS / f).relative_to(REPO)}")
    print(f"wrote {(HERE / 'og-image.png').relative_to(REPO)}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--from", dest="src", default="mark", help="source pair, relative to this folder, without .svg (default: mark)")
    ap.add_argument("--sheet", type=Path, help="also write a contact sheet of the concepts here")
    a = ap.parse_args()
    asyncio.run(main(HERE / a.src, a.sheet))
