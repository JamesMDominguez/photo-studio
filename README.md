# Photo Studio

A Mac app for sorting, editing, and exporting portrait shoots. Everything runs locally on your Mac, and your original photos are never changed.

## Download

[**Download Photo Studio.dmg**](https://github.com/JamesMDominguez/photo-studio/releases/latest) (Apple Silicon Mac, macOS 14+)

Open the `.dmg`, drag **Photo Studio** to **Applications**, and open it. Because it isn't signed with a paid Apple Developer account yet, the first time you open it macOS will block it—go to **System Settings › Privacy & Security** and click **Open Anyway**.

## What it does

- **Prepare**: Groups photos into scenes, sets starting edits for the lighting, and picks the sharpest open-eyes shots for Best Of.
- **Clean up**: Flags blurry shots, closed eyes, and duplicates so you can set them aside without deleting anything.
- **Edit**: Adjust light, color, people, and background separately. Includes masks (sky, greenery, skin, teeth, gradients) and depth-based lens blur.
- **Export**: Saves numbered full-size and web-size JPEGs (plus a zip) ready to send to the client.

## Build from source

Requires Xcode Command Line Tools (`xcode-select --install`) and Node.js (for the React pages).

```zsh
npm ci            # once
npm run dev       # leave running: rebuilds the React pages on save, and open pages reload
```

```zsh
desktop/build.sh
open "desktop/build/Photo Studio.app"
```

To build the standalone `.dmg`:

```zsh
desktop/package.sh
```

## Project layout

- `app/` — Python backend (`server.py`, `render.py`, `prepare.py`, `segments.py`, `people.py`, `cleanup.py`, `delivery.py`, `taste.py`, `store.py`, `extras.py`, `paths.py`, `studio_cli.py`)
  - `app/web/` — Browser frontend (`editor.html`, `editor.css`, `app.js`, `ui.js`, `render.js`, `render-worker.js`)
    - `app/web/react/` — Pages moving to React, one at a time, on the [@ezinputs/ui](https://github.com/JamesMDominguez/eztheme/tree/main/ui) kit. Settings and Clients have moved (`clients/`: the library, folders, People, Moments and adding photos; the editor, lightbox and Clean up stay in `app.js`). `npm run build` writes `app/web/dist/` (not in git), which `editor.html` loads beside `app.js`; `bridge.js` is how the two talk. `editor.html` opts into the kit's M3 look (`data-ez-look="m3"` on `<html>`) and its ezInputs theme (`@ezinputs/ui/themes/ezinputs.css`, imported in `main.jsx`; `data-eztheme` follows Appearance), the same theme, fonts (Inter, Newsreader) and rail as Chess Coach. The rail is the kit's NavRail (`react/AppRail.jsx`, which calls `showPage` through `window.photoStudio`), and the top bar's theme and refresh icons are the kit's (`barIcons`, drawn by `app.js` once the bundle loads).
  - `app/swift/` — Apple Vision & Core ML tools (`vision-mask`, `segments`, `landmarks`, `faces`, `eyes`, `depth`, `scene`, `aesthetics`)
  - `app/checks/` — Automated tests and parity checks (`app/checks/check.sh`)
  - `app/tools/` — Design token generators (`palette.py`, `springs.py`)
- `desktop/` — Native macOS app wrapper (`PhotoStudio.swift`), dev builder (`build.sh`), and standalone `.dmg` packager (`package.sh`)
