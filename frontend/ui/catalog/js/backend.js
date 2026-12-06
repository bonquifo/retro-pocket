/* Retro-Pocket — the page's link to the app.
   In the desktop app, Retro Pocket shows this page inside its own window (webui.py): the window opens
   this folder's index.html straight from the app's files, as index.html#app=1 (and &theme=light or dark
   when one was picked). There is no web server and no network: the page asks the app for what it
   knows at start (the library, the version, the theme), and for everything after that, through the
   window's bridge to the app, window.pywebview.api.get and .post, which answer {data} or {error, status}.
   Opened on its own (a browser, the design tool), the page runs as the mockup on its sample library.
   Exposes window.RPApp: { app, boot, get(name, query), post(name, body), start(fn) }. */
(function () {
  "use strict";
  let params;
  try { params = new URLSearchParams(location.hash.slice(1)); } catch (e) { params = new URLSearchParams(""); }
  const app = location.protocol === "file:" && params.get("app") === "1";

  /* The bridge is there once the page has loaded */
  const bridge = !app ? null : new Promise(function (resolve) {
    function api() { return window.pywebview && window.pywebview.api; }
    function check() {
      const a = api();
      if (a && typeof a.get === "function" && typeof a.post === "function") { resolve(a); return true; }
      return false;
    }
    if (check()) return;
    window.addEventListener("pywebviewready", check);
    /* In case the event came and went before this page could hear it */
    const timer = setInterval(function () { if (check()) clearInterval(timer); }, 100);
  });

  function request(name, body, query) {
    if (!bridge) return Promise.reject(new Error("Not in Retro-Pocket"));
    return bridge.then(function (api) {
      return body === undefined ? api.get(name, query || {}) : api.post(name, body);
    }).then(function (reply) {
      if (!reply || typeof reply !== "object") throw new Error("Retro-Pocket didn't answer");
      if (reply.error) {
        const err = new Error(reply.error);
        err.status = reply.status;
        throw err;
      }
      return reply.data;
    });
  }

  window.RPApp = {
    app: app,
    boot: {},
    get: function (name, query) { return request(name, undefined, query); },
    post: function (name, body) { return request(name, body || {}); },
    /* Run the page: at once as the mockup; in the app, once it has sent what it knows */
    start: function (fn) {
      if (!app) { fn(); return; }
      function boot() {
        request("boot").then(function (data) {
          window.RPApp.boot = data || {};
          setTimeout(fn, 0); /* Outside the promise, so an error in it is reported as one */
        }, function () { setTimeout(boot, 500); });
      }
      boot();
    }
  };

  if (!app) return;
  document.documentElement.classList.add("is-app");

  /* Page errors go to Retro Pocket's log, and the start-up check counts them */
  const errors = [];
  window.RPApp.errors = errors;
  function report(message, source, line, stack) {
    const entry = String(message || "Unknown error").slice(0, 400);
    if (errors.length < 20) errors.push(entry);
    request("error", { message: entry, source: String(source || ""), line: String(line || ""), stack: String(stack || "").slice(0, 1200) }).catch(function () {});
  }
  window.addEventListener("error", function (e) {
    if (e.target && e.target !== window) return; /* A picture that didn't load: covered by the drawn cover */
    report(e.message, e.filename, e.lineno, e.error && e.error.stack);
  }, true);
  window.addEventListener("unhandledrejection", function (e) {
    const r = e.reason;
    report(r && r.message ? r.message : r, "promise", "", r && r.stack);
  });
  /* Something the page's security policy stopped (a file it can't load, a script it won't run) */
  document.addEventListener("securitypolicyviolation", function (e) {
    report("Blocked by the page's security policy: " + e.violatedDirective + " " + (e.blockedURI || ""), e.sourceFile, e.lineNumber, "");
  });

  /* An app window, not a web page: nothing dropped on it opens in place of the library, pictures
     can't be dragged out of it, and it doesn't zoom (Ctrl or Cmd with the wheel, pinching, or
     Ctrl or Cmd with + - 0) */
  ["dragover", "drop"].forEach(function (type) {
    window.addEventListener(type, function (e) { e.preventDefault(); });
  });
  window.addEventListener("dragstart", function (e) {
    const t = e.target;
    if (t && (t.tagName === "IMG" || t.tagName === "A")) e.preventDefault();
  });
  window.addEventListener("wheel", function (e) { if (e.ctrlKey || e.metaKey) e.preventDefault(); }, { passive: false });
  window.addEventListener("gesturestart", function (e) { e.preventDefault(); });
  window.addEventListener("keydown", function (e) {
    if ((e.ctrlKey || e.metaKey) && !e.altKey && ["+", "-", "=", "_", "0"].indexOf(e.key) !== -1) e.preventDefault();
  });
})();
