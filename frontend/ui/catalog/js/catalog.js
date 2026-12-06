/* Retro-Pocket — Catalog UI behaviour
   Exported from the Catalog UI design. See README.md for the integration points.
   In the desktop app (RPApp.app, js/backend.js), the library, covers, playing, save states,
   online play, updates and patch notes come from Retro Pocket, and this runs once the app has
   sent what it knows (RPApp.start). Opened on its own, the page runs at once as the design's
   mockup on the sample library in js/retro-pocket-data.js. */
RPApp.start(function () {
  "use strict";

  const APP = !!(window.RPApp && window.RPApp.app);
  const BOOT = APP ? window.RPApp.boot : {};

  /* ───────── Icons: one outlined family, 1.75px stroke ───────── */
  const ICONS = {
    play:   '<path d="M8 5.5v13l10.5-6.5z"/>',
    star:   '<path d="M12 3.6l2.55 5.17 5.7.83-4.12 4.02.97 5.68L12 16.62l-5.1 2.68.97-5.68L3.75 9.6l5.7-.83z"/>',
    search: '<circle cx="10.5" cy="10.5" r="6"/><path d="M15 15l5 5"/>',
    back:   '<path d="M20 12H5"/><path d="M11 6l-6 6 6 6"/>',
    prev:   '<path d="M15 5l-7 7 7 7"/>',
    next:   '<path d="M9 5l7 7-7 7"/>',
    close:  '<path d="M6 6l12 12M18 6L6 18"/>',
    menu:   '<path d="M4 7h16M4 12h16M4 17h16"/>',
    save:   '<path d="M5 4h11l3 3v13H5z"/><path d="M8 4v5h7V4"/><path d="M8 20v-6h8v6"/>',
    load:   '<path d="M12 4v11"/><path d="M7 10l5 5 5-5"/><path d="M5 20h14"/>',
    reset:  '<path d="M4.5 12a7.5 7.5 0 1 0 2.2-5.3"/><path d="M4.5 4.5v4h4"/>',
    notes:  '<path d="M7 3.5h7l4 4v13H7z"/><path d="M14 3.5v4h4"/><path d="M10 12h5M10 15.5h5"/>',
    quit:   '<path d="M10 4H5v16h5"/><path d="M15 8l4 4-4 4"/><path d="M19 12H9"/>',
    check:  '<path d="M5 12.5l4.5 4.5L19 7.5"/>',
    alert:  '<circle cx="12" cy="12" r="8.5"/><path d="M12 7.5v5.5"/><path d="M12 16.5h.01"/>',
    moon:   '<path d="M19.5 14.5A7.5 7.5 0 0 1 9.5 4.5a7.5 7.5 0 1 0 10 10z"/>',
    sun:    '<circle cx="12" cy="12" r="4"/><path d="M12 2.5v2M12 19.5v2M4.6 4.6L6 6M18 18l1.4 1.4M2.5 12h2M19.5 12h2M4.6 19.4L6 18M18 6l1.4-1.4"/>',
    down:   '<path d="M6 9l6 6 6-6"/>',
    list:   '<path d="M9 6h11M9 12h11M9 18h11"/><path d="M4.5 6h.01M4.5 12h.01M4.5 18h.01"/>',
    grid:   '<rect x="4" y="4" width="6.5" height="6.5" rx=".5"/><rect x="13.5" y="4" width="6.5" height="6.5" rx=".5"/><rect x="4" y="13.5" width="6.5" height="6.5" rx=".5"/><rect x="13.5" y="13.5" width="6.5" height="6.5" rx=".5"/>',
    online: '<circle cx="12" cy="12" r="8.5"/><path d="M3.5 12h17"/><path d="M12 3.5c2.4 2.5 3.5 5.3 3.5 8.5s-1.1 6-3.5 8.5c-2.4-2.5-3.5-5.3-3.5-8.5s1.1-6 3.5-8.5z"/>',
    folder: '<path d="M3.5 6.5h6l2 2h9v10h-17z"/>',
    copy:   '<rect x="8.5" y="8.5" width="11" height="11" rx="1"/><path d="M15.5 8.5v-4h-11v11h4"/>',
    window: '<rect x="3.5" y="5" width="17" height="14" rx="1"/><path d="M3.5 9h17"/>',
    refresh: '<path d="M19.5 12a7.5 7.5 0 1 1-2.2-5.3"/><path d="M19.5 4.5v4h-4"/>'
  };
  function icon(name, extra) {
    return '<svg class="od-icon' + (extra ? " " + extra : "") + '" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" focusable="false">' + ICONS[name] + "</svg>";
  }
  document.querySelectorAll("i[data-icon]").forEach(function (el) { el.outerHTML = icon(el.dataset.icon); });

  /* ───────── Data + state ─────────
     ALL is every game; lib is what the library lists. In the app that is your collection,
     or the whole catalog with "Full catalog" on; SYS is the systems lib has games for. */
  const RPx = window.RP;
  const esc = RPx.esc;
  let ALL_SYSTEMS = RPx.systems.slice();
  let SYS = ALL_SYSTEMS;
  let ALL = [];
  let lib = [];
  const byId = new Map();

  /* What the app last told the page (polled from Retro Pocket every second or so) */
  const app = {
    rev: 0, covers: 0, after: 0, scanning: false, scan: [0, 0], showAll: false,
    session: null, update: null, online: null, loadingLib: false, libAgain: false,
    coversBusy: false, noticeShown: false, restartShown: false, sessionSig: ""
  };

  function fromApp(g) {
    return Object.assign({}, g, {
      sortTitle: g.title.replace(/^The /, "").toLowerCase(),
      franchise: g.series || g.title,
      last: g.last ? new Date(g.last) : null,
      saves: Array.isArray(g.saves) ? g.saves.map(function (t) { return t ? new Date(t) : null; }) : null
    });
  }
  function usePool() {
    lib = APP && !app.showAll ? ALL.filter(function (g) { return g.owned; }) : ALL.slice();
    SYS = APP ? ALL_SYSTEMS.filter(function (s) { return lib.some(function (g) { return g.sys === s.id; }); }) : ALL_SYSTEMS;
  }
  function useLibrary(data) {
    if (Array.isArray(data.systems)) { RPx.useSystems(data.systems); ALL_SYSTEMS = RPx.systems.slice(); }
    ALL = (data.games || []).map(fromApp);
    byId.clear();
    ALL.forEach(function (g) { byId.set(g.id, g); });
    if (typeof data.rev === "number") app.rev = data.rev;
    if (typeof data.covers === "number") app.covers = data.covers;
    usePool();
  }
  if (APP) {
    app.showAll = !!BOOT.library.show_all;
    app.after = BOOT.after || 0;
    useLibrary(BOOT.library);
    app.scanning = !!(BOOT.state && BOOT.state.scanning);
  } else {
    ALL = RPx.createLibrary();
    ALL.forEach(function (g, i) { g.no = String(i + 1).padStart(3, "0"); g.owned = true; byId.set(g.id, g); });
    usePool();
  }

  function sysOf(g) {
    return RPx.sysById[g.sys] || { id: g.sys, short: g.sys, name: g.sys, maker: "", year: null, color: "#94A3B8", ink: "#0B0F14", core: "" };
  }
  /* Playable from here: always in the mockup; in the app, a game in your collection */
  function playable(g) { return !APP || (g.owned && !g.unavailable); }
  /* Save states in Retro-Pocket's own menu: the built-in player's systems */
  function hasStates(g) { return APP ? !!g.saves : true; }
  function metaLine(g) { return g.year + (g.genre ? " · " + g.genre : ""); }

  const RM = window.matchMedia("(prefers-reduced-motion: reduce)");

  const state = {
    tab: "all",
    favOnly: false,
    sort: "console",
    view: "library",
    openId: null,
    libScrollY: 0,
    palIndex: 0,
    palResults: [],
    palReturn: null,
    launch: null,
    session: null,
    qpane: "main"
  };

  const $ = function (sel) { return document.querySelector(sel); };
  const els = {
    app: $("#app"),
    issue: $("#issueLine"),
    contents: $("#contents"),
    rail: $("#contentsRail"),
    sortSelect: $("#sortSelect"),
    groupBtn: $("#groupBtn"),
    groupMenu: $("#groupMenu"),
    favToggle: $("#favToggle"),
    favCount: $("#favCount"),
    allToggle: $("#allToggle"),
    allCount: $("#allCount"),
    searchBtn: $("#searchBtn"),
    library: $("#library"),
    feature: $("#feature"),
    sections: $("#sections"),
    empty: $("#empty"),
    spread: $("#spread"),
    spArt: $("#sp-art"),
    spCopy: $("#sp-copy"),
    spPos: $("#sp-pos"),
    palette: $("#palette"),
    palQ: $("#pal-q"),
    palList: $("#pal-list"),
    palEmpty: $("#pal-empty"),
    palEmptyText: $("#pal-empty-text"),
    palCaption: $("#pal-caption"),
    launch: $("#launch"),
    launchArt: $("#launchArt"),
    launchEyebrow: $("#launchEyebrow"),
    launchTitle: $("#launchTitle"),
    launchCore: $("#launchCore"),
    launchCancel: $("#launchCancel"),
    ingame: $("#ingame"),
    igChip: $("#igChip"),
    igTitle: $("#igTitle"),
    igTimer: $("#igTimer"),
    igArt: $("#igArt"),
    igCaption: $("#igCaption"),
    igActions: $("#igActions"),
    igMenuBtn: $("#igMenuBtn"),
    qmenu: $("#qmenu"),
    qmGame: $("#qmGame"),
    qmTitle: $("#qmTitle"),
    qmStatus: $("#qmStatus"),
    qmBody: $("#qmBody"),
    toast: $("#toast"),
    themeToggle: $("#themeToggle")
  };
  els.allToggle.hidden = !APP;

  /* ───────── Covers: the box art, or one drawn in the catalog's style ─────────
     Every element showing a cover carries data-cover (the game) and data-ctx (where), so a
     cover that arrives later, or a picture that doesn't load, is swapped in place. */
  function genCover(g, ctx) {
    const s = sysOf(g);
    const named = ctx !== "card" && ctx !== "thumb";
    return '<span class="gcover" style="' + sysStyle(s) + '"' + (named ? ' role="img" aria-label="' + esc(g.title) + ' cover"' : ' aria-hidden="true"') + ">" +
      '<span class="gc-band">' + esc(s.short) + "</span>" +
      '<span class="gc-title">' + esc(g.title) + "</span>" +
      '<span class="gc-foot">' + esc(String(g.year || "")) + "</span>" +
    "</span>";
  }
  function artHTML(g, ctx) {
    if (!g.cover) return genCover(g, ctx);
    const named = ctx !== "card" && ctx !== "thumb";
    return '<img src="' + esc(g.cover) + '" width="' + (g.w || 512) + '" height="' + (g.h || 512) + '" alt="' + (named ? esc(g.title) + " box art" : "") + '"' +
      (ctx === "card" ? ' loading="lazy" decoding="async"' : "") + ' data-cover-img="' + esc(g.id) + '">';
  }
  function setArt(el, g, ctx) {
    el.dataset.cover = g.id;
    el.dataset.ctx = ctx;
    el.innerHTML = artHTML(g, ctx);
  }
  function patchCovers(g) {
    document.querySelectorAll('[data-cover="' + g.id + '"]').forEach(function (el) { el.innerHTML = artHTML(g, el.dataset.ctx || "card"); });
  }
  document.addEventListener("error", function (e) {
    const img = e.target;
    if (!(img instanceof HTMLImageElement) || !img.dataset.coverImg) return;
    const g = byId.get(img.dataset.coverImg);
    if (!g) return;
    const wrap = img.closest("[data-ctx]");
    img.outerHTML = genCover(g, wrap ? wrap.dataset.ctx : "card");
  }, true);

  /* ───────── Theme: saved choice wins, otherwise follow the system ───────── */
  const THEME_KEY = "rp-theme";
  const darkMQ = window.matchMedia("(prefers-color-scheme: dark)");
  let themePref = null;
  if (APP) themePref = BOOT.theme === "light" || BOOT.theme === "dark" ? BOOT.theme : null;
  else { try { themePref = localStorage.getItem(THEME_KEY); } catch (e) { themePref = null; } }
  function effectiveTheme() {
    if (themePref === "light" || themePref === "dark") return themePref;
    return darkMQ.matches ? "dark" : "light";
  }
  function applyTheme() {
    const t = effectiveTheme();
    const dark = t === "dark";
    const label = dark ? "Dark mode" : "Light mode";
    document.documentElement.setAttribute("data-theme", t);
    els.themeToggle.innerHTML = icon(dark ? "moon" : "sun") + "<span>" + label + "</span>";
    els.themeToggle.setAttribute("aria-label", label + " — switch to " + (dark ? "light" : "dark") + " mode");
    els.themeToggle.title = "Switch to " + (dark ? "light" : "dark") + " mode";
  }
  function toggleTheme() {
    themePref = effectiveTheme() === "dark" ? "light" : "dark";
    if (APP) RPApp.post("theme", { theme: themePref }).catch(function () { /* still applies for this run */ });
    else { try { localStorage.setItem(THEME_KEY, themePref); } catch (e) { /* preview may block storage; choice still applies for this session */ } }
    applyTheme();
  }
  const onSystemTheme = function () { if (themePref !== "light" && themePref !== "dark") applyTheme(); };
  if (darkMQ.addEventListener) darkMQ.addEventListener("change", onSystemTheme);
  else if (darkMQ.addListener) darkMQ.addListener(onSystemTheme);
  applyTheme();

  /* ───────── Running version (one source of truth) ─────────
     The tag next to the wordmark always shows the version that is actually running.
     • In the app: the running build's version, from Retro Pocket (none when run from source).
     • Mockup: BUILD_VERSION is read from <meta name="app-version">. After an update installs,
       the installed version is kept for this browser session, so reloading the page after an
       update still shows the updated version (as relaunching the real app would). */
  const BUILD_VERSION = APP ? (BOOT.version || null) : ((document.querySelector('meta[name="app-version"]') || {}).content || "v1.0.0");
  const INSTALLED_KEY = "rp-installed-version";
  let installedMem = null;
  function readInstalledVersion() {
    if (APP) return BUILD_VERSION;
    let v = installedMem;
    try { v = sessionStorage.getItem(INSTALLED_KEY) || v; } catch (e) { /* storage blocked: use in-memory value */ }
    return v && cmpVersion(v, BUILD_VERSION) > 0 ? v : BUILD_VERSION;
  }
  function writeInstalledVersion(v) {
    installedMem = v;
    try { sessionStorage.setItem(INSTALLED_KEY, v); } catch (e) { /* keep in memory only */ }
  }

  /* ───────── Updates ─────────
     In the app, Retro Pocket checks GitHub for a newer release (at most once a day), downloads
     and checks it, installs it and restarts. The page shows "Update to vX available!" once a run
     (clicking it updates straight away), and the button by the version stays until it's done.
     Mockup stand-ins: checkForUpdate() "finds" v1.1.0 a moment after launch, and runUpdate()
     simulates progress. To see the failure path, go offline before clicking Update now, or open
     the page with ?update=fail. */
  const MOCK_LATEST = "v1.1.0";
  const NOTICE_MS = 12000;
  const upd = { current: BUILD_VERSION, latest: null, phase: "idle", pct: 0, timer: null };
  const ud = {
    btn: $("#updateBtn"), label: $("#updateLabel"), version: $("#appVersion"), versionTag: $("#versionTag"),
    dialog: $("#updateDialog"), title: $("#udTitle"), body: $("#udBody"), actions: $("#udActions"),
    notice: $("#notice"), nIcon: $("#noticeIcon"), nTitle: $("#noticeTitle"), nMsg: $("#noticeMsg"), nActions: $("#noticeActions"),
    restart: $("#restart"), rVer: $("#restartVer"), rMsg: $("#restartMsg")
  };

  function cmpVersion(a, b) {
    if (!a || !b) return 0;
    const pa = String(a).replace(/^v/i, "").split(".").map(Number);
    const pb = String(b).replace(/^v/i, "").split(".").map(Number);
    for (let i = 0; i < Math.max(pa.length, pb.length); i++) {
      const d = (pa[i] || 0) - (pb[i] || 0);
      if (d) return d;
    }
    return 0;
  }
  function checkForUpdate() {
    return new Promise(function (resolve) { setTimeout(function () { resolve({ latest: MOCK_LATEST }); }, 900); });
  }
  /* Start-up: read the running version and show it everywhere it appears */
  function bootVersion() {
    upd.current = readInstalledVersion();
    renderVersion();
  }
  function renderVersion() {
    ud.version.textContent = upd.current || "dev";
    ud.versionTag.title = upd.current ? "Retro-Pocket " + upd.current + " — the GitHub release this build tracks"
      : "Retro-Pocket running from its source code (it updates with git, not from here)";
  }
  function updateWorking() {
    if (!APP) return !!upd.timer;
    const u = app.update || {};
    return u.state === "downloading" || !!u.restarting || (u.state === "ready" && !!u.wanted);
  }
  function renderUpdateButton() {
    const show = !!upd.latest && (!upd.current || cmpVersion(upd.latest, upd.current) > 0) && !(APP && app.update && app.update.restarting);
    ud.btn.hidden = !show;
    if (show) ud.label.textContent = "Update to " + upd.latest + " available!";
    renderVersion();
    if (state.view === "notes") renderNotes();
  }

  function renderUpdateDialog() {
    if (upd.phase === "offer") {
      ud.title.textContent = "Update available";
      ud.body.innerHTML =
        '<p class="ud-versions"><span class="ud-from">' + esc(upd.current || "This version") + '</span><span aria-hidden="true">→</span><span class="vh">to</span><span class="ud-to">' + esc(upd.latest) + "</span></p>" +
        '<p class="ud-text">A new Retro-Pocket release is out. Update now, or later — the update button stays up here until you do.</p>';
      ud.actions.innerHTML =
        '<button type="button" class="btn-play" data-action="update-now">' + icon("load") + "<span>Update now</span></button>" +
        '<button type="button" class="btn-line" data-action="update-later">Later</button>';
      return;
    }
    ud.title.textContent = "Updating to " + upd.latest;
    ud.body.innerHTML =
      '<div class="ud-row"><p class="ud-stage" id="udStage"></p><p class="ud-pct" id="udPct"></p></div>' +
      '<div class="ud-bar" id="udBar" role="progressbar" aria-label="Update progress" aria-valuemin="0" aria-valuemax="100" aria-valuenow="0"><span></span></div>' +
      '<p class="ud-note" id="udNote">Keep Retro-Pocket open until the update finishes.</p>';
    ud.actions.innerHTML = '<button type="button" class="btn-line" id="udCancel" data-action="update-cancel">Cancel</button>';
    paintProgress();
  }

  function paintProgress() {
    const stage = document.getElementById("udStage");
    if (!stage) return;
    const n = Math.round(upd.pct);
    const holding = APP && app.update ? app.update.holding : null;
    stage.textContent = upd.phase === "restarting" ? "Installed — restarting Retro-Pocket…"
      : upd.phase === "waiting" ? (holding === "online" ? "Downloaded — it installs when you leave online play" : "Downloaded — it installs when you close your game")
      : upd.phase === "installing" ? "Installing…" : "Downloading…";
    document.getElementById("udPct").textContent = n + "%";
    const bar = document.getElementById("udBar");
    bar.setAttribute("aria-valuenow", String(n));
    bar.firstElementChild.style.transform = "scaleX(" + (upd.pct / 100) + ")";
    const note = document.getElementById("udNote");
    if (note && upd.phase === "waiting") note.textContent = "You can close this window: Retro-Pocket finishes the update by itself.";
    const cancel = document.getElementById("udCancel");
    if (cancel && upd.phase === "waiting" && cancel.dataset.action !== "update-later") {
      cancel.dataset.action = "update-later";
      cancel.disabled = false;
      cancel.textContent = "Close";
    } else if (cancel && upd.phase === "installing" && !cancel.disabled) {
      const hadFocus = document.activeElement === cancel;
      cancel.disabled = true;
      cancel.textContent = "Can't cancel while installing";
      if (hadFocus) ud.title.focus();
    }
  }

  function openUpdate(startNow) {
    if (!upd.latest) return;
    if (APP && updateWorking()) {
      /* Already on its way: show how it's going */
      paintFromApp(app.update, true);
      if (!ud.dialog.open) ud.dialog.showModal();
      return;
    }
    if (upd.timer) return;
    upd.phase = "offer";
    renderUpdateDialog();
    if (!ud.dialog.open) ud.dialog.showModal();
    if (startNow) { runUpdate(); return; }
    const first = ud.actions.querySelector("button");
    if (first) first.focus();
  }

  function runUpdate() {
    if (APP) {
      upd.phase = "downloading";
      upd.pct = 0;
      renderUpdateDialog();
      document.getElementById("udCancel").focus();
      RPApp.post("update", { action: "install" }).then(function (r) {
        if (r.ok) { if (r.update) applyUpdate(r.update); return; }
        upd.phase = "idle";
        if (ud.dialog.open) ud.dialog.close();
        if (r.page) showNotice("info", "Update to " + upd.latest, r.message);
        else finishUpdate(false);
      }).catch(function () { finishUpdate(false); });
      return;
    }
    const willFail = /[?&]update=fail\b/.test(location.search) || navigator.onLine === false;
    upd.phase = "downloading";
    upd.pct = 0;
    renderUpdateDialog();
    document.getElementById("udCancel").focus();
    clearInterval(upd.timer);
    upd.timer = setInterval(function () {
      if (upd.phase === "downloading") {
        upd.pct = Math.min(85, upd.pct + 2 + Math.random() * 4);
        if (willFail && upd.pct >= 58) { finishUpdate(false); return; }
        if (upd.pct >= 85) upd.phase = "installing";
      } else {
        upd.pct = Math.min(100, upd.pct + 1.5);
        if (upd.pct >= 100) { paintProgress(); finishUpdate(true); return; }
      }
      paintProgress();
    }, 120);
  }

  function stopTimer() { clearInterval(upd.timer); upd.timer = null; }

  function finishUpdate(ok) {
    stopTimer();
    if (ok) {
      /* Installed: record the new version, say so in the window, then restart onto it */
      if (!APP) writeInstalledVersion(upd.latest);
      upd.phase = "restarting";
      if (!ud.dialog.open) { renderUpdateDialog(); ud.dialog.showModal(); }
      ud.title.textContent = "Update installed";
      ud.title.focus();
      ud.actions.innerHTML = "";
      upd.pct = 100;
      paintProgress();
      setTimeout(restartApp, RM.matches ? 300 : (APP ? 500 : 900));
      return;
    }
    /* Failed: close the window, keep the update button, offer a retry */
    upd.phase = "idle";
    if (ud.dialog.open) ud.dialog.close();
    showNotice("error", "Update failed", "Couldn't download " + upd.latest + ". Check your connection and try again. " +
      (upd.current ? "You're still on " + upd.current + "." : "Nothing has changed."), { retry: true });
    const retry = ud.nActions.querySelector("button");
    if (retry) retry.focus({ preventScroll: true });
  }

  /* Restarting. In the app, Retro Pocket installs the new version once this window has
     closed, then starts it: the restart screen stays up until then.
     Mockup: a start-up screen, then the app comes back on the new version with a fresh
     library view. Play history and favorites stay; the theme choice stays too. */
  function restartApp() {
    const v = upd.latest;
    if (ud.dialog.open) ud.dialog.close();
    upd.phase = "idle";
    hideNotice();
    ud.rVer.textContent = v;
    if (APP) {
      ud.rMsg.textContent = "Installing Retro-Pocket " + v + "… It starts again by itself.";
      ud.restart.style.setProperty("--restart-dur", "6000ms");
      ud.restart.classList.remove("run");
      ud.restart.hidden = false;
      setOverlayMode(true);
      void ud.restart.offsetWidth;
      ud.restart.classList.add("run");
      app.restartShown = true;
      return;
    }
    ud.rMsg.textContent = "Starting Retro-Pocket " + v + "…";
    const dur = RM.matches ? 400 : 1600;
    ud.restart.style.setProperty("--restart-dur", dur + "ms");
    ud.restart.classList.remove("run");
    ud.restart.hidden = false;
    setOverlayMode(true);
    void ud.restart.offsetWidth;
    ud.restart.classList.add("run");
    setTimeout(function () {
      /* Back up: read the running version fresh, exactly as a normal launch does */
      bootVersion();
      upd.latest = null;
      renderUpdateButton();
      closeGroupMenu(false);
      if (state.view !== "library") showLibraryView();
      state.sort = "console";
      state.tab = "all";
      state.favOnly = false;
      els.rail.scrollLeft = 0;
      renderLibrary();
      document.title = "Retro-Pocket";
      ud.restart.hidden = true;
      ud.restart.classList.remove("run");
      setOverlayMode(false);
      window.scrollTo(0, 0);
      showNotice("success", "Updated to " + v, "Retro-Pocket restarted and is now running " + v + ".");
      els.searchBtn.focus({ preventScroll: true });
      /* Like a fresh launch, check again — the new version is current, so no button appears */
      checkForUpdate().then(function (r) {
        if (r && r.latest) { upd.latest = r.latest; renderUpdateButton(); }
      });
    }, dur);
  }

  function cancelUpdate() {
    if (upd.phase !== "downloading") return;
    if (APP) {
      RPApp.post("update", { action: "cancel" }).then(function (r) {
        if (r.update) app.update = r.update;
        if (!r.ok) { paintFromApp(app.update, false); return; } /* Too late: it's installing */
        upd.phase = "idle";
        if (ud.dialog.open) ud.dialog.close();
        toast("Update canceled — update any time from the button by the version");
        ud.btn.focus();
      }).catch(function () { /* the next poll shows where it is */ });
      return;
    }
    stopTimer();
    upd.phase = "idle";
    if (ud.dialog.open) ud.dialog.close();
    toast("Update canceled — update any time from the button by the version");
    ud.btn.focus();
  }

  function laterUpdate() {
    upd.phase = "idle";
    if (ud.dialog.open) ud.dialog.close();
    if (!ud.btn.hidden) ud.btn.focus();
  }

  ud.dialog.addEventListener("cancel", function (e) {
    e.preventDefault();
    if (upd.phase === "offer" || upd.phase === "waiting") laterUpdate();
    else if (upd.phase === "downloading") cancelUpdate();
  });

  /* The app's update state, as the page shows it */
  function paintFromApp(u, open) {
    if (!u) return;
    let phase = upd.phase;
    if (u.state === "downloading") {
      phase = u.stage === "unpack" ? "installing" : "downloading";
      upd.pct = u.stage === "unpack" ? 92 : Math.round((u.progress || 0) * 85);
    } else if (u.state === "ready" && u.wanted) {
      phase = u.holding ? "waiting" : "installing";
      upd.pct = u.holding ? 100 : 96;
    }
    if (open || phase !== upd.phase) {
      const fresh = open || upd.phase === "offer" || upd.phase === "idle";
      upd.phase = phase;
      if (fresh) renderUpdateDialog(); else paintProgress();
    } else paintProgress();
  }

  function applyUpdate(u) {
    const before = app.update;
    app.update = u;
    if (!u) return;
    upd.current = u.current || upd.current;
    upd.latest = u.state !== "idle" ? u.latest : null;
    renderUpdateButton();
    const inDialog = ud.dialog.open && upd.phase !== "offer";
    if (u.restarting) {
      if (!app.restartShown && upd.phase !== "restarting") finishUpdate(true);
      return;
    }
    if (app.restartShown) {
      /* The install didn't go ahead (the reason comes as a notice): back to the library */
      app.restartShown = false;
      ud.restart.hidden = true;
      ud.restart.classList.remove("run");
      setOverlayMode(!!(state.session || state.launch));
    }
    if (inDialog) {
      if (u.state === "failed") { finishUpdate(false); return; }
      if (u.state === "available" && before && before.state === "downloading") { laterUpdate(); return; }
      paintFromApp(u, false);
    }
    /* Once a run: "Update to vX available!" (clicking it updates); it goes by itself, the button stays */
    if (u.state === "available" && !app.noticeShown && !anyDialogOpen() && ud.restart.hidden && !els.app.inert) {
      app.noticeShown = true;
      showNotice("info", "Update to " + upd.latest + " available!", "Click to update now. Retro-Pocket restarts by itself.", { update: true, ms: NOTICE_MS });
    }
  }

  let noticeTimer = null;
  /* kind: success, error or info. opts: retry (an update's Try again), update (the notice updates
     when clicked), action ({ label, open }: a log to show), ms (how long it stays) */
  function showNotice(kind, title, msg, opts) {
    if (opts === true) opts = { retry: true };
    opts = opts || {};
    clearTimeout(noticeTimer);
    ud.notice.classList.toggle("is-error", kind === "error");
    ud.notice.classList.toggle("is-update", !!opts.update);
    ud.notice.setAttribute("role", kind === "error" ? "alert" : "status");
    ud.nIcon.innerHTML = icon(kind === "error" ? "alert" : kind === "info" ? "load" : "check");
    ud.nTitle.textContent = title;
    ud.nMsg.textContent = msg || "";
    let actions = "";
    if (opts.retry) actions += '<button type="button" class="btn-small" data-action="update-retry">Try again</button>';
    if (opts.update) actions += '<button type="button" class="btn-small" data-action="notice-update">Update now</button>';
    if (opts.action && opts.action.open) actions += '<button type="button" class="btn-small" data-action="notice-open" data-open-what="' + esc(opts.action.open) + '">' + esc(opts.action.label || "Show") + "</button>";
    ud.nActions.innerHTML = actions;
    ud.nActions.hidden = !actions;
    ud.notice.hidden = false;
    if (els.toast.classList.contains("show")) placeToast();
    if (kind !== "error") noticeTimer = setTimeout(hideNotice, opts.ms || 6000);
  }
  function hideNotice() { clearTimeout(noticeTimer); ud.notice.hidden = true; ud.notice.classList.remove("is-update"); }
  /* The update notice: a click anywhere on it (but its buttons) updates */
  ud.notice.addEventListener("click", function (e) {
    if (!ud.notice.classList.contains("is-update") || e.target.closest("button")) return;
    hideNotice();
    openUpdate(true);
  });

  bootVersion();
  if (!APP) {
    checkForUpdate().then(function (r) {
      if (r && r.latest) { upd.latest = r.latest; renderUpdateButton(); }
    });
  }

  /* ───────── Patch notes / change log ─────────
     In the app: the repository's GitHub releases (version, publish date, and the New, Improved
     and Fixed lists from each release's notes), newest first, so the page grows into a timeline
     as updates roll out. Retro Pocket keeps the last list it fetched for when it's offline.
     SAMPLE_RELEASES is the mockup's placeholder content. */
  const SAMPLE_RELEASES = [
    { version: "v1.1.0", date: "2026-12-04", name: "Smoother updates", notes: {
      New: ["Updates download in the background and pick up where they left off if the connection drops."],
      Improved: ["The library opens faster on large collections.", "Box art loads as you scroll instead of all at once."],
      Fixed: ["Controllers plugged in after launch weren't detected until a restart.", "On Apple Silicon Macs the window could open partly off-screen."]
    } },
    { version: "v1.0.0", date: "2026-11-14", name: "The catalog", notes: {
      New: [
        "A redesigned library laid out like a printed catalog, with a page for every game.",
        "Sort by console, A–Z, year, recently played or franchise — the bar shows that sort's groups.",
        "Dark mode, following your system setting until you pick one.",
        "Storage size shown for every game.",
        "Update notifications and this patch notes page."
      ],
      Improved: ["Search matches series names too, so “Bond” finds GoldenEye 007."],
      Fixed: ["Favorites could reset after quitting a game from the in-game menu."]
    } },
    { version: "v0.9.0", date: "2026-10-20", name: "Save states", notes: {
      New: ["Four save-state slots per game, from the in-game menu (Esc).", "Load any save straight from a game's page."],
      Improved: ["Time played is tracked for each game."],
      Fixed: ["Quitting a game could leave the emulator running in the background on Linux."]
    } },
    { version: "v0.8.0", date: "2026-09-28", name: "Box art and search", notes: {
      New: ["Box art for every game.", "Search the whole library by title, console, developer or year."],
      Fixed: ["Game Boy games launched with the wrong colour palette."]
    } },
    { version: "v0.7.0", date: "2026-09-02", name: "First build for friends", notes: {
      New: ["31 games across NES, SNES, N64, Game Boy, GBA, Genesis and PlayStation, each with its emulator bundled — pick a game and play."]
    } }
  ];
  let RELEASES = APP ? [] : SAMPLE_RELEASES;
  const notesInfo = { loaded: !APP, loading: false, busy: false, error: "" };
  const nb = {
    page: $("#notes"), btn: $("#notesBtn"), title: $("#notes-title"),
    sub: $("#notesSub"), list: $("#timeline"), backLabel: $("#notesBackLabel")
  };

  function loadNotes(force) {
    if (!APP || notesInfo.loading) return;
    notesInfo.loading = true;
    (force ? RPApp.post("notes") : RPApp.get("notes")).then(function (d) {
      RELEASES = Array.isArray(d.releases) ? d.releases : [];
      notesInfo.busy = !!d.busy;
      notesInfo.error = d.error || "";
      notesInfo.loaded = true;
    }).catch(function () {
      notesInfo.error = "Couldn't get the release notes.";
    }).then(function () {
      notesInfo.loading = false;
      if (state.view === "notes") renderNotes();
      if (notesInfo.busy) setTimeout(function () { loadNotes(false); }, 700);
    });
  }

  /* The day it came out where this computer is (GitHub's time, in UTC, can be the next day) */
  function fmtReleaseDate(r) {
    let when = r.published ? new Date(r.published) : null;
    if (!when || isNaN(when.getTime())) when = new Date(r.date + "T12:00:00");
    return when.toLocaleDateString("en-US", { month: "short", day: "numeric", year: "numeric" });
  }

  function renderNotes() {
    const cur = upd.current;
    const n = RELEASES.length;
    if (APP && !n) {
      const waiting = !notesInfo.loaded || notesInfo.busy || notesInfo.loading;
      nb.sub.textContent = cur ? "You're on " + cur + "." : "Release notes come from Retro-Pocket's GitHub releases.";
      nb.list.innerHTML = '<li class="rel-empty">' +
        (waiting
          ? '<p class="rel-empty-h">Loading the release notes from GitHub…</p>'
          : '<p class="rel-empty-h">Couldn\'t reach GitHub for the release notes</p><p class="rel-empty-p">Check your internet connection, then try again.</p>' +
            '<div class="actions"><button type="button" class="btn-line" data-action="notes-retry">' + icon("refresh") + "<span>Try again</span></button></div>") +
        "</li>";
      return;
    }
    nb.sub.textContent = n + (n === 1 ? " release" : " releases") + ", newest first." +
      (cur ? " You're on " + cur + "." : "") +
      (APP && notesInfo.error ? " Couldn't reach GitHub just now, so these are the notes saved last time." : "");
    nb.list.innerHTML = RELEASES.map(function (r, i) {
      const prev = RELEASES[i + 1];
      const c = cur ? cmpVersion(r.version, cur) : null;
      const installed = c === 0, available = c !== null && c > 0;
      const badges =
        (i === 0 ? '<span class="badge badge-latest">Latest</span>' : "") +
        (installed ? '<span class="badge">' + icon("check") + "Installed</span>" : "") +
        (available ? '<span class="badge badge-available">Available</span>' : "");
      const notes = r.notes || {};
      const kinds = ["New", "Improved", "Fixed"].filter(function (k) { return notes[k] && notes[k].length; });
      const groups = kinds.map(function (k) {
        return '<section class="rel-group"><h3 class="rel-kind">' + k + '</h3><ul class="rel-list">' +
          notes[k].map(function (t) { return "<li>" + esc(t) + "</li>"; }).join("") + "</ul></section>";
      }).join("") || '<p class="rel-plain">No change notes for this release.</p>';
      const canUpdate = available && upd.latest === r.version && !updateWorking();
      return '<li class="rel' + (installed ? " is-installed" : "") + (available ? " is-available" : "") + '">' +
        '<div class="rel-meta">' +
          '<h2 class="rel-ver">' + esc(r.version) + "</h2>" +
          (r.date ? '<p class="rel-date"><time datetime="' + esc(r.published || r.date) + '">' + fmtReleaseDate(r) + "</time></p>" : "") +
          (badges ? '<div class="rel-badges">' + badges + "</div>" : "") +
        "</div>" +
        '<div class="rel-rail" aria-hidden="true"><span class="rel-dot"></span></div>' +
        '<div class="rel-body">' +
          '<p class="rel-title">' + esc(r.name) + "</p>" +
          '<p class="rel-since">' + (prev ? "Changes since " + esc(prev.version) : "First release") + "</p>" +
          groups +
          (canUpdate ? '<div class="rel-cta"><button type="button" class="btn-play" data-action="update-open">' + icon("load") + "<span>Update to " + esc(r.version) + "</span></button></div>" : "") +
        "</div>" +
      "</li>";
    }).join("");
  }

  function openNotes() {
    closeGroupMenu(false);
    if (state.view === "notes") { nb.title.focus({ preventScroll: true }); return; }
    if (state.view === "library") state.libScrollY = window.scrollY;
    state.notesFrom = state.view;
    state.view = "notes";
    els.library.hidden = true;
    els.spread.hidden = true;
    nb.page.hidden = false;
    nb.btn.setAttribute("aria-current", "page");
    nb.backLabel.textContent = state.notesFrom === "spread" ? "Back to game" : "Back to catalog";
    renderNotes();
    loadNotes(false);
    document.title = "Patch notes — Retro-Pocket";
    window.scrollTo(0, 0);
    nb.title.focus({ preventScroll: true });
  }

  function hideNotesPage() {
    nb.page.hidden = true;
    nb.btn.removeAttribute("aria-current");
  }

  function closeNotes() {
    hideNotesPage();
    if (state.notesFrom === "spread" && state.openId) {
      state.view = "spread";
      els.spread.hidden = false;
      renderSpread();
      window.scrollTo(0, 0);
      const t = document.getElementById("sp-title");
      if (t) t.focus({ preventScroll: true });
      return;
    }
    state.view = "library";
    els.library.hidden = false;
    renderLibrary();
    document.title = "Retro-Pocket";
    window.scrollTo(0, state.libScrollY);
    nb.btn.focus({ preventScroll: true });
  }

  function renderIssue() {
    const label = !APP ? "The catalog" : app.showAll ? "The full catalog" : "Your collection";
    const n = lib.length, m = SYS.length;
    els.issue.innerHTML = '<span class="od-nowrap">' + label + '</span> · <span class="od-nowrap">' + n + (n === 1 ? " game" : " games") +
      '</span> · <span class="od-nowrap">' + m + (m === 1 ? " system" : " systems") + "</span>" +
      (APP && app.scanning ? ' · <span class="od-nowrap">Checking your games folder…</span>' : "");
  }

  /* ───────── Helpers ───────── */
  function byTitle(a, b) { return a.sortTitle.localeCompare(b.sortTitle); }
  function byYear(a, b) { return a.year - b.year || byTitle(a, b); }
  function plainKey(name) { return String(name).replace(/^The /, "").normalize("NFD").replace(/[̀-ͯ]/g, "").toLowerCase(); }
  function sysIndex(g) { return SYS.findIndex(function (s) { return s.id === g.sys; }); }
  function uniqueKeys(fn) { return Array.from(new Set(lib.map(fn))); }
  function letterKey(g) { const c = plainKey(g.sortTitle).charAt(0).toUpperCase(); return /[A-Z]/.test(c) ? c : "#"; }
  function recentKey(g) {
    if (!g.last) return "never";
    const days = Math.floor((Date.now() - g.last.getTime()) / 86400000);
    if (days <= 0) return "today";
    if (days < 7) return "week";
    if (days <= 31) return "month";
    return "earlier";
  }
  const RECENT_TABS = [
    { key: "today", label: "Today", name: "Played today" },
    { key: "week", label: "This week", name: "Played this week" },
    { key: "month", label: "This month", name: "Played this month" },
    { key: "earlier", label: "Earlier", name: "Played earlier" },
    { key: "never", label: "Never played", name: "Never played" }
  ];

  /* Each sort mode decides three things: the order of games, which tabs the bar shows,
     and which tab a game belongs to. Picking a tab narrows the grid to that group. */
  const MODES = {
    console: {
      by: "console", kicker: "Console",
      order: function (a, b) { return sysIndex(a) - sysIndex(b) || byTitle(a, b); },
      keyOf: function (g) { return g.sys; },
      tabs: function () { return SYS.map(function (s) { return { key: s.id, label: s.short, name: s.name, color: s.color }; }); }
    },
    title: {
      by: "title", kicker: "Titles",
      order: byTitle,
      keyOf: letterKey,
      tabs: function () { return uniqueKeys(letterKey).sort().map(function (k) { return { key: k, label: k, name: "Titles starting with " + k }; }); }
    },
    year: {
      by: "release year", kicker: "Released",
      order: byYear,
      keyOf: function (g) { return String(g.year); },
      tabs: function () { return uniqueKeys(function (g) { return String(g.year); }).sort().map(function (k) { return { key: k, label: k, name: "Released in " + k }; }); }
    },
    recent: {
      by: "last played", kicker: "Last played",
      order: function (a, b) { return (b.last ? b.last.getTime() : -1) - (a.last ? a.last.getTime() : -1) || byTitle(a, b); },
      keyOf: recentKey,
      tabs: function () { return RECENT_TABS.slice(); }
    },
    franchise: {
      by: "franchise", kicker: "Franchise",
      order: function (a, b) { return plainKey(a.franchise).localeCompare(plainKey(b.franchise)) || byYear(a, b); },
      keyOf: function (g) { return g.franchise; },
      tabs: function () {
        return uniqueKeys(function (g) { return g.franchise; })
          .sort(function (a, b) { return plainKey(a).localeCompare(plainKey(b)); })
          .map(function (k) { return { key: k, label: k, name: k }; });
      }
    }
  };
  function mode() { return MODES[state.sort] || MODES.console; }
  function currentTab() {
    if (state.tab === "all") return null;
    return mode().tabs().find(function (t) { return t.key === state.tab; }) || null;
  }
  function sortList(list) { return list.slice().sort(mode().order); }
  function inTab(g) { return state.tab === "all" || mode().keyOf(g) === state.tab; }
  function flatVisible() { return sortList(lib.filter(function (g) { return inTab(g) && (!state.favOnly || g.fav); })); }

  function recentList() { return lib.filter(function (g) { return g.last; }).sort(function (a, b) { return b.last - a.last; }); }
  function savesUsed(g) { return g.saves ? g.saves.filter(Boolean).length : 0; }
  function agoLower(d) { return RPx.fmtAgo(d).toLowerCase(); }
  function sysStyle(s) { return "--sys:" + s.color + ";--sys-ink:" + s.ink; }
  function stat(v, l) { return '<div class="stat od-stat"><span class="v">' + esc(v) + '</span><span class="l">' + esc(l) + "</span></div>"; }
  function setBarH() { document.documentElement.style.setProperty("--bar-h", els.contents.offsetHeight + "px"); }

  let toastTimer = null;
  function toast(msg) {
    if (!msg) return;
    els.toast.textContent = msg;
    placeToast();
    els.toast.classList.add("show");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(function () { els.toast.classList.remove("show"); }, 2600);
  }

  /* In a narrow window the toast (bottom centre) and the notice (bottom right) would meet: the toast goes above it */
  function placeToast() {
    els.toast.style.bottom = "";
    if (ud.notice.hidden) return;
    const t = els.toast.getBoundingClientRect(), n = ud.notice.getBoundingClientRect();
    if (t.right > n.left - 8 && t.left < n.right + 8) {
      els.toast.style.bottom = Math.round(document.documentElement.clientHeight - ud.notice.offsetTop + 12) + "px";
    }
  }

  function setOverlayMode(on) {
    els.app.inert = on;
    document.documentElement.classList.toggle("locked", on);
    /* A game starting (or the restart) takes the window: the update offer steps aside, the button by the version stays */
    if (on && ud.notice.classList.contains("is-update")) hideNotice();
  }

  /* Re-render without losing the keyboard's place: focus goes back to the same control */
  function keepFocus(fn) {
    const a = document.activeElement;
    let sel = null;
    if (a && a !== document.body && a.dataset) {
      if (a.id) sel = "#" + CSS.escape(a.id);
      else {
        const keys = [["open", "data-open"], ["fav", "data-fav"], ["play", "data-play"], ["tab", "data-tab"], ["load", "data-load"], ["action", "data-action"]];
        for (let i = 0; i < keys.length; i++) {
          if (a.dataset[keys[i][0]] != null) { sel = "[" + keys[i][1] + '="' + CSS.escape(a.dataset[keys[i][0]]) + '"]'; break; }
        }
        if (sel && a.classList.contains("card-open")) sel = ".card-open" + sel;
        else if (sel && a.classList.contains("card-fav")) sel = ".card-fav" + sel;
      }
    }
    fn();
    if (sel && (!document.activeElement || document.activeElement === document.body)) {
      const b = document.querySelector(sel);
      if (b) b.focus({ preventScroll: true });
    }
  }

  /* ───────── Library rendering ───────── */
  /* The groups for the current sort, with game counts — shared by the bar and the Sort list */
  function tabList() {
    const m = mode();
    const pool = lib.filter(function (g) { return !state.favOnly || g.fav; });
    const counts = new Map();
    pool.forEach(function (g) { const k = m.keyOf(g); counts.set(k, (counts.get(k) || 0) + 1); });
    /* Consoles always show; other modes hide empty groups (e.g. with Favorites on) unless selected */
    const groups = m.tabs().filter(function (t) {
      return state.sort === "console" || counts.get(t.key) || t.key === state.tab;
    }).map(function (t) { return Object.assign({}, t, { n: counts.get(t.key) || 0 }); });
    return [{ key: "all", label: "All", name: "All games", n: pool.length }].concat(groups);
  }

  function renderContents() {
    const m = mode();
    const tabs = tabList();
    els.rail.setAttribute("aria-label", "Filter by " + m.by);
    els.rail.innerHTML = tabs.map(function (t) {
      const n = t.n;
      return '<button type="button" class="sys-tab" data-tab="' + esc(t.key) + '" aria-pressed="' + (state.tab === t.key) + '" aria-label="' + esc(t.name) + ", " + n + (n === 1 ? " game" : " games") + '">' +
        (t.color ? '<span class="sw" style="--sys:' + t.color + '" aria-hidden="true"></span>' : "") +
        "<span>" + esc(t.label) + '</span><span class="n">' + n + "</span></button>";
    }).join("");
    els.sortSelect.value = state.sort;
    els.favToggle.setAttribute("aria-pressed", String(state.favOnly));
    els.favCount.textContent = lib.filter(function (g) { return g.fav; }).length;
    if (APP) {
      els.allToggle.setAttribute("aria-pressed", String(app.showAll));
      els.allCount.textContent = ALL.length;
    }
    renderIssue();
  }

  function renderFeature() {
    const rec = recentList();
    if (state.tab !== "all" || !rec.length) { els.feature.hidden = true; els.feature.innerHTML = ""; return; }
    const g = rec[0], s = sysOf(g);
    els.feature.hidden = false;
    els.feature.innerHTML =
      '<div class="feature-art" style="' + sysStyle(s) + '" data-cover="' + g.id + '" data-ctx="feature">' + artHTML(g, "feature") + "</div>" +
      '<div class="feature-copy">' +
        '<p class="eyebrow">Continue playing</p>' +
        '<h2 class="feature-title" id="feature-h">' + esc(g.title) + "</h2>" +
        '<p class="feature-meta">' + esc([s.name, g.year, g.dev].filter(Boolean).join(" · ")) + "</p>" +
        '<div class="stats">' +
          stat(RPx.fmtAgo(g.last), "Last played") +
          stat(g.mins ? RPx.fmtPlaytime(g.mins) : "None yet", "Time played") +
          (hasStates(g) ? stat(savesUsed(g) + " / 4", "Save slots") : stat(s.core || "—", "Emulator")) +
        "</div>" +
        '<div class="actions">' +
          (playable(g) ? '<button type="button" class="btn-play" data-play="' + g.id + '" aria-label="Play ' + esc(g.title) + '">' + icon("play") + "<span>Play</span></button>" : "") +
          '<button type="button" class="btn-line" data-open="' + g.id + '">View details</button>' +
        "</div>" +
      "</div>";
  }

  function cardHTML(g, showSys) {
    const s = sysOf(g);
    const missing = !playable(g);
    const status = g.unavailable ? "Not playable here" : missing ? "Not in your collection" : null;
    return '<li class="card' + (missing ? " is-missing" : "") + '">' +
      '<button type="button" class="card-open" data-open="' + g.id + '" aria-label="' + esc(g.title) + ", " + esc(s.short) + ", " + g.year + (status ? ", " + status.toLowerCase() : "") + '">' +
        '<span class="card-art" data-cover="' + g.id + '" data-ctx="card">' + artHTML(g, "card") + "</span>" +
      "</button>" +
      '<div class="card-foot od-row-top">' +
        '<div class="card-text od-fill" data-open="' + g.id + '">' +
          (function () {
            const label = state.sort === "franchise" ? esc(g.franchise)
              : state.sort === "recent" ? (g.last ? "Played " + esc(agoLower(g.last)) : "Never played")
              : "No. " + g.no;
            return showSys
              ? '<span class="card-no card-sys"><i class="sw" style="--sys:' + s.color + '" aria-hidden="true"></i><span class="od-truncate">' + esc(s.short) + " · " + label + "</span></span>"
              : '<span class="card-no od-truncate">' + label + "</span>";
          })() +
          '<span class="card-title od-clamp-2">' + esc(g.title) + "</span>" +
          '<span class="card-meta">' + esc(metaLine(g)) + "</span>" +
          (status
            ? '<span class="card-size is-status">' + esc(status) + "</span>"
            : '<span class="card-size"><span class="vh">Storage: </span>' + esc(RPx.fmtStorage(g)) + "</span>") +
        "</div>" +
        '<button type="button" class="card-fav od-fixed" data-fav="' + g.id + '" aria-pressed="' + !!g.fav + '" aria-label="Favorite ' + esc(g.title) + '">' + icon("star") + "</button>" +
      "</div>" +
    "</li>";
  }

  function consolesIn(list) {
    return SYS.filter(function (s) { return list.some(function (g) { return g.sys === s.id; }); })
      .map(function (s) { return s.short; }).join(", ");
  }

  function sectionHead(tab, list) {
    const n = list.length;
    const games = n + (n === 1 ? " game" : " games");
    if (!tab) {
      return '<header class="all-head"><h2 class="all-name" id="h-sec">' + (state.favOnly ? "Favorites" : "All games") + "</h2>" +
        '<p class="all-count">' + games + " · sorted by " + esc(mode().by) + "</p></header>";
    }
    if (state.sort === "console") {
      /* A console keeps its own colour band: "Section 01 · Nintendo, 1985" */
      const s = RPx.sysById[tab.key] || sysOf({ sys: tab.key });
      const idx = String(SYS.indexOf(s) + 1).padStart(2, "0");
      return '<header class="band" style="' + sysStyle(s) + '">' +
        '<div class="band-title"><p class="band-kicker">Section ' + idx + " · " + esc(s.maker) + (s.year ? ", " + s.year : "") + '</p><h2 class="band-name" id="h-sec">' + esc(s.name) + "</h2></div>" +
        '<dl class="band-facts"><div><dt>Games</dt><dd>' + n + "</dd></div><div><dt>Emulator</dt><dd>" + esc(s.core) + "</dd></div></dl>" +
      "</header>";
    }
    /* Every other grouping gets the same band in ink, labelled with what the group is */
    return '<header class="band band-ink">' +
      '<div class="band-title"><p class="band-kicker">' + esc(mode().kicker) + " · " + games + '</p><h2 class="band-name" id="h-sec">' + esc(tab.label) + "</h2></div>" +
      '<dl class="band-facts"><div><dt>Games</dt><dd>' + n + '</dd></div><div><dt>Consoles</dt><dd class="dd-wrap">' + esc(consolesIn(list)) + "</dd></div></dl>" +
    "</header>";
  }

  function renderSections() {
    const tab = currentTab();
    if (state.tab !== "all" && !tab) state.tab = "all";
    const list = flatVisible();
    /* Show the console on each card unless the whole grid is one console */
    const showSys = !(tab && state.sort === "console");
    els.sections.innerHTML = list.length
      ? '<section class="' + (tab ? "sys-section" : "all-section") + '" aria-labelledby="h-sec">' +
          sectionHead(tab, list) +
          '<ul class="cards">' + list.map(function (g) { return cardHTML(g, showSys); }).join("") + "</ul>" +
        "</section>"
      : "";
    els.empty.hidden = list.length > 0;
    if (!list.length) renderEmpty(); else els.empty.innerHTML = "";
  }

  function scanText() {
    return app.scan[1] ? "Checked " + app.scan[0] + " of " + app.scan[1] + " files in your games folder." : "Looking through your games folder.";
  }

  function renderEmpty() {
    if (APP && !lib.length) {
      /* Nothing in your collection (yet) */
      if (app.scanning) {
        els.empty.innerHTML =
          '<p class="eyebrow">Your collection</p>' +
          '<h2 class="empty-h">Loading your games…</h2>' +
          '<p class="empty-p" id="scanText">' + esc(scanText()) + "</p>";
        return;
      }
      els.empty.innerHTML =
        '<p class="eyebrow">Your collection</p>' +
        '<h2 class="empty-h">No games here yet</h2>' +
        '<p class="empty-p">Put your game files in the games folder, then look again. Retro-Pocket recognizes each game by its contents, so the file names don\'t matter.</p>' +
        '<div class="actions">' +
          '<button type="button" class="btn-play" data-action="open-roms">' + icon("folder") + "<span>Open games folder</span></button>" +
          '<button type="button" class="btn-line" data-action="rescan">' + icon("refresh") + "<span>Look again</span></button>" +
          '<button type="button" class="btn-line" data-action="toggle-all">' + icon("grid") + "<span>Browse the full catalog</span></button>" +
        "</div>";
      return;
    }
    const tab = currentTab();
    els.empty.innerHTML =
      '<p class="eyebrow">Favorites only</p>' +
      '<h2 class="empty-h">' + (tab ? "No favorites in “" + esc(tab.label) + "” yet" : "No favorites yet") + "</h2>" +
      '<p class="empty-p">Star a game to keep it here. Turn off “Favorites” to see the full catalog again.</p>' +
      '<div class="actions">' +
        '<button type="button" class="btn-play" data-action="fav-off">Show all games</button>' +
        (tab ? '<button type="button" class="btn-line" data-action="all-tab">All favorites</button>' : "") +
      "</div>";
  }

  function renderLibrary() {
    renderContents();
    renderFeature();
    renderSections();
  }

  function focusCard(id) {
    const target = id && (els.sections.querySelector('.card-open[data-open="' + id + '"]') || els.feature.querySelector('[data-open="' + id + '"]'));
    if (target) { target.focus({ preventScroll: true }); return; }
    const fallback = els.empty.hidden ? els.rail.querySelector('[aria-pressed="true"]') : els.empty.querySelector("button");
    if (fallback) fallback.focus({ preventScroll: true });
  }

  /* ───────── Filters ───────── */
  function showLibraryView() {
    state.view = "library";
    state.openId = null;
    els.spread.hidden = true;
    hideNotesPage();
    els.library.hidden = false;
  }

  function scrollToLibraryTop(fromSpread) {
    const libTop = els.library.getBoundingClientRect().top + window.scrollY;
    const target = Math.max(0, libTop - (getComputedStyle(els.contents).position === "sticky" ? els.contents.offsetHeight : 0));
    if (fromSpread || window.scrollY > target) window.scrollTo(0, fromSpread ? 0 : target);
  }
  function tabButton(key) {
    return Array.prototype.find.call(els.rail.querySelectorAll("[data-tab]"), function (b) { return b.dataset.tab === key; }) || null;
  }

  function setTab(key) {
    const fromSpread = state.view !== "library";
    state.tab = key;
    if (fromSpread) showLibraryView();
    renderLibrary();
    scrollToLibraryTop(fromSpread);
    const b = tabButton(key);
    if (b) { b.focus({ preventScroll: true }); b.scrollIntoView({ block: "nearest", inline: "nearest" }); }
  }

  /* ── Sort list: clicking "Sort" lists every group for the current sort ── */
  function renderGroupMenu() {
    const tabs = tabList();
    const label = els.sortSelect.options[els.sortSelect.selectedIndex].text;
    els.groupMenu.innerHTML =
      '<p class="gm-head" role="presentation">' + esc(label) + " · " + (tabs.length - 1) + " groups</p>" +
      tabs.map(function (t) {
        return '<button type="button" class="gm-item" role="menuitemradio" data-pick-tab="' + esc(t.key) + '" aria-checked="' + (state.tab === t.key) + '" tabindex="-1">' +
          (t.color ? '<span class="sw" style="--sys:' + t.color + '" aria-hidden="true"></span>' : "") +
          '<span class="gm-label od-truncate">' + esc(state.sort === "console" && t.key !== "all" && t.name !== t.label ? t.label + " — " + t.name : t.label) + "</span>" +
          '<span class="gm-n">' + t.n + "</span>" +
        "</button>";
      }).join("");
  }
  function menuItems() { return Array.prototype.slice.call(els.groupMenu.querySelectorAll(".gm-item")); }
  function openGroupMenu() {
    renderGroupMenu();
    els.groupMenu.hidden = false;
    els.groupBtn.setAttribute("aria-expanded", "true");
    const items = menuItems();
    const cur = items.find(function (b) { return b.getAttribute("aria-checked") === "true"; }) || items[0];
    if (cur) { cur.focus(); cur.scrollIntoView({ block: "nearest" }); }
  }
  function closeGroupMenu(returnFocus) {
    if (els.groupMenu.hidden) return;
    els.groupMenu.hidden = true;
    els.groupBtn.setAttribute("aria-expanded", "false");
    if (returnFocus) els.groupBtn.focus();
  }
  els.groupBtn.addEventListener("click", function () {
    if (els.groupMenu.hidden) openGroupMenu(); else closeGroupMenu(true);
  });
  els.groupMenu.addEventListener("click", function (e) {
    const b = e.target.closest("[data-pick-tab]");
    if (!b) return;
    e.stopPropagation();
    const key = b.dataset.pickTab;
    closeGroupMenu(false);
    setTab(key);
    els.groupBtn.focus({ preventScroll: true });
  });
  els.groupMenu.addEventListener("keydown", function (e) {
    const items = menuItems();
    const i = items.indexOf(document.activeElement);
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      const n = e.key === "ArrowDown" ? (i + 1) % items.length : (i - 1 + items.length) % items.length;
      items[i === -1 ? 0 : n].focus();
    } else if (e.key === "Home" || e.key === "End") {
      e.preventDefault();
      items[e.key === "Home" ? 0 : items.length - 1].focus();
    } else if (e.key === "Escape") {
      e.preventDefault();
      e.stopPropagation();
      closeGroupMenu(true);
    } else if (e.key === "Tab") {
      closeGroupMenu(false);
    }
  });
  document.addEventListener("pointerdown", function (e) {
    if (!els.groupMenu.hidden && !e.target.closest("#sortGroup")) closeGroupMenu(false);
  });

  /* Changing the sort swaps the bar's tabs to that sort's groups and starts again at "All" */
  function setSort(key) {
    closeGroupMenu(false);
    state.sort = MODES[key] ? key : "console";
    state.tab = "all";
    els.rail.scrollLeft = 0;
    if (state.view === "spread") { renderContents(); renderSpread(); }
    else if (state.view === "notes") { renderContents(); }
    else { renderLibrary(); scrollToLibraryTop(false); }
  }
  els.sortSelect.addEventListener("change", function () { setSort(els.sortSelect.value); });

  /* System tabs: a vertical mouse wheel scrolls the row sideways when it overflows */
  els.rail.addEventListener("wheel", function (e) {
    if (els.rail.scrollWidth <= els.rail.clientWidth) return;
    if (Math.abs(e.deltaY) <= Math.abs(e.deltaX)) return;
    els.rail.scrollLeft += e.deltaY;
    e.preventDefault();
  }, { passive: false });

  function toggleFavOnly(force) {
    state.favOnly = typeof force === "boolean" ? force : !state.favOnly;
    const fromSpread = state.view !== "library";
    if (fromSpread) showLibraryView();
    renderLibrary();
    if (fromSpread) window.scrollTo(0, 0);
  }

  /* App: your collection, or the whole catalogue (what isn't yours is dimmed, and can't start) */
  function toggleAll(force) {
    if (!APP) return;
    app.showAll = typeof force === "boolean" ? force : !app.showAll;
    RPApp.post("view", { all: app.showAll }).catch(function () { /* still applies for this run */ });
    usePool();
    state.tab = "all";
    els.rail.scrollLeft = 0;
    const fromSpread = state.view !== "library";
    if (fromSpread) showLibraryView();
    renderLibrary();
    if (fromSpread) window.scrollTo(0, 0); else scrollToLibraryTop(false);
    els.allToggle.focus({ preventScroll: true });
  }

  function toggleFav(id, origin) {
    const g = byId.get(id);
    if (!g) return;
    g.fav = !g.fav;
    if (APP) {
      RPApp.post("favorite", { id: id, fav: g.fav }).catch(function () {
        toast("Couldn't save that favorite. Try again in a moment.");
      });
    }
    toast(g.fav ? "Added " + g.title + " to favorites" : "Removed " + g.title + " from favorites");
    if (state.view === "spread") {
      renderContents();
      renderSpread();
      const b = document.getElementById("sp-fav");
      if (b) b.focus({ preventScroll: true });
      return;
    }
    const y = window.scrollY;
    renderLibrary();
    window.scrollTo(0, y);
    if (origin === "card") {
      const again = els.sections.querySelector('[data-fav="' + id + '"]');
      if (again) { again.focus({ preventScroll: true }); return; }
      focusCard(null);
    }
  }

  /* ───────── Spread (game page) ───────── */
  function spreadContext(id) {
    const list = flatVisible();
    return list.some(function (g) { return g.id === id; }) ? list : sortList(lib);
  }

  function fact(label, value) { return '<div class="fact"><dt>' + esc(label) + "</dt><dd>" + esc(value) + "</dd></div>"; }
  function slotRow(d, i, canLoad) {
    return '<li class="slot' + (d ? "" : " is-empty") + '">' +
      '<span class="slot-n">Slot ' + (i + 1) + "</span>" +
      '<span class="slot-s">' + (d ? "Saved " + esc(agoLower(d)) : "Empty") + "</span>" +
      (d && canLoad ? '<button type="button" class="btn-small" data-load="' + i + '" aria-label="Load slot ' + (i + 1) + '">Load</button>' : '<span aria-hidden="true"></span>') +
    "</li>";
  }

  function renderSpread() {
    const g = byId.get(state.openId);
    if (!g) return;
    const s = sysOf(g);
    const ctx = spreadContext(g.id);
    const i = ctx.findIndex(function (x) { return x.id === g.id; });
    els.spPos.textContent = (i + 1) + " / " + ctx.length;
    els.spArt.setAttribute("style", sysStyle(s));
    setArt(els.spArt, g, "spread");
    const canPlay = playable(g);
    const states = canPlay && hasStates(g);
    let note = "";
    if (!canPlay) {
      note = g.unavailable
        ? '<div class="spread-note"><p class="spread-note-h">Not playable here</p><p class="spread-note-p">' + esc(g.unavailable) + "</p></div>"
        : '<div class="spread-note"><p class="spread-note-h">Not in your collection</p>' +
          '<p class="spread-note-p">Put this game\'s file in your games folder and it shows up in your collection, ready to play. Any release listed for it works.</p>' +
          '<div class="actions"><button type="button" class="btn-line" data-action="open-roms">' + icon("folder") + "<span>Open games folder</span></button></div></div>";
    }
    let saves = "";
    if (states) {
      saves = '<section class="block" aria-labelledby="saves-h"><h2 class="block-h" id="saves-h">Save states</h2>' +
        '<ol class="slots">' + g.saves.map(function (d, n) { return slotRow(d, n, true); }).join("") + "</ol>" +
        '<p class="hint">' + (APP ? "Save while you play: open the Menu in this window (Esc)." : "Save while playing from the in-game menu (Esc).") + "</p>" +
      "</section>";
    } else if (canPlay) {
      saves = '<section class="block" aria-labelledby="saves-h"><h2 class="block-h" id="saves-h">Save states</h2>' +
        '<p class="hint hint-lead">' + esc(s.core) + " keeps its own save states: use its menu while you play. The game's own saves are kept for you either way.</p>" +
      "</section>";
    }
    els.spCopy.innerHTML =
      '<p class="kicker"><span class="chip" style="' + sysStyle(s) + '">' + esc(s.short) + '</span><span class="kicker-no">No. ' + g.no + "</span></p>" +
      '<h1 class="spread-title" id="sp-title" tabindex="-1">' + esc(g.title) + "</h1>" +
      '<p class="byline">' + esc([g.dev, g.year].filter(Boolean).join(", ")) + (g.genre ? " · " + esc(g.genre) : "") + "</p>" +
      '<div class="actions">' +
        (canPlay ? '<button type="button" class="btn-play btn-play-lg" data-play="' + g.id + '" aria-label="Play ' + esc(g.title) + '" aria-keyshortcuts="P">' + icon("play") + '<span>Play</span><kbd class="kbd" aria-hidden="true">P</kbd></button>' : "") +
        (canPlay && APP && g.online ? '<button type="button" class="btn-line" id="sp-online" data-action="online-open" aria-keyshortcuts="O">' + icon("online") + "<span>Play online</span></button>" : "") +
        '<button type="button" class="btn-line fav-toggle" id="sp-fav" data-fav="' + g.id + '" aria-pressed="' + !!g.fav + '" aria-keyshortcuts="F">' + icon("star") + "<span>Favorite</span></button>" +
      "</div>" +
      note +
      '<div class="stats">' +
        stat(g.mins ? RPx.fmtPlaytime(g.mins) : "None yet", "Time played") +
        stat(RPx.fmtAgo(g.last), "Last played") +
        (states ? stat(savesUsed(g) + " / 4", "Save slots") : stat(g.players || "1", "Players")) +
      "</div>" +
      '<section class="block" aria-labelledby="facts-h"><h2 class="block-h" id="facts-h">Details</h2><dl class="facts">' +
        fact("System", s.name) + fact("Released", String(g.year)) + (g.dev ? fact("Developer", g.dev) : "") + fact("Series", g.franchise) + (g.genre ? fact("Genre", g.genre) : "") +
        fact("Players", g.players || "1") +
        (g.bytes ? fact("Storage", RPx.fmtStorage(g) + (/disc/i.test(g.size || "") ? " · " + g.size : "")) : "") +
        fact("Emulator", s.core || "—") +
        (g.release ? fact("Your copy", g.release) : "") +
      "</dl></section>" +
      saves;
    document.title = g.title + " — Retro-Pocket Catalog";
  }

  function openSpread(id) {
    if (!byId.has(id)) return;
    if (state.view === "library") state.libScrollY = window.scrollY;
    state.openId = id;
    state.view = "spread";
    els.library.hidden = true;
    hideNotesPage();
    els.spread.hidden = false;
    renderSpread();
    window.scrollTo(0, 0);
    const t = document.getElementById("sp-title");
    if (t) t.focus({ preventScroll: true });
  }

  function closeSpread() {
    const id = state.openId;
    showLibraryView();
    renderLibrary();
    document.title = "Retro-Pocket";
    window.scrollTo(0, state.libScrollY);
    focusCard(id);
  }

  function stepSpread(d) {
    const ctx = spreadContext(state.openId);
    if (!ctx.length) return;
    const i = ctx.findIndex(function (x) { return x.id === state.openId; });
    const next = ctx[(i + d + ctx.length) % ctx.length];
    const a = document.activeElement;
    const keepFocusHere = a && a.dataset && (a.dataset.action === "prev" || a.dataset.action === "next");
    state.openId = next.id;
    renderSpread();
    if (window.scrollY > 0 && window.matchMedia("(max-width: 1023px)").matches) window.scrollTo(0, 0);
    if (!keepFocusHere) { const t = document.getElementById("sp-title"); if (t) t.focus({ preventScroll: true }); }
  }

  /* ───────── Search palette ───────── */
  function openPalette() {
    if (els.palette.open) return;
    state.palReturn = document.activeElement;
    els.palQ.value = "";
    state.palIndex = 0;
    renderPalette();
    els.palette.showModal();
    els.palQ.focus();
  }

  function renderPalette() {
    const q = els.palQ.value;
    let res;
    if (!q.trim()) {
      res = recentList().slice(0, 6);
      els.palCaption.textContent = "Recently played";
    } else {
      res = lib.filter(function (g) { return RPx.matches(g, q); }).sort(byTitle);
      els.palCaption.textContent = res.length + (res.length === 1 ? " game" : " games");
    }
    state.palResults = res;
    if (state.palIndex >= res.length) state.palIndex = 0;
    els.palList.innerHTML = res.map(function (g, i) {
      const s = sysOf(g);
      return '<li role="option" class="pal-opt" id="pal-opt-' + g.id + '" data-pick="' + g.id + '" aria-selected="' + (i === state.palIndex) + '">' +
        '<span class="thumb" data-cover="' + g.id + '" data-ctx="thumb">' + artHTML(g, "thumb") + "</span>" +
        '<span class="pal-text"><span class="pal-title od-truncate">' + esc(g.title) + '</span><span class="pal-meta">' + esc([s.short, g.year, g.dev].filter(Boolean).join(" · ")) + "</span></span>" +
        '<span class="pal-tag">' + (g.last ? esc(RPx.fmtAgo(g.last)) : "") + "</span>" +
      "</li>";
    }).join("");
    els.palList.hidden = !res.length;
    els.palEmpty.hidden = !!res.length;
    if (!res.length) {
      els.palEmptyText.textContent = !q.trim()
        ? "Nothing played yet. Type to search by title, system, year or series."
        : APP
          ? "No games match “" + q.trim() + "”. Try a system like GBA, a year like 1998, or a series like Zelda." + (app.showAll ? "" : " To search every game, turn on Full catalog.")
          : "No games match “" + q.trim() + "”. Try a system like SNES, a year like 1994, or a developer like Capcom.";
      els.palQ.removeAttribute("aria-activedescendant");
    } else {
      els.palQ.setAttribute("aria-activedescendant", "pal-opt-" + res[state.palIndex].id);
    }
  }

  function movePal(d) {
    const n = state.palResults.length;
    if (!n) return;
    state.palIndex = (state.palIndex + d + n) % n;
    els.palList.querySelectorAll(".pal-opt").forEach(function (o, i) { o.setAttribute("aria-selected", String(i === state.palIndex)); });
    const cur = els.palList.children[state.palIndex];
    els.palQ.setAttribute("aria-activedescendant", cur.id);
    cur.scrollIntoView({ block: "nearest" });
  }

  function pickPal(id) {
    state.palReturn = null;
    els.palette.close();
    openSpread(id);
  }

  els.palQ.addEventListener("input", function () { state.palIndex = 0; renderPalette(); });
  els.palQ.addEventListener("keydown", function (e) {
    if (e.key === "ArrowDown") { e.preventDefault(); movePal(1); }
    else if (e.key === "ArrowUp") { e.preventDefault(); movePal(-1); }
    else if (e.key === "Enter") {
      e.preventDefault();
      const g = state.palResults[state.palIndex];
      if (g) pickPal(g.id);
    }
  });
  els.palList.addEventListener("click", function (e) {
    const o = e.target.closest("[data-pick]");
    if (o) pickPal(o.dataset.pick);
  });
  els.palList.addEventListener("pointermove", function (e) {
    const o = e.target.closest(".pal-opt");
    if (!o) return;
    const i = Array.prototype.indexOf.call(els.palList.children, o);
    if (i > -1 && i !== state.palIndex) movePal(i - state.palIndex);
  });
  els.palette.addEventListener("click", function (e) {
    const a = e.target.closest("[data-action]");
    if (!a) return;
    if (a.dataset.action === "pal-close") els.palette.close();
    if (a.dataset.action === "pal-clear") { els.palQ.value = ""; state.palIndex = 0; renderPalette(); els.palQ.focus(); }
  });
  els.palette.addEventListener("close", function () {
    const r = state.palReturn;
    state.palReturn = null;
    if (r && document.contains(r) && typeof r.focus === "function") r.focus({ preventScroll: true });
  });

  /* ───────── Launch → play → quit ─────────
     In the app, Play asks Retro Pocket to start the game, which opens in its own window. The
     launch screen stays until the game is up; then this window shows it's playing, keeps time,
     and its Menu (Esc) saves, loads, resets and quits. When the game's window closes, the time
     played is added and the library comes back. */
  let launchTimer = null;
  let tickTimer = null;

  function showLaunch(g, slot, waiting) {
    const s = sysOf(g);
    if (els.palette.open) els.palette.close();
    if (ol.dialog.open) ol.dialog.close();
    closeGroupMenu(false);
    els.launch.setAttribute("style", sysStyle(s));
    setArt(els.launchArt, g, "launch");
    els.launchEyebrow.textContent = slot == null ? "Starting" : "Loading slot " + (slot + 1);
    els.launchTitle.textContent = g.title;
    els.launchCore.textContent = s.core + " · " + s.name;
    els.launchCancel.disabled = false;
    els.launchCancel.textContent = "Cancel";
    const dur = RM.matches ? 250 : (waiting ? 4000 : 1200);
    els.launch.style.setProperty("--launch-dur", dur + "ms");
    els.launch.classList.toggle("is-waiting", !!waiting);
    els.launch.classList.remove("run");
    els.launch.hidden = false;
    setOverlayMode(true);
    void els.launch.offsetWidth;
    els.launch.classList.add("run");
    els.launchCancel.focus();
  }

  function startLaunch(id, slot) {
    const g = byId.get(id);
    if (!g) return;
    if (!APP) {
      state.launch = { id: id, slot: slot };
      showLaunch(g, slot, false);
      clearTimeout(launchTimer);
      launchTimer = setTimeout(enterGame, RM.matches ? 250 : 1200);
      return;
    }
    if (!playable(g)) return;
    if (state.launch || state.session || app.session) { toast("Close the game that is running first."); return; }
    state.launch = { id: id, slot: slot, cancelled: false };
    showLaunch(g, slot, true);
    RPApp.post("play", { id: id, slot: slot }).then(function (r) {
      const L = state.launch;
      if (!r.ok) {
        if (L && L.id === id && !app.session) hideLaunch(id);
        showNotice("error", "Couldn't start " + g.title, r.message || "");
        return;
      }
      if (L && L.cancelled) RPApp.post("stop", { force: true }).catch(function () {});
      applySession(r.session);
    }).catch(function (err) {
      if (!app.session) hideLaunch(id);
      showNotice("error", "Couldn't start " + g.title, err.message);
    });
  }

  function hideLaunch(id) {
    clearTimeout(launchTimer);
    state.launch = null;
    els.launch.hidden = true;
    els.launch.classList.remove("run", "is-waiting");
    if (els.ingame.hidden) {
      setOverlayMode(false);
      returnFocusToGame(id);
    }
  }

  function returnFocusToGame(id) {
    if (state.view === "spread") {
      const p = els.spCopy.querySelector("[data-play]");
      if (p) { p.focus({ preventScroll: true }); return; }
    }
    const f = els.feature.querySelector('[data-play="' + id + '"]');
    if (f) { f.focus({ preventScroll: true }); return; }
    focusCard(id);
  }

  function cancelLaunch() {
    if (APP) {
      /* Stop the game while it starts; the launch screen goes when it has */
      const L = state.launch;
      if (L) L.cancelled = true;
      els.launchCancel.disabled = true;
      els.launchCancel.textContent = "Stopping…";
      if (app.session) RPApp.post("stop", { force: true }).catch(function () {});
      return;
    }
    clearTimeout(launchTimer);
    const id = state.launch && state.launch.id;
    state.launch = null;
    els.launch.hidden = true;
    els.launch.classList.remove("run");
    setOverlayMode(false);
    returnFocusToGame(id);
  }

  function pad2(n) { return String(n).padStart(2, "0"); }
  function tick() {
    if (!state.session) return;
    const ms = Math.max(0, Date.now() - state.session.start);
    const mins = Math.floor(ms / 60000);
    els.igTimer.textContent = (mins >= 60 ? Math.floor(mins / 60) + ":" + pad2(mins % 60) : pad2(mins)) + ":" + pad2(Math.floor(ms / 1000) % 60);
  }

  /* The app's session, from Play or a poll: the launch screen while it starts, then in-game */
  function applySession(s) {
    const prev = app.session;
    app.session = s || null;
    if (!s) {
      if (prev || state.session || state.launch) endGame(prev);
      return;
    }
    const g = byId.get(s.id);
    if (!g) return;
    if (!state.session && (s.phase === "starting" || (s.phase === "stopping" && state.launch))) {
      if (els.launch.hidden) { state.launch = state.launch || { id: s.id, slot: s.slot, cancelled: false }; showLaunch(g, s.slot, true); }
      return;
    }
    if (!state.session) enterGame(s);
    else syncGame(s);
  }

  function sessionSig(s) { return [s.phase, s.states, s.force, s.built_in, s.online].join("|"); }

  function enterGame(s) {
    if (!APP) {
      const L = state.launch;
      if (!L) return;
      state.launch = null;
      const g = byId.get(L.id), sy = sysOf(g);
      els.launch.hidden = true;
      els.launch.classList.remove("run");
      state.session = { id: g.id, start: Date.now() };
      els.igChip.setAttribute("style", sysStyle(sy));
      els.igChip.textContent = sy.short;
      els.igTitle.textContent = g.title;
      setArt(els.igArt, g, "ingame");
      els.igTimer.textContent = "00:00";
      els.ingame.hidden = false;
      clearInterval(tickTimer);
      tickTimer = setInterval(tick, 1000);
      els.igMenuBtn.focus();
      if (L.slot != null) toast("Loaded slot " + (L.slot + 1));
      return;
    }
    const g = byId.get(s.id), sy = sysOf(g);
    clearTimeout(launchTimer);
    state.launch = null;
    els.launch.hidden = true;
    els.launch.classList.remove("run", "is-waiting");
    state.session = { id: g.id, start: Date.now() - (s.elapsed || 0) * 1000 };
    els.igChip.setAttribute("style", sysStyle(sy));
    els.igChip.textContent = sy.short;
    els.igTitle.textContent = g.title;
    setArt(els.igArt, g, "ingame");
    app.sessionSig = "";
    renderIngame(s);
    tick();
    els.ingame.hidden = false;
    setOverlayMode(true);
    clearInterval(tickTimer);
    tickTimer = setInterval(tick, 1000);
    if (ol.dialog.open) ol.dialog.close();
    els.igMenuBtn.focus();
    if (s.slot != null && s.note) toast(s.note);
  }

  function renderIngame(s) {
    const sig = sessionSig(s);
    if (sig === app.sessionSig) return;
    app.sessionSig = sig;
    els.igCaption.textContent = s.phase === "stopping" ? "Closing the game…" : s.online ? "Playing online in its own window" : "Playing in its own window";
    const hint = s.phase === "stopping"
        ? (s.force ? "The game hasn't closed. Force close ends it now; anything not saved is lost." : "Waiting for the game's window to close.")
      : s.states ? "Open the Menu (Esc) for save states, reset and quitting."
      : s.online ? "Save states aren't available during online play."
      : !s.built_in ? s.emulator + " has its own menu for save states."
      : "The game is starting…";
    keepFocus(function () {
      els.igActions.innerHTML =
        '<p class="ig-hint">' + esc(hint) + "</p>" +
        '<div class="ig-buttons">' +
          (s.built_in && s.phase !== "stopping" ? '<button type="button" class="btn-ghost" data-action="ig-focus">' + icon("window") + "<span>Show the game</span></button>" : "") +
          (s.phase === "stopping"
            ? (s.force ? '<button type="button" class="btn-ghost" data-action="ig-force">' + icon("close") + "<span>Force close</span></button>" : "")
            : '<button type="button" class="btn-ghost" data-action="ig-quit">' + icon("quit") + "<span>Quit game</span></button>") +
        "</div>";
    });
    els.igActions.hidden = false;
    if (els.qmenu.open && state.qpane === "main" && !qBusy) keepFocus(function () { renderQPane("main"); });
  }

  function syncGame(s) {
    if (!state.session) return;
    const start = Date.now() - (s.elapsed || 0) * 1000;
    if (Math.abs(start - state.session.start) > 2000) state.session.start = start;
    renderIngame(s);
  }

  function endGame(prev) {
    const id = (state.session && state.session.id) || (state.launch && state.launch.id) || (prev && prev.id);
    clearInterval(tickTimer);
    clearTimeout(launchTimer);
    state.session = null;
    state.launch = null;
    app.sessionSig = "";
    qBusy = false;
    if (els.qmenu.open) els.qmenu.close();
    els.ingame.hidden = true;
    els.igActions.hidden = true;
    els.launch.hidden = true;
    els.launch.classList.remove("run", "is-waiting");
    setOverlayMode(!ud.restart.hidden);
    if (state.view === "spread") { renderContents(); renderSpread(); }
    else if (state.view === "library") { const y = window.scrollY; renderLibrary(); window.scrollTo(0, y); }
    returnFocusToGame(id);
  }

  /* Quick menu */
  let qBusy = false;
  function qItem(action, iconName, label, sub, opts) {
    opts = opts || {};
    return '<li><button type="button" class="qm-item" data-q="' + action + '"' +
      (opts.slot != null ? ' data-slot="' + opts.slot + '"' : "") +
      (opts.disabled ? ' aria-disabled="true"' : "") + ">" +
      icon(iconName) +
      '<span class="qm-text"><span class="qm-label">' + esc(label) + '</span><span class="qm-sub">' + esc(sub) + "</span></span>" +
    "</button></li>";
  }

  function qNote(s) {
    if (s.online) return "Save states aren't available during online play.";
    if (!s.built_in) return s.emulator + " has its own menu for save states.";
    if (s.states === null) return "Save states are ready once the game has started.";
    return "";
  }

  function renderQPane(p) {
    state.qpane = p;
    const g = byId.get(state.session.id);
    const s = app.session || {};
    const states = !APP || s.states === true;
    const used = states ? savesUsed(g) : 0;
    let html = "";
    if (p === "main" && !APP) {
      html = '<ul class="qm-list">' +
        qItem("resume", "play", "Resume", "Back to the game") +
        qItem("save", "save", "Save state", used + " of 4 slots used") +
        qItem("load", "load", "Load state", used ? used + (used === 1 ? " save" : " saves") + " available" : "No saves yet", { disabled: !used }) +
        qItem("reset", "reset", "Reset", "Restart from power-on") +
        '<li class="qm-sep" aria-hidden="true"></li>' +
        qItem("quit", "quit", "Quit to catalog", "Play time is added to the game") +
      "</ul>";
    } else if (p === "main") {
      const stopping = s.phase === "stopping";
      const note = states ? "" : qNote(s);
      html = '<ul class="qm-list">' +
        qItem("resume", "play", "Resume", s.built_in ? "Back to the game's window" : "Back to the game") +
        (states
          ? qItem("save", "save", "Save state", used + " of 4 slots used") +
            qItem("load", "load", "Load state", used ? used + (used === 1 ? " save" : " saves") + " available" : "No saves yet", { disabled: !used }) +
            qItem("reset", "reset", "Reset", "Restart from power-on")
          : "") +
        '<li class="qm-sep" aria-hidden="true"></li>' +
        (stopping
          ? qItem("quit", "quit", "Closing the game…", "Waiting for its window to close", { disabled: true }) +
            (s.force ? qItem("force", "close", "Force close", "Ends the game now · unsaved progress is lost") : "")
          : qItem("quit", "quit", "Quit to catalog", "Closes the game · play time is added to it")) +
      "</ul>" +
      (note ? '<p class="qm-note">' + esc(note) + "</p>" : "");
    } else if (p === "save") {
      html = '<ul class="qm-list">' +
        qItem("back", "back", "Back", APP ? "Menu" : "Pause menu") +
        '<li class="qm-sep" aria-hidden="true"></li>' +
        g.saves.map(function (d, i) {
          return qItem("save-slot", "save", "Slot " + (i + 1), d ? "Overwrite · saved " + agoLower(d) : "Empty", { slot: i });
        }).join("") +
      "</ul>";
    } else if (p === "load") {
      html = '<ul class="qm-list">' +
        qItem("back", "back", "Back", APP ? "Menu" : "Pause menu") +
        '<li class="qm-sep" aria-hidden="true"></li>' +
        g.saves.map(function (d, i) {
          return d ? qItem("load-slot", "load", "Slot " + (i + 1), "Saved " + agoLower(d), { slot: i }) : "";
        }).join("") +
      "</ul>";
    } else if (p === "reset") {
      html = '<p class="qm-confirm">Reset the game? Unsaved progress is lost.</p>' +
        '<div class="qm-actions">' +
          '<button type="button" class="btn-play btn-danger" data-q="reset-yes">Reset</button>' +
          '<button type="button" class="btn-line" data-q="back">Cancel</button>' +
        "</div>";
    } else if (p === "force") {
      html = '<p class="qm-confirm">Force close the game? Anything not saved is lost.</p>' +
        '<div class="qm-actions">' +
          '<button type="button" class="btn-play btn-danger" data-q="force-yes">Force close</button>' +
          '<button type="button" class="btn-line" data-q="back">Cancel</button>' +
        "</div>";
    }
    els.qmBody.innerHTML = html;
    els.qmTitle.textContent = { main: APP ? "Menu" : "Paused", save: "Save state", load: "Load state", reset: "Reset", force: "Force close" }[p];
  }

  function qFocusables() { return Array.prototype.slice.call(els.qmBody.querySelectorAll(".qm-item, .qm-actions button")); }
  function focusQ(selector) {
    const el = selector ? els.qmBody.querySelector(selector) : null;
    (el || qFocusables()[0] || els.qmBody).focus();
  }

  function openQMenu(pane) {
    if (!state.session || els.qmenu.open) return;
    els.qmGame.textContent = byId.get(state.session.id).title;
    els.qmStatus.textContent = "";
    renderQPane(pane || "main");
    els.qmenu.showModal();
    focusQ();
  }

  function resumeGame() {
    if (els.qmenu.open) els.qmenu.close();
    els.igMenuBtn.focus();
    if (APP && app.session && app.session.built_in && app.session.phase === "playing") {
      RPApp.post("player", { command: "focus" }).catch(function () {});
    }
  }

  /* Save, load or reset in the built-in player's window */
  function runCommand(command, slot) {
    if (qBusy) return;
    qBusy = true;
    els.qmStatus.textContent = { save: "Saving…", load: "Loading…", reset: "Resetting…" }[command];
    els.qmBody.querySelectorAll("button").forEach(function (b) { b.setAttribute("aria-disabled", "true"); });
    RPApp.post("player", { command: command, slot: slot }).then(function (r) {
      qBusy = false;
      const g = state.session && byId.get(state.session.id);
      if (g && Array.isArray(r.saves)) g.saves = r.saves.map(function (t) { return t ? new Date(t) : null; });
      const message = r.message || (r.ok ? "Done" : "That didn't work. Try again.");
      if (!els.qmenu.open || !state.session) { toast(message); return; }
      if (r.ok && command !== "save") { resumeGame(); toast(message); return; }
      renderQPane("main");
      els.qmStatus.textContent = message;
      focusQ('[data-q="resume"]');
    }).catch(function (err) {
      qBusy = false;
      if (!els.qmenu.open || !state.session) return;
      renderQPane("main");
      els.qmStatus.textContent = err.message;
      focusQ('[data-q="resume"]');
    });
  }

  function quitGame() {
    if (APP) {
      if (!app.session) return;
      RPApp.post("stop", { force: false }).then(function (r) {
        if (!r.ok) { if (els.qmenu.open) els.qmStatus.textContent = r.message; else toast(r.message); return; }
        if (r.session) { app.session = r.session; renderIngame(r.session); }
        if (els.qmenu.open) { renderQPane("main"); els.qmStatus.textContent = "Closing the game…"; focusQ('[data-q="resume"]'); }
      }).catch(function (err) { toast(err.message); });
      return;
    }
    const sess = state.session;
    if (!sess) return;
    const g = byId.get(sess.id);
    const added = Math.max(1, Math.round((Date.now() - sess.start) / 60000));
    g.mins += added;
    g.last = new Date();
    clearInterval(tickTimer);
    state.session = null;
    if (els.qmenu.open) els.qmenu.close();
    els.ingame.hidden = true;
    setOverlayMode(false);
    if (state.view === "spread") { renderContents(); renderSpread(); }
    else { const y = window.scrollY; renderLibrary(); window.scrollTo(0, y); }
    returnFocusToGame(g.id);
    toast("Added " + RPx.fmtPlaytime(added) + " to " + g.title);
  }

  els.qmenu.addEventListener("cancel", function (e) {
    e.preventDefault();
    if (state.qpane !== "main") { renderQPane("main"); focusQ(); }
    else resumeGame();
  });
  els.qmenu.addEventListener("close", function () {
    if (state.session && !els.ingame.hidden) els.igMenuBtn.focus();
  });
  els.qmenu.addEventListener("keydown", function (e) {
    if (e.key !== "ArrowDown" && e.key !== "ArrowUp") return;
    const items = qFocusables();
    if (!items.length) return;
    e.preventDefault();
    const i = items.indexOf(document.activeElement);
    const n = e.key === "ArrowDown" ? (i + 1) % items.length : (i - 1 + items.length) % items.length;
    items[i === -1 ? 0 : n].focus();
  });
  els.qmenu.addEventListener("click", function (e) {
    const b = e.target.closest("[data-q]");
    if (!b || !state.session) return;
    const g = byId.get(state.session.id);
    if (qBusy) return;
    if (b.getAttribute("aria-disabled") === "true") {
      if (b.dataset.q === "load") els.qmStatus.textContent = "No saves yet — save a state first.";
      return;
    }
    const slot = b.dataset.slot != null ? Number(b.dataset.slot) : null;
    switch (b.dataset.q) {
      case "resume": resumeGame(); break;
      case "save": case "load": case "reset":
        els.qmStatus.textContent = "";
        renderQPane(b.dataset.q); focusQ(); break;
      case "back": renderQPane("main"); focusQ(); break;
      case "save-slot":
        if (APP) { runCommand("save", slot); break; }
        g.saves[slot] = new Date();
        renderQPane("main");
        els.qmStatus.textContent = "Saved to slot " + (slot + 1);
        focusQ('[data-q="resume"]');
        break;
      case "load-slot":
        if (APP) { runCommand("load", slot); break; }
        resumeGame();
        toast("Loaded slot " + (slot + 1));
        break;
      case "reset-yes":
        if (APP) { runCommand("reset"); break; }
        resumeGame();
        toast("Game reset");
        break;
      case "quit": quitGame(); break;
      case "force": renderQPane("force"); focusQ(); break;
      case "force-yes":
        RPApp.post("stop", { force: true }).catch(function () {});
        renderQPane("main");
        els.qmStatus.textContent = "Ending the game…";
        focusQ('[data-q="resume"]');
        break;
    }
  });

  /* ───────── Online play (the app only) ─────────
     Host a room and send friends its invite code, or join a friend's room with theirs.
     Retro Pocket runs the room; this dialog shows it and passes on the choices. */
  const ol = { dialog: $("#online"), title: $("#olTitle"), body: $("#olBody"), close: $("#olClose"), view: null, key: "", returnFocus: null, busy: false };

  function olPost(action, extra) {
    if (ol.busy && action !== "close") return Promise.resolve(null);
    ol.busy = action !== "visible" && action !== "mode";
    const body = Object.assign({ action: action }, extra || {});
    return RPApp.post("online", body).then(function (r) {
      ol.busy = false;
      if (r.online !== undefined) applyOnline(r.online);
      if (!r.ok && r.message) olMessage(r.message);
      return r;
    }).catch(function (err) { ol.busy = false; olMessage(err.message); return null; });
  }

  function openOnline() {
    const g = byId.get(state.openId);
    if (!APP || !g || !g.online) return;
    ol.returnFocus = document.activeElement;
    RPApp.post("online", { action: "open", id: g.id }).then(function (r) {
      if (!r.ok) { showNotice("error", "Online play", r.message || ""); return; }
      applyOnline(r.online, true);
    }).catch(function (err) { showNotice("error", "Online play", err.message); });
  }

  function olMessage(text) {
    const m = document.getElementById("olMsg");
    if (m) m.textContent = text || "";
  }

  function memberRows(members) {
    return (members || []).map(function (m) {
      return '<li class="ol-member">' +
        '<span class="ol-m-name od-truncate">' + esc(m.name) + "</span>" +
        '<span class="ol-m-role">' + (m.host ? "Host" : esc(String(m.rtt)) + " ms") + "</span>" +
        '<span class="ol-m-detail' + (m.problem ? " is-problem" : "") + '">' + esc(m.problem || m.game || "") + "</span>" +
      "</li>";
    }).join("") || '<li class="ol-member ol-member-none"><span class="ol-m-detail">No one has joined yet.</span></li>';
  }

  function olRender(o) {
    const key = o.view + "|" + o.id;
    const fresh = key !== ol.key;
    ol.key = key;
    ol.title.textContent = o.title;
    ol.close.hidden = o.view === "hosting" || o.view === "joined";
    const B = ol.body;
    if (fresh) {
      if (o.view === "menu") {
        B.innerHTML =
          '<p class="ol-desc" id="olDesc"></p>' +
          '<div class="ol-fields">' +
            '<label class="ol-field"><span class="ol-label">Your name</span><input class="ol-input" id="olName" type="text" maxlength="24" autocomplete="off" spellcheck="false"></label>' +
            (o.modes.length > 1
              ? '<label class="ol-field"><span class="ol-label">Room</span><span class="select-wrap"><select id="olMode" aria-label="Room type">' +
                  o.modes.map(function (m) { return '<option value="' + esc(m.key) + '">' + esc(m.label) + "</option>"; }).join("") +
                '</select><span class="select-chev" aria-hidden="true">' + icon("down") + "</span></span></label>"
              : "") +
          "</div>" +
          (o.wfc_note && o.modes.length < 2 ? '<p class="ol-note">' + esc(o.wfc_note) + "</p>" : "") +
          '<div class="ol-row"><button type="button" class="btn-play" data-ol="host">' + icon("online") + '<span>Host a room</span></button><p class="ol-hint">Friends join with the invite code it shows.</p></div>' +
          '<div class="ol-join-block">' +
            '<label class="ol-field"><span class="ol-label">Join a friend\'s room</span>' +
              '<span class="ol-join"><input class="ol-input" id="olCode" type="text" maxlength="64" autocomplete="off" spellcheck="false" placeholder="Invite code">' +
              '<button type="button" class="btn-line" data-ol="join">Join</button></span></label>' +
          "</div>" +
          '<section class="ol-rooms" aria-labelledby="olRoomsH"><h3 class="ol-sub" id="olRoomsH">Rooms on your network</h3><ul class="ol-list" id="olRooms"></ul></section>' +
          '<p class="ol-message" id="olMsg" role="alert"></p>';
        document.getElementById("olName").value = o.name || "";
        const sel = document.getElementById("olMode");
        if (sel) sel.value = o.mode;
      } else if (o.view === "preparing") {
        B.innerHTML = '<div id="olPrep"></div><p class="ol-message" id="olMsg" role="alert"></p>' +
          '<div class="ol-actions"><button type="button" class="btn-line" data-ol="cancel">Cancel</button></div>';
      } else if (o.view === "joining") {
        B.innerHTML = '<p class="ol-desc">Connecting to the room…</p><p class="ol-message" id="olMsg" role="alert"></p>' +
          '<div class="ol-actions"><button type="button" class="btn-line" data-ol="cancel">Cancel</button></div>';
      } else if (o.view === "hosting") {
        B.innerHTML =
          '<p class="ol-desc" id="olDesc"></p>' +
          '<section class="ol-code" aria-labelledby="olCodeH">' +
            '<p class="ol-label" id="olCodeH">Invite code — send it only to your friends</p>' +
            '<div class="ol-code-row"><p class="ol-code-text" id="olCodeText"></p><button type="button" class="btn-small" data-ol="copy">' + icon("copy") + "<span>Copy</span></button></div>" +
          "</section>" +
          '<p class="ol-status" id="olStatus"></p>' +
          (o.macos ? '<p class="ol-note">If your Mac asks whether Retro Pocket may accept incoming connections, choose Allow.</p>' : "") +
          '<p class="ol-guide" id="olGuide"></p>' +
          '<div class="ol-problem" id="olProblem" hidden></div>' +
          '<section class="ol-players" aria-labelledby="olPlayersH"><div class="ol-players-head"><h3 class="ol-sub" id="olPlayersH">Players <span class="ol-count" id="olCount"></span></h3>' +
            '<label class="ol-check"><input type="checkbox" id="olVisible"><span>Visible on my network</span></label></div>' +
            '<ul class="ol-members" id="olMembers"></ul></section>' +
          '<ul class="ol-notes" id="olNotes"></ul>' +
          '<p class="ol-message" id="olMsg" role="alert"></p>' +
          '<div class="ol-actions" id="olActions"></div>';
      } else if (o.view === "joined") {
        B.innerHTML =
          '<p class="ol-desc" id="olRoomLine"></p>' +
          '<p class="ol-status" id="olStatus"></p>' +
          '<p class="ol-guide" id="olGuide"></p>' +
          '<section class="ol-players" aria-labelledby="olPlayersH"><div class="ol-players-head"><h3 class="ol-sub" id="olPlayersH">Players <span class="ol-count" id="olCount"></span></h3></div>' +
            '<ul class="ol-members" id="olMembers"></ul></section>' +
          '<p class="ol-message" id="olMsg" role="alert"></p>' +
          '<div class="ol-actions"><button type="button" class="btn-line" data-ol="leave">' + icon("quit") + "<span>Leave room</span></button></div>";
      }
    }
    /* The parts that change while it's open */
    const desc = document.getElementById("olDesc");
    if (desc) desc.textContent = o.description;
    if (o.view === "menu") {
      const rooms = document.getElementById("olRooms");
      const roomsKey = JSON.stringify(o.rooms);
      if (rooms.dataset.key !== roomsKey) {
        rooms.dataset.key = roomsKey;
        keepFocus(function () {
          rooms.innerHTML = o.rooms.length ? o.rooms.map(function (r, i) {
            return '<li><button type="button" class="ol-room" data-ol="room" data-index="' + i + '">' +
              '<span class="ol-room-name od-truncate">' + esc(r.name) + "</span>" +
              '<span class="ol-room-game od-truncate">' + esc(r.game) + (r.wfc ? " · Nintendo WFC" : "") + "</span>" +
              '<span class="ol-room-n">' + r.members + "/" + r.players + "</span></button></li>";
          }).join("") : '<li class="ol-none">None found yet. Rooms on your network show up here by themselves.</li>';
        });
      }
      const code = document.getElementById("olCode");
      code.placeholder = o.picked ? o.picked + "'s invite code" : "Invite code";
    } else if (o.view === "preparing") {
      const prep = document.getElementById("olPrep");
      const html = o.getting_ready
        ? '<p class="ol-desc">Getting ready…</p>'
        : '<p class="ol-sub">One-time setup for online play</p><p class="ol-desc">Windows will ask whether Retro Pocket may make changes to this computer. Choose Yes: it lets friends join the rooms you host, keeps the games you play together private to the room, and stops Windows asking about them. Windows asks only this once.</p>';
      if (prep.innerHTML !== html) prep.innerHTML = html;
    } else if (o.view === "hosting") {
      document.getElementById("olCodeText").textContent = o.code;
      const st = document.getElementById("olStatus");
      st.textContent = o.status;
      st.dataset.tone = o.tone;
      document.getElementById("olGuide").textContent = o.guide || "";
      const pr = document.getElementById("olProblem");
      pr.hidden = !o.problem;
      const prHTML = o.problem ? '<p>' + esc(o.problem.text) + "</p>" + (o.problem.fixable ? '<button type="button" class="btn-small" data-ol="setup">Set up</button>' : "") : "";
      if (pr.innerHTML !== prHTML) keepFocus(function () { pr.innerHTML = prHTML; });
      document.getElementById("olCount").textContent = (o.members || []).length + "/" + o.capacity;
      const vis = document.getElementById("olVisible");
      if (document.activeElement !== vis) vis.checked = !!o.visible;
      const mem = document.getElementById("olMembers");
      const memHTML = memberRows(o.members);
      if (mem.innerHTML !== memHTML) mem.innerHTML = memHTML;
      document.getElementById("olNotes").innerHTML = (o.notes || []).map(function (n) { return "<li>" + esc(n) + "</li>"; }).join("");
      const acts = document.getElementById("olActions");
      const playing = o.playing || o.room_playing;
      const actHTML =
        (playing ? '<p class="ol-wait">Playing…</p>'
          : o.ready ? '<button type="button" class="btn-play" data-ol="start">' + icon("play") + "<span>Start game</span></button>"
          : '<p class="ol-wait">Waiting for players…</p>') +
        '<button type="button" class="btn-line" data-ol="leave">' + icon("close") + "<span>Close room</span></button>";
      if (acts.innerHTML !== actHTML) keepFocus(function () { acts.innerHTML = actHTML; });
    } else if (o.view === "joined") {
      document.getElementById("olRoomLine").textContent = o.host + "'s room: " + o.game;
      const st = document.getElementById("olStatus");
      st.textContent = o.status;
      st.dataset.tone = o.tone;
      document.getElementById("olGuide").textContent = o.guide || "";
      document.getElementById("olCount").textContent = (o.members || []).length + "/" + o.capacity;
      const mem = document.getElementById("olMembers");
      const memHTML = memberRows(o.members);
      if (mem.innerHTML !== memHTML) mem.innerHTML = memHTML;
    }
    const msg = document.getElementById("olMsg");
    if (msg) msg.textContent = o.view === "joined" ? (o.error || o.message || "") : (o.message || "");
    if (fresh) {
      const first = o.view === "menu" ? document.getElementById("olName")
        : B.querySelector(".btn-play, .ol-actions button, button");
      if (first && ol.dialog.open) first.focus();
    }
  }

  function applyOnline(o, opening) {
    app.online = o || null;
    if (!o) {
      ol.key = "";
      if (ol.dialog.open) ol.dialog.close();
      return;
    }
    /* While its game runs, the room waits behind the game; it comes back when the game ends */
    if (state.session || state.launch || !ud.restart.hidden) {
      if (ol.dialog.open) ol.dialog.close();
      return;
    }
    if (!ol.dialog.open) {
      if (els.palette.open) els.palette.close();
      if (ud.dialog.open) ud.dialog.close();
      ol.key = "";
      olRender(o);
      ol.dialog.showModal();
      const first = o.view === "menu" ? document.getElementById("olName") : ol.body.querySelector(".btn-play, .ol-actions button, button");
      if (first) first.focus();
      return;
    }
    if (opening) ol.key = "";
    olRender(o);
  }

  function olName() { const n = document.getElementById("olName"); return n ? n.value : undefined; }
  function olCode() { const c = document.getElementById("olCode"); return c ? c.value : undefined; }

  function copyText(text) {
    function fallback() {
      const t = document.createElement("textarea");
      t.value = text;
      t.setAttribute("readonly", "");
      t.style.position = "fixed";
      t.style.opacity = "0";
      ol.dialog.appendChild(t);
      t.select();
      let ok = false;
      try { ok = document.execCommand("copy"); } catch (e) { ok = false; }
      t.remove();
      return ok;
    }
    if (navigator.clipboard && navigator.clipboard.writeText) {
      return navigator.clipboard.writeText(text).then(function () { return true; }, function () { return fallback(); });
    }
    return Promise.resolve(fallback());
  }

  ol.dialog.addEventListener("click", function (e) {
    const b = e.target.closest("[data-ol]");
    if (!b) return;
    const o = app.online;
    switch (b.dataset.ol) {
      case "close": olPost("close").then(function () { if (ol.returnFocus && document.contains(ol.returnFocus)) ol.returnFocus.focus({ preventScroll: true }); }); break;
      case "host": olPost("host", { name: olName(), mode: (document.getElementById("olMode") || {}).value || (o && o.mode) }); break;
      case "join": {
        const code = olCode();
        if (!code || !code.trim()) { olMessage(o && o.picked ? "Paste " + o.picked + "'s invite code to join their room." : "Paste the invite code the host sent you."); document.getElementById("olCode").focus(); break; }
        olPost("join", { name: olName(), code: code });
        break;
      }
      case "room": olPost("room", { name: olName(), code: olCode() || "", index: Number(b.dataset.index) }).then(function (r) {
        if (r && r.online && r.online.view === "menu") { const c = document.getElementById("olCode"); if (c) c.focus(); }
      }); break;
      case "cancel": case "leave": olPost("leave"); break;
      case "start": olPost("start"); break;
      case "setup": olPost("setup"); break;
      case "copy": {
        const code = o && o.code;
        if (!code) break;
        copyText(code).then(function (ok) { toast(ok ? "Invite code copied" : "Invite code: " + code); });
        break;
      }
    }
  });
  ol.dialog.addEventListener("change", function (e) {
    if (e.target.id === "olMode") olPost("mode", { mode: e.target.value });
    else if (e.target.id === "olVisible") olPost("visible", { visible: e.target.checked });
  });
  ol.dialog.addEventListener("keydown", function (e) {
    if (e.key !== "Enter" || !e.target.id) return;
    if (e.target.id === "olCode") { e.preventDefault(); ol.dialog.querySelector('[data-ol="join"]').click(); }
    else if (e.target.id === "olName") { e.preventDefault(); ol.dialog.querySelector('[data-ol="host"]').focus(); }
  });
  ol.dialog.addEventListener("cancel", function (e) {
    e.preventDefault();
    const o = app.online;
    if (!o) { ol.dialog.close(); return; }
    if (o.view === "menu") olPost("close");
    else if (o.view === "preparing" || o.view === "joining") olPost("leave");
    /* A room you host or joined closes with its own button */
  });

  /* ───────── Global click delegation ───────── */
  document.addEventListener("click", function (e) {
    const t = e.target;
    if (!(t instanceof Element)) return;
    if (els.palette.contains(t) || els.qmenu.contains(t) || ol.dialog.contains(t)) return;

    const tabB = t.closest("[data-tab]");
    if (tabB) { setTab(tabB.dataset.tab); return; }
    const favB = t.closest("[data-fav]");
    if (favB) { toggleFav(favB.dataset.fav, favB.id === "sp-fav" ? "spread" : "card"); return; }
    const playB = t.closest("[data-play]");
    if (playB) { startLaunch(playB.dataset.play, null); return; }
    const loadB = t.closest("[data-load]");
    if (loadB) { startLaunch(state.openId, Number(loadB.dataset.load)); return; }
    const act = t.closest("[data-action]");
    if (act) {
      switch (act.dataset.action) {
        case "open-search": openPalette(); break;
        case "toggle-favs": toggleFavOnly(); els.favToggle.focus({ preventScroll: true }); break;
        case "toggle-all": toggleAll(); break;
        case "toggle-theme": toggleTheme(); break;
        case "fav-off": toggleFavOnly(false); focusCard(null); break;
        case "all-tab": setTab("all"); break;
        case "back": closeSpread(); break;
        case "prev": stepSpread(-1); break;
        case "next": stepSpread(1); break;
        case "launch-cancel": cancelLaunch(); break;
        case "ig-menu": openQMenu(); break;
        case "ig-focus": RPApp.post("player", { command: "focus" }).catch(function () {}); break;
        case "ig-quit": quitGame(); break;
        case "ig-force": openQMenu("force"); break;
        case "update-open": openUpdate(false); break;
        case "update-now": runUpdate(); break;
        case "update-later": laterUpdate(); break;
        case "update-cancel": cancelUpdate(); break;
        case "update-retry": hideNotice(); openUpdate(true); break;
        case "notice-update": hideNotice(); openUpdate(true); break;
        case "notice-open":
          RPApp.post("open", { what: act.dataset.openWhat }).then(function (r) { if (!r.ok) toast(r.message); }).catch(function () {});
          break;
        case "notice-close": hideNotice(); break;
        case "open-notes": openNotes(); break;
        case "notes-back": closeNotes(); break;
        case "notes-retry": notesInfo.loaded = false; renderNotes(); loadNotes(true); break;
        case "online-open": openOnline(); break;
        case "open-roms":
          app.rescanOnFocus = true;
          RPApp.post("open", { what: "roms" }).then(function (r) { if (!r.ok) toast(r.message); }).catch(function () {});
          break;
        case "rescan":
          RPApp.post("rescan").then(function () { app.scanning = true; if (!lib.length) renderEmpty(); renderIssue(); }).catch(function () {});
          break;
      }
      return;
    }
    const open = t.closest("[data-open]");
    if (open) openSpread(open.dataset.open);
  });

  /* After opening the games folder, look for new games when this window comes back */
  window.addEventListener("focus", function () {
    if (!APP || !app.rescanOnFocus) return;
    app.rescanOnFocus = false;
    RPApp.post("rescan").catch(function () {});
  });

  function anyDialogOpen() { return els.palette.open || els.qmenu.open || ud.dialog.open || ol.dialog.open; }

  /* ───────── Keyboard ───────── */
  document.addEventListener("keydown", function (e) {
    const tag = e.target && e.target.tagName;
    const typing = tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT" || (e.target && e.target.isContentEditable);
    const mod = e.ctrlKey || e.metaKey || e.altKey;

    /* A window over the game (its menu, or the update's) takes its own Esc */
    if (state.session && !els.ingame.hidden) {
      if (e.key === "Escape" && !anyDialogOpen()) { e.preventDefault(); openQMenu(); }
      return;
    }
    if (!els.launch.hidden) {
      if (e.key === "Escape" && !anyDialogOpen()) { e.preventDefault(); cancelLaunch(); }
      return;
    }
    if (anyDialogOpen() || !ud.restart.hidden) return;

    if (typing) return;
    if (e.key === "/" && !mod) { e.preventDefault(); openPalette(); return; }

    if (state.view === "notes" && !mod && e.key === "Escape") { e.preventDefault(); closeNotes(); return; }

    if (state.view === "spread" && !mod) {
      if (e.key === "Escape") { e.preventDefault(); closeSpread(); }
      else if (e.key === "ArrowLeft") { e.preventDefault(); stepSpread(-1); }
      else if (e.key === "ArrowRight") { e.preventDefault(); stepSpread(1); }
      else if (e.key === "f" || e.key === "F") { e.preventDefault(); toggleFav(state.openId, "spread"); }
      else if (e.key === "p" || e.key === "P") {
        e.preventDefault();
        const g = byId.get(state.openId);
        if (g && playable(g)) startLaunch(state.openId, null);
      }
      else if ((e.key === "o" || e.key === "O") && APP) {
        const g = byId.get(state.openId);
        if (g && playable(g) && g.online) { e.preventDefault(); openOnline(); }
      }
    }
  });

  /* ───────── The app: follow Retro Pocket ─────────
     Every second or so (faster while something is under way), ask what changed: messages to
     show, the library, covers that arrived, the running game, updates and online play. */
  function handleEvents(list) {
    (list || []).forEach(function (ev) {
      if (ev.id <= app.after) return;
      app.after = ev.id;
      if (ev.kind === "toast") toast(ev.message);
      else showNotice(ev.kind === "error" ? "error" : "success", ev.title, ev.message, ev.action ? { action: ev.action } : null);
    });
  }

  function rerender() {
    keepFocus(function () {
      if (state.view === "library") { const y = window.scrollY; renderLibrary(); window.scrollTo(0, y); }
      else if (state.view === "spread") { renderContents(); renderSpread(); }
      else renderContents();
      if (els.palette.open) renderPalette();
    });
  }

  function reloadLibrary() {
    if (app.loadingLib) { app.libAgain = true; return; }
    app.loadingLib = true;
    RPApp.get("library").then(function (data) {
      useLibrary(data);
      rerender();
    }).catch(function () { /* the next poll tries again */ app.rev = -1; }).then(function () {
      app.loadingLib = false;
      if (app.libAgain) { app.libAgain = false; reloadLibrary(); }
    });
  }

  function fetchCovers() {
    if (app.coversBusy) return;
    app.coversBusy = true;
    RPApp.get("covers", { since: app.covers }).then(function (d) {
      app.covers = d.covers;
      (d.changed || []).forEach(function (c) {
        const g = byId.get(c.id);
        if (!g) return;
        g.cover = c.cover; g.w = c.w; g.h = c.h;
        patchCovers(g);
      });
    }).catch(function () {}).then(function () { app.coversBusy = false; });
  }

  function applyState(s) {
    handleEvents(s.events);
    if (s.rev !== app.rev && !app.loadingLib) reloadLibrary();
    else if (s.rev !== app.rev) app.libAgain = true;
    if (s.covers !== app.covers) fetchCovers();
    const scanning = !!s.scanning;
    const scanChanged = scanning !== app.scanning;
    app.scanning = scanning;
    app.scan = s.scan || [0, 0];
    if (scanChanged) renderIssue();
    if (!lib.length && state.view === "library") {
      if (scanChanged) renderEmpty();
      else { const st = document.getElementById("scanText"); if (st) st.textContent = scanText(); }
    }
    applySession(s.session);
    applyUpdate(s.update);
    applyOnline(s.online);
  }

  function pollSoon() {
    const u = app.update || {};
    const busy = !els.launch.hidden || (app.session && app.session.phase !== "playing") || u.state === "downloading" ||
      u.restarting || ol.dialog.open || app.scanning;
    return busy ? 450 : 1000;
  }

  function poll() {
    RPApp.get("state", { after: app.after }).then(applyState).catch(function () {
      /* Retro Pocket is busy or closing: try again */
    }).then(function () { setTimeout(poll, pollSoon()); });
  }

  /* ───────── Init ───────── */
  renderLibrary();
  setBarH();
  if ("ResizeObserver" in window) new ResizeObserver(setBarH).observe(els.contents);
  else window.addEventListener("resize", setBarH);

  if (APP) {
    if (BOOT.state) applyState(BOOT.state);
    setTimeout(poll, 600);
    /* Tell Retro Pocket the page is up, with its fonts (the start-up check reads this) */
    const FAMILIES = ["Anton", "Schibsted Grotesk", "Azeret Mono"];
    const fontsReady = document.fonts && document.fonts.load
      ? Promise.all(FAMILIES.map(function (f) {
          return document.fonts.load('16px "' + f + '"', "Retro-Pocket 1.0").then(function (faces) {
            return faces.length > 0 && faces.every(function (face) { return face.status === "loaded"; });
          }, function () { return false; });
        }))
      : Promise.resolve(FAMILIES.map(function () { return false; }));
    /* The start-up check also has a picture loaded the way covers are, straight from its place on disk */
    const coverReady = BOOT.probe && BOOT.probe.cover ? new Promise(function (resolve) {
      const img = new Image();
      const timer = setTimeout(function () { resolve(false); }, 10000);
      img.onload = function () { clearTimeout(timer); resolve(img.naturalWidth > 0); };
      img.onerror = function () { clearTimeout(timer); resolve(false); };
      img.src = BOOT.probe.cover;
    }) : Promise.resolve(null);
    Promise.all([fontsReady, coverReady]).then(function (results) {
      const loaded = results[0];
      const fonts = {};
      FAMILIES.forEach(function (f, i) { fonts[f] = !!loaded[i]; });
      return RPApp.post("ready", {
        fonts: fonts,
        cover: results[1],
        rendered: !!(els.sections.children.length || els.empty.innerHTML),
        games: ALL.length, listed: lib.length,
        errors: (RPApp.errors || []).slice(),
        size: [window.innerWidth, window.innerHeight],
        agent: navigator.userAgent
      });
    }).catch(function () { /* the app falls back to its classic window if it never hears */ });
  }
});
