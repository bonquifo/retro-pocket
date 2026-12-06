/* Retro-Pocket — shared demo library used by every UI concept.
   Systems, titles, years, developers and ROM sizes are real.
   "core" names are EXAMPLE emulators — swap for the ones you actually bundle.
   Play history (fav, lastDays, mins, saves) is invented demo state.
   Cover art: libretro-thumbnails box art, see assets/covers/credits.json. */
(function () {
  const DAY = 86400000;

  const systems = [
    { id: "nes",  short: "NES",         name: "Nintendo Entertainment System", maker: "Nintendo",   year: 1985, color: "#F2555A", ink: "#140405", core: "Mesen" },
    { id: "snes", short: "SNES",        name: "Super Nintendo",                maker: "Nintendo",   year: 1991, color: "#9B8AFB", ink: "#0E0A24", core: "Snes9x" },
    { id: "n64",  short: "N64",         name: "Nintendo 64",                   maker: "Nintendo",   year: 1996, color: "#3DD68C", ink: "#04140C", core: "Mupen64Plus" },
    { id: "gb",   short: "Game Boy",    name: "Game Boy",                      maker: "Nintendo",   year: 1989, color: "#B5CC3E", ink: "#121604", core: "mGBA" },
    { id: "gba",  short: "GBA",         name: "Game Boy Advance",              maker: "Nintendo",   year: 2001, color: "#6E8BFF", ink: "#050A1F", core: "mGBA" },
    { id: "gen",  short: "Genesis",     name: "Sega Genesis",                  maker: "Sega",       year: 1989, color: "#22C3D6", ink: "#031417", core: "Genesis Plus GX" },
    { id: "ps1",  short: "PlayStation", name: "PlayStation",                   maker: "Sony",       year: 1995, color: "#F5A524", ink: "#1A0F00", core: "DuckStation" }
  ];

  // saves: 4 slots, each = days since saved, or null when empty
  // lastDays: days since last played, or null when never played
  const games = [
    { id: "smb3",        title: "Super Mario Bros. 3",                     sys: "nes",  year: 1990, dev: "Nintendo",            genre: "Platformer",       players: "1–2", size: "384 KB",  w: 359, h: 512, fav: true,  lastDays: 2,    mins: 312,  saves: [2, null, null, null] },
    { id: "zelda",       title: "The Legend of Zelda",                     sys: "nes",  year: 1987, dev: "Nintendo",            genre: "Action-adventure", players: "1",   size: "128 KB",  w: 359, h: 512, fav: false, lastDays: 40,   mins: 185,  saves: [40, null, null, null] },
    { id: "mm2",         title: "Mega Man 2",                              sys: "nes",  year: 1989, dev: "Capcom",              genre: "Action",           players: "1",   size: "256 KB",  w: 512, h: 731, fav: true,  lastDays: 6,    mins: 96,   saves: [6, null, null, null] },
    { id: "metroid",     title: "Metroid",                                 sys: "nes",  year: 1987, dev: "Nintendo",            genre: "Action-adventure", players: "1",   size: "128 KB",  w: 359, h: 512, fav: false, lastDays: null, mins: 0,    saves: [null, null, null, null] },
    { id: "castlevania", title: "Castlevania",                             sys: "nes",  year: 1987, dev: "Konami",              genre: "Action",           players: "1",   size: "128 KB",  w: 512, h: 731, fav: false, lastDays: 21,   mins: 44,   saves: [null, null, null, null] },

    { id: "smetroid",    title: "Super Metroid",                           sys: "snes", year: 1994, dev: "Nintendo",            genre: "Action-adventure", players: "1",   size: "3 MB",    w: 512, h: 357, fav: true,  lastDays: 0,    mins: 540,  saves: [0, 3, null, null] },
    { id: "alttp",       title: "The Legend of Zelda: A Link to the Past", sys: "snes", year: 1992, dev: "Nintendo",            genre: "Action-adventure", players: "1",   size: "1 MB",    w: 512, h: 357, fav: false, lastDays: 12,   mins: 420,  saves: [12, null, null, null] },
    { id: "chrono",      title: "Chrono Trigger",                          sys: "snes", year: 1995, dev: "Square",              genre: "RPG",              players: "1",   size: "4 MB",    w: 512, h: 364, fav: true,  lastDays: 1,    mins: 1830, saves: [1, 9, 30, null] },
    { id: "dkc",         title: "Donkey Kong Country",                     sys: "snes", year: 1994, dev: "Rare",                genre: "Platformer",       players: "1–2", size: "4 MB",    w: 512, h: 357, fav: false, lastDays: null, mins: 0,    saves: [null, null, null, null] },
    { id: "smw",         title: "Super Mario World",                       sys: "snes", year: 1991, dev: "Nintendo",            genre: "Platformer",       players: "1–2", size: "512 KB",  w: 512, h: 357, fav: false, lastDays: 4,    mins: 260,  saves: [4, null, null, null] },

    { id: "sm64",        title: "Super Mario 64",                          sys: "n64",  year: 1996, dev: "Nintendo",            genre: "Platformer",       players: "1",   size: "8 MB",    w: 512, h: 357, fav: false, lastDays: 9,    mins: 610,  saves: [9, null, null, null] },
    { id: "oot",         title: "The Legend of Zelda: Ocarina of Time",    sys: "n64",  year: 1998, dev: "Nintendo",            genre: "Action-adventure", players: "1",   size: "32 MB",   w: 512, h: 357, fav: true,  lastDays: 3,    mins: 1250, saves: [3, 11, null, null] },
    { id: "mk64",        title: "Mario Kart 64",                           sys: "n64",  year: 1997, dev: "Nintendo",            genre: "Racing",           players: "1–4", size: "12 MB",   w: 512, h: 357, fav: true,  lastDays: 0,    mins: 730,  saves: [null, null, null, null] },
    { id: "goldeneye",   title: "GoldenEye 007",                           sys: "n64",  year: 1997, dev: "Rare",                genre: "Shooter",          players: "1–4", size: "12 MB",   w: 512, h: 357, fav: false, lastDays: 15,   mins: 380,  saves: [15, null, null, null] },
    { id: "banjo",       title: "Banjo-Kazooie",                           sys: "n64",  year: 1998, dev: "Rare",                genre: "Platformer",       players: "1",   size: "16 MB",   w: 512, h: 357, fav: false, lastDays: null, mins: 0,    saves: [null, null, null, null] },

    { id: "tetris",      title: "Tetris",                                  sys: "gb",   year: 1989, dev: "Nintendo",            genre: "Puzzle",           players: "1–2", size: "32 KB",   w: 512, h: 512, fav: true,  lastDays: 1,    mins: 905,  saves: [null, null, null, null] },
    { id: "pkred",       title: "Pokémon Red Version",                     sys: "gb",   year: 1998, dev: "Game Freak",          genre: "RPG",              players: "1",   size: "1 MB",    w: 512, h: 512, fav: false, lastDays: 30,   mins: 2140, saves: [30, 31, null, null] },
    { id: "sml",         title: "Super Mario Land",                        sys: "gb",   year: 1989, dev: "Nintendo",            genre: "Platformer",       players: "1",   size: "64 KB",   w: 512, h: 512, fav: false, lastDays: null, mins: 0,    saves: [null, null, null, null] },
    { id: "kirby",       title: "Kirby's Dream Land",                      sys: "gb",   year: 1992, dev: "HAL Laboratory",      genre: "Platformer",       players: "1",   size: "256 KB",  w: 512, h: 512, fav: false, lastDays: 60,   mins: 55,   saves: [null, null, null, null] },

    { id: "mfusion",     title: "Metroid Fusion",                          sys: "gba",  year: 2002, dev: "Nintendo",            genre: "Action-adventure", players: "1",   size: "8 MB",    w: 512, h: 512, fav: false, lastDays: 5,    mins: 340,  saves: [5, null, null, null] },
    { id: "awars",       title: "Advance Wars",                            sys: "gba",  year: 2001, dev: "Intelligent Systems", genre: "Strategy",         players: "1–4", size: "8 MB",    w: 512, h: 510, fav: true,  lastDays: 2,    mins: 1120, saves: [2, 8, null, null] },
    { id: "emerald",     title: "Pokémon Emerald Version",                 sys: "gba",  year: 2005, dev: "Game Freak",          genre: "RPG",              players: "1",   size: "16 MB",   w: 512, h: 512, fav: false, lastDays: 18,   mins: 2900, saves: [18, null, null, null] },
    { id: "minish",      title: "The Legend of Zelda: The Minish Cap",     sys: "gba",  year: 2005, dev: "Capcom",              genre: "Action-adventure", players: "1",   size: "16 MB",   w: 512, h: 512, fav: false, lastDays: null, mins: 0,    saves: [null, null, null, null] },

    { id: "sonic2",      title: "Sonic the Hedgehog 2",                    sys: "gen",  year: 1992, dev: "Sega",                genre: "Platformer",       players: "1–2", size: "1 MB",    w: 512, h: 731, fav: true,  lastDays: 7,    mins: 210,  saves: [7, null, null, null] },
    { id: "sor2",        title: "Streets of Rage 2",                       sys: "gen",  year: 1993, dev: "Sega",                genre: "Beat 'em up",      players: "1–2", size: "2 MB",    w: 512, h: 713, fav: false, lastDays: 1,    mins: 150,  saves: [null, null, null, null] },
    { id: "gunstar",     title: "Gunstar Heroes",                          sys: "gen",  year: 1993, dev: "Treasure",            genre: "Action",           players: "1–2", size: "1 MB",    w: 512, h: 731, fav: false, lastDays: null, mins: 0,    saves: [null, null, null, null] },
    { id: "ps4",         title: "Phantasy Star IV",                        sys: "gen",  year: 1995, dev: "Sega",                genre: "RPG",              players: "1",   size: "3 MB",    w: 512, h: 731, fav: false, lastDays: 75,   mins: 480,  saves: [75, null, null, null] },

    { id: "sotn",        title: "Castlevania: Symphony of the Night",      sys: "ps1",  year: 1997, dev: "Konami",              genre: "Action-adventure", players: "1",   size: "1 disc",  w: 512, h: 512, fav: true,  lastDays: 8,    mins: 970,  saves: [8, 20, null, null] },
    { id: "crash",       title: "Crash Bandicoot",                         sys: "ps1",  year: 1996, dev: "Naughty Dog",         genre: "Platformer",       players: "1",   size: "1 disc",  w: 512, h: 512, fav: false, lastDays: 25,   mins: 200,  saves: [25, null, null, null] },
    { id: "ff7",         title: "Final Fantasy VII",                       sys: "ps1",  year: 1997, dev: "Square",              genre: "RPG",              players: "1",   size: "3 discs", w: 512, h: 512, fav: false, lastDays: 50,   mins: 3600, saves: [50, 51, 52, null] },
    { id: "spyro",       title: "Spyro the Dragon",                        sys: "ps1",  year: 1998, dev: "Insomniac Games",     genre: "Platformer",       players: "1",   size: "1 disc",  w: 512, h: 512, fav: false, lastDays: null, mins: 0,    saves: [null, null, null, null] }
  ];

  /* Storage on disk, in bytes.
     Cartridge games: the real ROM size from the list above.
     Disc games: image size varies by format (BIN/CUE, CHD…), so these are approximate.
       ff7  — PSX Data Center "approx. size on disc": 620 + 608 + 547 MB.
       sotn, crash, spyro — rough placeholders; replace with your real file sizes. */
  const KB = 1024, MB = 1024 * 1024, GB = 1024 * MB;
  const discBytes = { sotn: 550 * MB, crash: 450 * MB, ff7: (620 + 608 + 547) * MB, spyro: 500 * MB };
  function parseSize(s) {
    const m = /^([\d.]+)\s*(KB|MB|GB)$/i.exec(String(s).trim());
    if (!m) return null;
    return Math.round(parseFloat(m[1]) * { KB: KB, MB: MB, GB: GB }[m[2].toUpperCase()]);
  }
  function trimNum(n) { return n >= 100 ? String(Math.round(n)) : n.toFixed(1).replace(/\.0$/, ""); }
  /** "384 KB", "3 MB", "≈ 1.7 GB" — approximate sizes get a ≈ prefix. */
  function fmtStorage(game) {
    const b = game.bytes;
    if (!b) return "Unknown";
    const text = b >= GB ? trimNum(b / GB) + " GB" : b >= MB ? trimNum(b / MB) + " MB" : Math.round(b / KB) + " KB";
    return (game.approx ? "≈ " : "") + text;
  }

  /* Franchise / series each game belongs to (used for "sort by franchise"). */
  const franchiseById = {
    smb3: "Mario", smw: "Mario", sm64: "Mario", mk64: "Mario", sml: "Mario",
    zelda: "Zelda", alttp: "Zelda", oot: "Zelda", minish: "Zelda",
    metroid: "Metroid", smetroid: "Metroid", mfusion: "Metroid",
    castlevania: "Castlevania", sotn: "Castlevania",
    pkred: "Pokémon", emerald: "Pokémon",
    mm2: "Mega Man", chrono: "Chrono", dkc: "Donkey Kong", goldeneye: "James Bond",
    banjo: "Banjo-Kazooie", tetris: "Tetris", kirby: "Kirby", awars: "Advance Wars",
    sonic2: "Sonic the Hedgehog", sor2: "Streets of Rage", gunstar: "Gunstar Heroes",
    ps4: "Phantasy Star", crash: "Crash Bandicoot", ff7: "Final Fantasy", spyro: "Spyro"
  };

  const now = Date.now();
  const toDate = (d) => (d === null || d === undefined ? null : new Date(now - d * DAY - 3600000 * 2));

  /** Fresh, mutable copy of the library — each concept owns its own state. */
  function createLibrary() {
    return games.map((g) => ({
      ...g,
      cover: (window.RP_BASE || "") + "assets/covers/" + g.id + ".jpg",
      sortTitle: g.title.replace(/^The /, "").toLowerCase(),
      franchise: franchiseById[g.id] || g.title,
      bytes: discBytes[g.id] || parseSize(g.size),
      approx: Object.prototype.hasOwnProperty.call(discBytes, g.id),
      last: toDate(g.lastDays),
      saves: g.saves.map((s) => (s === null ? null : toDate(s)))
    }));
  }

  let sysById = Object.fromEntries(systems.map((s) => [s.id, s]));

  /** The app's systems in place of the sample ones (the app's library is in js/catalog.js). */
  function useSystems(list) {
    systems.splice(0, systems.length, ...list);
    sysById = Object.fromEntries(systems.map((s) => [s.id, s]));
    window.RP.sysById = sysById;
  }

  function fmtPlaytime(mins) {
    if (!mins) return "Not played yet";
    if (mins < 60) return mins + " min";
    const h = Math.floor(mins / 60), m = mins % 60;
    return m ? h + " h " + m + " min" : h + " h";
  }

  function fmtAgo(date) {
    if (!date) return "Never";
    const diff = Date.now() - date.getTime();
    if (diff < 60000) return "Just now";
    if (diff < 3600000) return Math.floor(diff / 60000) + " min ago";
    const days = Math.floor(diff / DAY);
    if (days === 0) return "Today";
    if (days === 1) return "Yesterday";
    if (days < 7) return days + " days ago";
    if (days < 14) return "Last week";
    if (days < 60) return Math.floor(days / 7) + " weeks ago";
    return Math.floor(days / 30) + " months ago";
  }

  function esc(str) {
    return String(str).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  }

  /** Same matching rule everywhere: every word of the query must appear in title, system, developer or genre. */
  function matches(game, query) {
    const q = query.trim().toLowerCase();
    if (!q) return true;
    const sys = sysById[game.sys] || { short: game.sys, name: game.sys };
    const hay = [game.title, game.title.normalize("NFD").replace(/[̀-ͯ]/g, ""), sys.short, sys.name, game.dev || "", game.genre || "", String(game.year), game.franchise || "", (game.franchise || "").normalize("NFD").replace(/[̀-ͯ]/g, "")].join(" ").toLowerCase();
    return q.normalize("NFD").replace(/[̀-ͯ]/g, "").split(/\s+/).every((word) => hay.includes(word));
  }

  window.RP = { systems, sysById, useSystems, createLibrary, fmtPlaytime, fmtAgo, fmtStorage, esc, matches };
})();
