// The timer behind a toast that stays longer (an Undo): it runs while the toast is neither hovered nor holding focus.
// Dependency-free so Node can test it (tests/js/run_lingertimer.mjs).

/** `remove` is called after `ms` of neither hover nor focus. Call `enter`/`leave` for the pointer and `focusIn`/`focusOut`
 *  for focus; `leave(hasFocus)` and `focusOut(stillInside, hovered)` say what else still holds the toast. */
export function lingerTimer(ms, remove, { set = setTimeout, clear = clearTimeout } = {}) {
  let t = null, hover = false, focus = false;
  const stop = () => { if (t != null) { clear(t); t = null; } };
  const start = () => { stop(); t = set(remove, ms); };
  start();
  const settle = () => { if (hover || focus) stop(); else if (t == null) start(); };
  return {
    enter() { hover = true; settle(); },
    leave(hasFocus = false) { hover = false; focus = Boolean(hasFocus); settle(); },
    focusIn() { focus = true; settle(); },
    focusOut(stillInside = false, hovered = false) { focus = Boolean(stillInside); hover = Boolean(hovered); settle(); },
    stop,
    running: () => t != null,
  };
}
