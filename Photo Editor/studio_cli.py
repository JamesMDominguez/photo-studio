"""Photo Studio from the command line: inspect and update a client's data
without editing database files by hand.

  python3 studio_cli.py clients
  python3 studio_cli.py notes  "<client>"                   open notes (add --all for answered ones too)
  python3 studio_cli.py reply  "<client>" <photo> "<text>"  answer a note and mark it done (--open keeps it open)
  python3 studio_cli.py edits  "<client>" <photo>           a photo's settings (JSON)
  python3 studio_cli.py set-edits "<client>" <photo> '<json>'   replace a photo's settings
  python3 studio_cli.py preview "<client>" <photo>          path of its preview image, to look at
  python3 studio_cli.py best   "<client>" <photo> on|off
  python3 studio_cli.py restore "<client>"                 list the client's daily backups
  python3 studio_cli.py restore "<client>" <date|file>     put one back (quit Photo Studio first;
                                                           the current data is kept as before-restore-….db)

<client> is the folder name under Clients/ (a unique start is enough). Uses the
running server when it's up (open pages update at once); otherwise writes the
client's database directly. Both are safe while Photo Studio is open
(restore is the exception: it needs Photo Studio closed).
"""
import json
import os
import sys
import time
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import store

import paths
CLIENTS = paths.CLIENTS
URL = f"http://127.0.0.1:{os.environ.get('PHOTO_STUDIO_PORT') or 8771}"


def client_dir(name):
    names = sorted(d for d in os.listdir(CLIENTS) if not d.startswith(".") and os.path.isdir(os.path.join(CLIENTS, d)))
    hits = [d for d in names if d == name] or [d for d in names if d.lower().startswith(name.lower())]
    if len(hits) != 1:
        sys.exit(f"No single client matches {name!r}. Clients: " + "; ".join(names))
    return hits[0], os.path.join(CLIENTS, hits[0])


def server_post(path, body):
    """POST to the running server, or None if it isn't running."""
    try:
        req = urllib.request.Request(URL + path, json.dumps(body).encode(), {"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.load(r)
    except (urllib.error.URLError, ConnectionError):
        return None


def server_running():
    try:
        with urllib.request.urlopen(URL + "/api/version", timeout=3):
            return True
    except (urllib.error.URLError, ConnectionError, OSError):
        return False


def restore(name, root, which):
    """List a client's backups, or put one back."""
    folder = os.path.join(paths.backups(), name)
    found = sorted(f for f in os.listdir(folder) if f.endswith(".db")) if os.path.isdir(folder) else []
    if not which:
        print(f"Backups of {name} (in {folder}):" if found else f"No backups of {name} in {folder}")
        for f in found:
            print("  " + f)
        return 0
    path = os.path.expanduser(which)
    if not os.path.isfile(path):
        hits = [f for f in found if which in f]
        if len(hits) != 1:
            sys.exit(f"No single backup matches {which!r}. Run: studio_cli.py restore {name!r}")
        path = os.path.join(folder, hits[0])
    if server_running():
        sys.exit("Quit Photo Studio first (Cmd-Q, or close its Terminal window), then run this again.")
    stamp, n = time.strftime("%Y-%m-%d-%H%M%S"), 1
    safety = os.path.join(folder, f"before-restore-{stamp}.db")
    while os.path.exists(safety):   # never write over a backup (it may be the one being restored)
        n += 1
        safety = os.path.join(folder, f"before-restore-{stamp}-{n}.db")
    try:
        store.restore(os.path.join(root, ".studio"), path, safety)
    except RuntimeError as e:
        sys.exit(str(e))
    print(f"Restored {name} from {os.path.basename(path)}.")
    print(f"What was there before is kept in {safety}")
    return 0


def main(argv):
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__)
        return 0
    cmd = argv[0]
    if cmd == "clients":
        for d in sorted(os.listdir(CLIENTS)):
            if not d.startswith(".") and os.path.isdir(os.path.join(CLIENTS, d)):
                print(d)
        return 0
    name, root = client_dir(argv[1])
    if cmd == "restore":
        return restore(name, root, argv[2] if len(argv) > 2 else None)
    st = store.open_store(os.path.join(root, ".studio"))
    if cmd == "notes":
        notes = st.get("notes.json", {})
        shown = {k: v for k, v in sorted(notes.items()) if "--all" in argv or not v.get("done")}
        print(json.dumps(shown, indent=1) if shown else "No open notes.")
    elif cmd == "reply":
        photo, text = argv[2], argv[3]
        done = "--open" not in argv
        if photo not in st.get("notes.json", {}):
            sys.exit(f"No note on {photo}")
        r = server_post("/api/notes/reply", {"client": name, "name": photo, "reply": text, "done": done})
        if r is None:
            def change(notes):
                notes[photo] = {**notes[photo], "reply": text.strip()[:500], **({"done": True} if done else {})}
                if not done:
                    notes[photo].pop("done", None)
            st.update("notes.json", {}, change)
        print("Answered" + (" (left open)" if not done else "") + f": {photo}")
    elif cmd == "edits":
        print(json.dumps(st.get("edits.json", {}).get(argv[2], {}), indent=1, sort_keys=True))
    elif cmd == "set-edits":
        photo, value = argv[2], json.loads(argv[3])
        if not isinstance(value, dict):
            sys.exit("Settings must be a JSON object")
        st.update("edits.json", {}, lambda e: e.__setitem__(photo, value) if value else e.pop(photo, None))
        print(f"Saved settings for {photo}")
    elif cmd == "preview":
        print(os.path.join(root, ".studio", "cache", "previews", argv[2].replace("/", "__")))
    elif cmd == "best":
        photo, on = argv[2], argv[3] == "on"
        st.update("best.json", [], lambda b: sorted(set(b) | {photo}) if on else sorted(set(b) - {photo}))
        print(("Added to" if on else "Removed from") + f" Best Of: {photo}")
    else:
        sys.exit(f"Unknown command {cmd!r}. Run with --help.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
