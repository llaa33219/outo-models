/* Mirrors the OS colour scheme into data-theme for FlatPlanet's
   [data-theme="dark"] token override. Blocking script in <head> so the
   first paint already has the right theme. CSP: script-src 'self'. */
(function () {
  "use strict";
  var root = document.documentElement;
  var query = window.matchMedia ? window.matchMedia("(prefers-color-scheme: dark)") : null;
  function apply(matches) {
    root.setAttribute("data-theme", matches ? "dark" : "light");
  }
  if (!query) {
    apply(false);
    return;
  }
  apply(query.matches);
  var onChange = function (event) { apply(event.matches); };
  if (query.addEventListener) {
    query.addEventListener("change", onChange);
  } else if (query.addListener) {
    query.addListener(onChange);
  }
})();
