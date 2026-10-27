# Photo Studio for Mac

A native Mac app around the Photo Studio editor: its own window, Dock icon and menus,
no Terminal and no browser tab. The editor and engine are unchanged. The app starts
`server.py` when it opens (unless one is already running), shows the editor in a web
view, and stops the engine when you quit.

There are two builds:

| | `build.sh` (developer) | `package.sh` (to share) |
|---|---|---|
| Makes | `Photo Studio.app` next to `Photo Editor` | `dist/Photo Studio.app` and `dist/Photo Studio.dmg` |
| Code | runs the repo's `Photo Editor` in place (edits need no rebuild) | a copy inside the app (`Resources/engine`) |
| Python | `/usr/bin/python3` and its libraries | its own Python 3.12 + numpy, scipy, Pillow (`Resources/python`) |
| Size | tiny | app 310 MB, dmg 185 MB |

Both need only Apple's Command Line Tools (`swiftc`); no Xcode.

## Files

- `PhotoStudio.swift`: the app (window, starting/stopping the engine, file picker for
  "Add photos", links to the browser, menus). The Edit menu has no Undo/Redo on purpose:
  the editor's own Cmd-Z would be taken over.
- `Info.plist`: bundle settings (local-network permission for the engine on 127.0.0.1).
- `make_icon.py`: draws the icon (the amber camera tile from the editor's header).
- `requirements.lock`: the engine's libraries, pinned and hashed.
- `fine-edges.lock`: the optional fine-edges libraries (PyTorch, transformers…), pinned and
  hashed, downloaded from inside the app (`Photo Editor/extras.py`). numpy is left out on
  purpose: the app's own copy is used.
- `entitlements.plist`: for Python when signed with a Developer ID (see below).
- `INSTALL.txt`: goes into the dmg as "How to install.txt".

## Where things are kept (`Photo Editor/paths.py`)

- Your work: `~/Pictures/Photo Studio` (`Clients/`, `taste.json`, `Backups/`).
- The app's own files: `~/Library/Application Support/Photo Studio` (`settings.json`,
  `studio.json`, and the fine-edges `models/` and `packages/` once downloaded).
- Engine log: `~/Library/Logs/Photo Studio/server.log` (Help › Show Engine Log).

`PHOTO_STUDIO_DATA`, `PHOTO_STUDIO_SUPPORT` and `PHOTO_STUDIO_PORT` override these. The app
passes them on to the engine, so a second copy can run beside the one in use:

```
open -n --env PHOTO_STUDIO_PORT=8774 --env PHOTO_STUDIO_DATA=/tmp/ps/data \
     --env PHOTO_STUDIO_SUPPORT=/tmp/ps/support "dist/Photo Studio.app"
```

(its log is `server-8774.log`). Quit that copy with Cmd-Q in its own window. Both copies
have the same bundle ID, so `osascript … quit` could quit the wrong one.

## Fresh-install test (done 2026-10-26)

Done from the dmg, into an empty data folder on port 8774: the signature stays valid after
copying and after use (nothing is written inside the app). The engine starts in about 3 s.
Prepare, faces, people outlines, lens blur (depth model), scene masks and export all work.
`/api/extras` offers the fine-edges download. Not yet tested: the real fine-edges download
(about 200 MB), and a Mac other than this one.

## Sharing it: unsigned for now

`package.sh` signs ad hoc, which is enough to run on this Mac. On other Macs, Gatekeeper
blocks a downloaded copy once; `INSTALL.txt` explains System Settings › Privacy & Security
› Open Anyway. (`spctl --assess` shows "rejected", as expected.)

## Signing and notarising later

Needs the Apple Developer Program ($99 a year) and a "Developer ID Application"
certificate in the keychain. Then:

```
xcrun notarytool store-credentials photo-studio   # once: Apple ID + app-specific password + team
SIGN_ID="Developer ID Application: Your Name (TEAMID)" NOTARY_PROFILE=photo-studio desktop/package.sh
```

That signs every binary with the hardened runtime and a secure timestamp. Python gets
`entitlements.plist`, because fine edges load PyTorch, which is downloaded after install and
not signed by you. The dmg is then signed, sent to Apple's notary service and stapled, and
it opens on any Mac without the Open Anyway step. Check with
`spctl --assess --type execute -vv "dist/Photo Studio.app"` (should say "accepted, source=Notarized
Developer ID").
