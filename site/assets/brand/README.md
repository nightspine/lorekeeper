# The app mark

> **Concept placeholder.** The mark in this folder is a stand-in drawn to get the plumbing right
> (issue #18). The final artwork is a design decision still to be made; replacing it is one command.

Direction: "lit and unlit". A deep blue-black ground, something lit against something still dark,
the beacon accent (`--beacon`, `#5CE1D6`) as the one glow. Readable at 16 px, striking at 512 px, on a
dark or light page and on a white README. No book clip art, no quill, no serif monogram.

## Files

- `mark.svg`: the source, a 512 by 512 tile on its own ground (rounded, `rx` 112). Drawn at 48 px and up,
  and shown in the README.
- `mark-small.svg`: the same mark drawn for 16 to 32 px (thicker strokes, no glow or gradients),
  used for those sizes of `favicon.ico` and as the header mark (22 px) in the app rail, the sign-in
  page and the landing page. Optional: without it the export uses `mark.svg` there.
- `concepts/`: the concepts drawn so far, each as `NAME.svg` and `NAME-small.svg`:
  `horizon` (the default: the line read so far lit, the orb where you are, the rest dark; the same
  idea as the rail's old inline mark), `eclipse` (one disc, part lit, part dark) and `dawn` (an orb
  half risen over a lit horizon, the ground below still dark).
- `export.py`: renders every export from the sources.
- `og-image.png`: 1200 by 630 social preview of the landing page (`og:image`), written by `export.py`.

## Exports

`export.py` writes, from `mark.svg` and `mark-small.svg`:

| File | Size | Where it is used |
| --- | --- | --- |
| `src/lorekeeper/web/static/icons/favicon.ico` | 16, 32, 48 | every page's `<link rel="icon">`, and `/favicon.ico` |
| `src/lorekeeper/web/static/icons/icon-192.png` | 192 | web app manifest, app page icon |
| `src/lorekeeper/web/static/icons/icon-512.png` | 512 | web app manifest |
| `src/lorekeeper/web/static/icons/apple-touch-icon.png` | 180, full bleed | Add to Home Screen (iOS rounds it) |
| `src/lorekeeper/web/static/icons/mark-small.svg` | vector | `img.brand-mark` in the app and on the landing page |
| `src/lorekeeper/web/static/icons/mark.svg` | vector | a copy of the source, for anything shown larger |
| `site/assets/brand/og-image.png` | 1200 by 630 | the landing page's social preview |

The app serves `static/icons/` at `/static/icons/` and at `/icons/` (for the docs pages, which link
`../icons/`), and `lorekeeper docs export` copies it to `icons/` beside the landing page. The Docker
image and the wheel carry it because it lives in the package.

## Regenerate

```sh
uv run --no-project --with playwright --with pillow python site/assets/brand/export.py
```

Playwright's Chromium draws the SVGs (so gradients and clip paths render as a browser renders them)
and Pillow packs the `.ico`. Neither is a dependency of the package. If Chromium is missing, run
`uv run --no-project --with playwright playwright install chromium` once.

To put in new artwork: replace `mark.svg` (and `mark-small.svg`, or delete it), keep the tile's outer
ground colour or change `GROUND` in `export.py` (it fills the corners of the full-bleed exports), run
the command, and commit the sources and the exports together.

To try a concept everywhere first: `... export.py --from concepts/eclipse`. To compare all of them at
16, 32, 64 and 180 px on dark and white: `... export.py --sheet /tmp/sheet.png` (the sheet is not
committed).
