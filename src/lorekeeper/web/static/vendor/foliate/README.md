# foliate-js (vendored)

The EPUB engine behind the Reader's Book view (`js/bookview.js`), loaded only when that view opens.

- Upstream: https://github.com/johnfactotum/foliate-js
- Commit: `78914aef4466eb960965702401634c2cb348e9b1` (2026-05-01)
- Licence: MIT (`LICENSE`). `vendor/zip.js` is the upstream build of zip.js 2.8.22 (BSD-3-Clause, `vendor/zip.LICENSE`).

Only the modules a reflowable EPUB needs are here: `view.js`, `paginator.js`, `epub.js`, `epubcfi.js`, `progress.js`,
`overlayer.js`, `text-walker.js`, `search.js` and `vendor/zip.js`. The files are unchanged from upstream. `view.js` imports
the PDF, MOBI, FB2, comic-book, fixed-layout and TTS modules dynamically and only for those formats, so they are left out;
opening such a file fails with an error the view reports.

`checksums.json` holds the sha256 of every file; `tests/test_vendor_foliate.py` fails when a file changes without it.
To update: clone upstream at a new commit, copy the same files over, update the commit above and run
`uv run python tests/test_vendor_foliate.py --write`.
