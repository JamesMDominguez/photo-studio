# Photo Editor (how it's put together)

For using the app, see "How to use Photo Studio.txt" one folder up.

- `server.py`: local server on 127.0.0.1:8771; makes previews, exports full-size photos, API, live updates.
- `render.py`: image rendering math (tone, colour, masks, portrait retouch, look pass, crop/straighten); matches `web/render.js`.
- `prepare.py`: scenes, starting edits, auto-crop, and Best Of suggestions for a shoot.
- `store.py`: each client's data in `.studio/studio.db` (SQLite). The only code that touches it; see "Data" below.
- `studio_cli.py`: inspect and update edits, Best Of, and backups from the command line.
- `segments.py`: mask outlines, portrait parts, lens blur layers, scene areas.
- `people.py`: who's who across a shoot.
- `editor.html` + `web/`: the editor page.
  - `web/render.js`: the live preview's math. It must match `render()` in `render.py`.
  - `web/ui.js`: reusable UI primitives (snackbar, M3 Expressive shapes, springs, loaders, custom sliders, dialogs).
  - `web/app.js`: pages, editing, masks, people, and live updates.
  - `web/editor.css`: styles.
- `*.swift` → `bin/`: small tools using Apple's on-device Vision and Core ML (built by "Start Photo Studio.command").
- `models/`: Apple's Depth Anything V2 and DETR models (downloaded, not in git).

## After changing anything

```
checks/check.sh
```

It checks syntax (including two things with the same name, which stops the editor page from loading) and that the preview matches the export for plain edits, masks, portrait retouch, scene areas and lens blur. Open pages update by themselves (like a web dev server's hot reload): style changes are swapped in, page and script changes reload in place (same client, photo, tab), and server code changes restart the server once the new code compiles and nothing is running (Prepare, Clean up, an export). A change with a mistake isn't loaded; the page says so. See `watch_code()` in server.py.

Client photos, edits and caches live in `../Clients/` and are never in git.

## Data

Each client: `Clients/<client>/Originals` (photos, never changed), `Exports`, and `.studio/`:
- `studio.db`: everything precious (edits, Best Of, Signature, groups, notes, Set aside, Clean up
  choices, people's names, delivery settings, Prepare history, decisions). Photos have stable ids
  from their contents, so renames and moves keep their state. Code reads and writes "documents"
  with the old JSON names and shapes (`shoot.store.get("best.json", [])`, `.put()`, `.update()` for
  read-change-write in one transaction). Schema version: `PRAGMA user_version`.
- `cache/`: previews, thumbnails, outlines, face prints. Safe to delete; rebuilt on demand.
- `legacy-json-<date>/`: the JSON files from before the database (kept, not used).

Daily copies of each `studio.db` go to `~/Desktop/Photo Studio Backups/<client>/` (last 14).
They're standalone files (SQLite's backup, switched out of WAL). Never copy one over
`studio.db` by hand: a leftover `studio.db-wal` replays the newer changes onto it (or
corrupts it). Restore with `studio_cli.py restore "<client>" <date>` while the server is
stopped; it checks the backup, keeps the current data as `before-restore-….db`, and
copies through SQLite. On SIGTERM/SIGHUP/Ctrl-C and before a hot-reload restart the
server checkpoints every open client (`close_stores()`), so `studio.db` alone is complete.
Never edit the database by hand; use `studio_cli.py` or the API. Checks: `checks/store_test.py`
(in check.sh) and `checks/api_snapshot.py save|compare DIR` (the server's answers before/after a change).

## Design tokens

`web/editor.css` starts with Material 3 style tokens: a reference palette (tones
of a few hues from the app's own colours, made with `tools/palette.py`), colour
roles (`--md-sys-color-primary`, `surface-container`…) for light and dark, text
sizes (`--md-sys-typescale-*`, M3 role names at desktop sizes) and corner sizes
(`--md-sys-shape-corner-*`). Use these instead of new one-off values. The older
short names (`--accent`, `--row`, `--ink`…) point at the roles. Dark mode is
`<html data-theme="dark">` (or `auto` to follow the Mac), set by the Appearance
button and remembered in the page's local storage.
Contrast: light primary is tone 49, so white text on filled buttons is 4.6:1
(M3 and WCAG ask 4.5:1). Their hover and press darken instead of lightening, to
stay above it. Amber used as text uses `--accent-text` (on-secondary-container,
4.9:1), not `--accent`. Grey secondary text (`--muted`, neutral-variant tone 44)
is at least 4.5:1 on every surface; the "AI" label uses
`--md-sys-color-on-people-container`. Every text colour passes 4.5:1 in both
themes (large text 3:1).

Buttons use the M3 types: `.btn` (outlined), `.btn.primary` (filled, one main
action per place), `.btn.tonal`, `.btn.danger` and `.link` (text). Hover, focus
and press are M3 state layers, added for every button at the end of
`editor.css`: don't add per-button `:hover` background colours. Keyboard focus
shows a 3px ring.

Other M3 components: filter chips (`.chips` / `.chip`, Clients filters and Clean
up reasons) and the snackbar (`toast(msg, { run })` in app.js adds an Undo
button; `undoEdit()` undoes the last whole-photo change). Kept on purpose
instead of M3's versions: the left rail's open tab that joins the sheet with
curved corners (its `::before`/`::after`, so rail buttons have no click-area
`::after`), and the editor's photo filters as separate pills (`.tabs`).

Motion: `--md-sys-motion-*` tokens (easing curves and duration steps). Pages,
panel tabs, dialogs, menus, Clean up and the photo viewer animate in with the
keyframes at the end of `editor.css`; leaving is instant. With the Mac's Reduce
motion setting on, only short fades remain. Use the tokens for new transitions.

M3 Expressive: springs (`--md-sys-motion-spring-*`, made by
`tools/springs.py` from M3's stiffness and damping values; each has a
`-duration`) drive the pages, dialogs, menus, the Undo message, card hover and
switches: spatial springs bounce a little, effects springs don't. Buttons'
corners tighten while pressed and spring back (the `:active` rules at the end
of `editor.css`). Pill buttons use `--md-sys-shape-corner-pill` (24px) rather
than 999px so that change can animate.

Progress and waiting (M3 Expressive): `showProgress(el, text, frac)` in app.js
shows text plus a wavy bar (`.track > i`, when how far is known) or the
shape-changing loading indicator (`loader()`, when it isn't), updating in place
so the animation stays smooth. Used by Prepare, exports, copying photos, the
Clean up scan and the fine-edges download; the loader also appears over a photo
that takes more than a quarter second to load. The Mac app's start screen draws
the same shapes (`ShapeLoader` in desktop/PhotoStudio.swift).

Faces in Who's who and a person's folder take a shape by role (`faceEl()` /
`morphFace()` in app.js: an SVG clipped to a shape from `SHAPE`, which morphs
point by point on a spring when the role changes): parent arch, child
sunburst, grandparent clover, other family scallops, not in the family a faded
soft square, no role a circle. Key numbers (client cards, a client's status,
due dates) are `<b class="num">`: heavier and a little larger.

Editor speed: the preview's colour work runs in JavaScript on every change
(about 50 ms for a full redraw, about 250 ms with a look). While a slider is
dragged, `draw()` renders a smaller copy (`draftOf()`: every 2nd or 3rd pixel,
chosen from how slow the last full redraw was) and scales it up; letting go
redraws at full quality. In
render.js the vignette shape and grain pattern are kept between redraws and
`Math.hypot` is avoided; the output is unchanged (checks/parity.py).
Each redraw is shared by up to four background threads (`web/render-worker.js`,
one band of rows each, with the same render.js; `bgRender()` in app.js), so
the page never waits for it: about 70–100 ms for a full redraw with a look.
Only the newest settings are drawn. Without threads, draw() works on the page.
Each thread keeps its own copy of the open photo and its outlines (about
45 MB each with lens blur). WebAssembly (Zig) was tried and measured slower
than this JavaScript, so it isn't used.

Sliders: every `.row input[type=range]` is wrapped by `makeSlider()` (app.js)
in an M3 Expressive slider: a 16px track split around a 4 x 32px handle,
filled from the middle (sliders that go both ways) or the start, with dots
at the unfilled ends. The real input sits on top, invisible, and does the
dragging and keys; `paintSlider()` redraws on input and whenever code sets
`.value` (the value setter is wrapped for range inputs).
Rows with `data-icon`/`data-reset` (`sliderButton()`: the main sliders, the
crop angle, mask adjustments) also get a round button with the setting's icon
(`SLIDER_ICONS`), amber when the slider is away from its start value; a click
resets it through the slider's own input handler, so it saves and Undo works.

Physics and hero moments: `spring()` in app.js (stiffness/damping as in the
CSS spring tokens, but starting from the current speed) drives the photo
viewer's gestures (drag or two-finger swipe for the next photo, pull down to
close) and the face morph. `hero(from, change, find)` wraps a screen change in
a view transition so what you clicked grows into what replaces it: client card
→ client, folder tile → folder, thumbnail → viewer, and back. `goFolder()` is
`openFolder()` with that. Reduce motion turns all of it into plain changes.

Click targets: every button (and `summary`) gets an invisible `::after` area
(`::before` on `summary`) so it's at least 48 x 48 without looking different. It only grows
halfway into the space to its neighbours: where controls sit close, set
`--hit-gap-x` / `--hit-gap-y` (or `--hit-gap-top` / `--hit-gap-bottom`) on the
group to its gap, as the rules at the end of `editor.css` do. That keeps two
targets from overlapping, so in tight rows they fill the gap instead of
reaching 48. Don't put other content in a button's `::after`. Sliders, switch
labels and the client menu use padding with matching negative margins instead.
