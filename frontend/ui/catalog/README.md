# Retro-Pocket — Catalog UI

The library window of Retro Pocket, as plain HTML, CSS and JavaScript. There is no build step and there are no dependencies. The desktop app shows this page in the system's web view (`webui.py`), and every release carries it. Opened on its own (in a browser or the design tool), it runs as a mockup on its sample library, so the design can still be worked on here.

## What's in here

| Path | What it is |
|---|---|
| `index.html` | Page markup. `js/theme.js` picks the light or dark theme before first paint. |
| `css/catalog.css` | All styles. Colours, type and spacing are CSS variables at the top, with a dark theme under `:root[data-theme="dark"]`. |
| `css/fonts.css`, `fonts/` | Anton, Schibsted Grotesk and Azeret Mono, served from here (no Google Fonts), with their SIL Open Font License texts. |
| `js/backend.js` | The page's link to the app: `window.RPApp` (`app`, `boot`, `get`, `post`). |
| `js/catalog.js` | All UI behaviour: library, sorting and tabs, search, game pages, playing and the in-game menu, save states, online play, updates and patch notes. |
| `js/retro-pocket-data.js` | The mockup's sample library and the shared helpers it exposes as `window.RP`. |
| `img/` | The app icon: `retro-pocket.png` for the page, `retro-pocket.ico` for the Windows window (both drawn by `tools/app_icon.py`). |
| `assets/covers/` | The design tool's sample box art. Not in the repository or the builds (the artwork belongs to its publishers): with the folder missing, the mockup draws its covers. |

## How the app uses it

`webui.py` serves this folder from a small web server on `127.0.0.1`, under a random path, and opens it in a window with pywebview (Edge WebView2 on Windows, WebKit on macOS, WebKitGTK on Linux). Where there is no web view, the app opens its classic window instead.

- **At start:** the server fills in `<script id="rp-boot">` (the library, the version, the saved theme and a secret for requests) and `<meta name="app-version">`. With `#rp-boot` empty, `RPApp.app` is false and the page is the mockup.
- **Requests:** `RPApp.get(name)` and `RPApp.post(name, body)` go to `api/<name>` with the secret in a header. GET: `state` (polled about once a second: scan progress, events, the running game, updates, online play), `library`, `covers?since=`, `notes`. POST: `ready`, `error`, `favorite`, `theme`, `view`, `play`, `stop`, `player` (save, load, reset, focus), `update` (install, cancel), `online`, `open` (games folder, logs, releases page), `rescan`, `notes` (fetch again).
- **Covers:** `cover/<game id>` serves a game's own picture or downloaded box art; without one, the page draws a cover.
- **Patch notes:** the app reads the repository's GitHub releases. Each release's notes start with its part of `CHANGELOG.md` (a `## Title`, then `### New`, `### Improved` and `### Fixed` lists), which the release workflow copies in.
- **Ready check:** once its fonts have loaded, the page posts `ready` with what it drew and any errors. `app.py --check-ui` opens it in a hidden window and fails if a font, the library or the page itself has a problem. CI runs that check on every build.

## Changing the design

- Keep the ids and `data-action` attributes that `js/catalog.js` looks up, and `#rp-boot` and the `app-version` meta exactly as they are: the app finds them by their text.
- The app serves only `index.html` and the `css/`, `js/`, `fonts/` and `img/` folders, with a content security policy: no inline scripts, and nothing from other sites. Put new files in those folders.
- Run `.venv/Scripts/python -m unittest discover -s tests -p test_webui.py` after a change: it checks that everything the page loads is there and served.

## Good to know

- **Keyboard:**
  - `/` opens search.
  - On a game page, `← →` change game, `P` plays, `O` opens online play and `F` toggles favorite.
  - While a game runs, `Esc` opens the menu (save states, reset, quit).
  - On other pages, `Esc` goes back.
- **Saving state:** in the app, favorites, play time, the theme and the view are kept in `library-state.json` in Retro Pocket's data folder, and save states in each game's save folder. The mockup keeps them in memory, and the theme in `localStorage` under `rp-theme`.
