/* Retro-Pocket — pick light or dark before the page first paints.
   In the app, the window opens the page as index.html#app=1, with &theme=light or dark when you have
   picked one; opened on its own, the page keeps the choice in localStorage under "rp-theme". With no
   choice, follow the system.
   In the app, this also sets the page's security policy before anything else loads: its own files
   only, no inline scripts, nothing from the internet. (eval is allowed for the app's bridge, which
   builds its functions with it.) */
(function () {
  var pref = null;
  var app = false;
  try {
    var params = new URLSearchParams(location.hash.slice(1));
    app = location.protocol === "file:" && params.get("app") === "1";
    pref = app ? params.get("theme") : localStorage.getItem("rp-theme");
  } catch (e) { pref = null; }
  if (app) {
    var csp = document.createElement("meta");
    csp.httpEquiv = "Content-Security-Policy";
    csp.content = "default-src 'none'; script-src file: 'unsafe-eval'; style-src file: 'unsafe-inline'; " +
      "img-src file: data:; font-src file:; connect-src 'none'; media-src 'none'; object-src 'none'; " +
      "frame-src 'none'; base-uri 'none'; form-action 'none'";
    document.head.appendChild(csp);
  }
  var dark = pref === "dark" || (pref !== "light" && window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches);
  document.documentElement.setAttribute("data-theme", dark ? "dark" : "light");
})();
