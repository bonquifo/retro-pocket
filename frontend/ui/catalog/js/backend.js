/* Retro-Pocket — the page's link to the app.
   In the desktop app, Retro Pocket serves this page and puts what it knows at start into
   #rp-boot (the library, the version, the theme, a secret for its requests). Requests go to
   "api/…" beside the page, with that secret in a header. Opened on its own (a browser, the
   design tool), #rp-boot is empty and the page runs as the mockup on its sample library.
   Exposes window.RPApp: { app, boot, get(name, query), post(name, body) }. */
(function () {
  "use strict";
  let boot = {};
  try { boot = JSON.parse(document.getElementById("rp-boot").textContent || "{}") || {}; } catch (e) { boot = {}; }
  const app = !!boot.token && (location.protocol === "http:" || location.protocol === "https:");

  function request(name, body, query) {
    const opts = { method: body === undefined ? "GET" : "POST", cache: "no-store", headers: { "X-Retro-Pocket": boot.token } };
    if (body !== undefined) {
      opts.headers["Content-Type"] = "application/json";
      opts.body = JSON.stringify(body);
    }
    const qs = query ? "?" + new URLSearchParams(query).toString() : "";
    return fetch("api/" + name + qs, opts).then(function (r) {
      return r.json().catch(function () { return {}; }).then(function (data) {
        if (!r.ok) {
          const err = new Error((data && data.message) || "Retro-Pocket didn't answer (" + r.status + ")");
          err.status = r.status;
          throw err;
        }
        return data;
      });
    });
  }

  window.RPApp = {
    app: app,
    boot: app ? boot : {},
    get: function (name, query) { return request(name, undefined, query); },
    post: function (name, body) { return request(name, body || {}); }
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

  /* A file dropped on the window would open in place of the library */
  ["dragover", "drop"].forEach(function (type) {
    window.addEventListener(type, function (e) { e.preventDefault(); });
  });
})();
