/* Phone menu: open beside the page on wide screens, folded on a phone. The theme is set by the docs' theme script. */
(function () {
  function menu() {
    var d = document.querySelector(".docs-menu");
    if (!d || !window.matchMedia) return;
    var phone = matchMedia("(max-width: 900px)");
    var set = function () { d.open = !phone.matches; };
    set();
    if (phone.addEventListener) phone.addEventListener("change", set);
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", menu); else menu();
})();
