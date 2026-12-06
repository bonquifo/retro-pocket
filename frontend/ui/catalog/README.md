# Retro-Pocket — Catalog UI

The library window of Retro Pocket, as plain HTML, CSS and JavaScript. There is no build step and there are no dependencies. The desktop app builds these screens into its own window (`webui.py`), and every release carries them. Opened on its own (in a browser or the design tool), the page runs as a mockup on its sample library, so the design can still be worked on here.

## What's in here

| Path | What it is |
|---|---|
| `index.html` | Page markup. `js/theme.js` picks the light or dark theme before first paint (and, in the app, sets the security policy). |
| `css/catalog.css` | All styles. Colours, type and spacing are CSS variables at the top, with a dark theme under `:root[data-theme="dark"]`. |
| `css/fonts.css`, `fonts/` | Anton, Schibsted Grotesk and Azeret Mono, loaded from here (no Google Fonts), with their SIL Open Font License texts. |
| `js/backend.js` | The page's link to the app: `window.RPApp` (`app`, `boot`, `get`, `post`, `start`). |
| `js/catalog.js` | All UI behaviour: library, sorting and tabs, search, game pages, playing and the in-game menu, save states, online play, updates and patch notes. |
| `js/retro-pocket-data.js` | The mockup's sample library and the shared helpers it exposes as `window.RP`. |
| `img/` | The app icon: `retro-pocket.png` for the page, `retro-pocket.ico` for the Windows window (both drawn by `tools/app_icon.py`). |
| `assets/covers/` | The design tool's sample box art. Not in the repository or the builds (the artwork belongs to its publishers): with the folder missing, the mockup draws its covers. |

## How the app uses it

`webui.py` builds this folder into Retro Pocket's own window with pywebview, which draws it with the system's web view (Edge WebView2 on Windows, WebKit on macOS, WebKitGTK on Linux). No browser opens and nothing is served: the window opens `index.html` straight from the app's files, as `index.html#app=1` (with `&theme=light` or `&theme=dark` once one is picked), and the page talks to the app in-process, through the web view's bridge to Python. Where there is no web view, the app opens its classic window instead.

- **At start:** with `#app=1`, `RPApp.app` is true: `js/backend.js` asks the app for `boot` (the library, the version, the saved theme), and `RPApp.start` then runs `js/catalog.js`. Without it, the page is the mockup and starts at once.
- **Requests:** `RPApp.get(name, query)` and `RPApp.post(name, body)` call the app's `window.pywebview.api.get` and `.post` (`Bridge` in `webui.py`), which answer `{data}` or `{error, status}`. GET: `boot`, `state` (polled about once a second: scan progress, events, the running game, updates, online play), `library`, `covers` (`since`), `notes`. POST: `ready`, `error`, `favorite`, `theme`, `view`, `play`, `stop`, `player` (save, load, reset, focus), `update` (install, cancel), `online`, `open` (games folder, logs, releases page), `rescan`, `notes` (fetch again).
- **Covers:** a game's own picture or downloaded box art is loaded straight from its file (a `file:` address); without one, the page draws a cover.
- **An app window, not a web page:** no context menu, no browser keys (reload, print, find, zoom), no zooming with Ctrl and the wheel or by pinching, no dragging pictures out, and nothing dropped on the window replaces the library.
- **Patch notes:** the app reads the repository's GitHub releases. Each release's notes start with its part of `CHANGELOG.md` (a `## Title`, then `### New`, `### Improved` and `### Fixed` lists), which the release workflow copies in.
- **Ready check:** once its fonts have loaded, the page posts `ready` with what it drew and any errors. `app.py --check-ui` opens it in a hidden window, with a test picture loaded the way covers are, and fails if a font, the picture, the library or the page itself has a problem. CI runs that check on every build.

## Changing the design

- Keep the ids and `data-action` attributes that `js/catalog.js` looks up, and keep `js/theme.js` the first script.
- In the app, the page runs under a content security policy (set by `js/theme.js`): the app's own files only, no inline scripts, and nothing from other sites. The builds carry `index.html` and the `css/`, `js/`, `fonts/` and `img/` folders: put new files in those folders.
- Run `.venv/Scripts/python -m unittest discover -s tests -p test_webui.py` after a change: it checks that everything the page loads is there.

## Good to know

- **Keyboard:**
  - `/` opens search.
  - On a game page, `← →` change game, `P` plays, `O` opens online play and `F` toggles favorite.
  - While a game runs, `Esc` opens the menu (save states, reset, quit).
  - On other pages, `Esc` goes back.
- **Saving state:** in the app, favorites, play time, the theme and the view are kept in `library-state.json` in Retro Pocket's data folder, and save states in each game's save folder. The mockup keeps them in memory, and the theme in `localStorage` under `rp-theme`.
