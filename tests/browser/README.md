# Browser sweeps

`sweep_position.mjs` opens the Reader at 50% with a slow Book Orbit stub (3%) and every interaction that could send a position
before the answer; it fails if any request goes past 3%. Run it against a local server on a library with a series book, its EPUB
and an unfinished earlier book: `node tests/browser/sweep_position.mjs` (see the header for `LK`, `KEY`, `PW`). It needs Playwright
and is not part of CI.

`readbar_layout.mjs` opens the Read tab (scroll view and Book view, both themes) at widths from 320 to 2560px and fails if the progress line breaks: text wrapped or squeezed, an item outside the pill, two items overlapping, the pill off-centre, a page scrolling sideways, a button under 40px (44px on a phone), low contrast or no focus ring. Run it against a local server holding a book with an index and its EPUB (`node tests/browser/readbar_layout.mjs`, `LK`, `KEY`, `PW`, `CHROME`, `WIDTHS`, `LK_SHOTS` in its header). Not part of CI.
