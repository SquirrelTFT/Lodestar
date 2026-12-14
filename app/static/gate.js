/* The intro plays once each time the app opens. It is skipped on a reload, with ?splash=0, and for people who ask for
   less motion. ?splash=1 plays it regardless (the desktop window opens with it, and the footer link replays it).
   Either flag is removed from the address again so a reload behaves normally. */
(function () {
  try {
    var force = /[?&]splash=1(&|$)/.test(location.search);
    var skip = !force && (/[?&]splash=0(&|$)/.test(location.search)
      || matchMedia("(prefers-reduced-motion: reduce)").matches
      || sessionStorage.getItem("lodestar.splash") === "1");
    if (skip) document.documentElement.className += " no-splash";
    if (/[?&]splash=/.test(location.search)) {
      var rest = location.search.replace(/([?&])splash=[^&]*(&|$)/, function (m, lead, tail) { return tail ? lead : ""; });
      history.replaceState(null, "", location.pathname + (rest === "?" ? "" : rest) + location.hash);
    }
  } catch (e) { /* storage blocked: play it */ }
})();
