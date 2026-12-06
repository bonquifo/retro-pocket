/* Retro-Pocket — pick light or dark before the page first paints.
   In the app, the saved choice comes with the page (the #rp-boot data); opened on its own,
   the page keeps it in localStorage under "rp-theme". With no choice, follow the system. */
(function () {
  var pref = null;
  try {
    var boot = JSON.parse(document.getElementById("rp-boot").textContent || "{}");
    if (boot && boot.token) pref = boot.theme || null;
    else pref = localStorage.getItem("rp-theme");
  } catch (e) { pref = null; }
  var dark = pref === "dark" || (pref !== "light" && window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches);
  document.documentElement.setAttribute("data-theme", dark ? "dark" : "light");
})();
