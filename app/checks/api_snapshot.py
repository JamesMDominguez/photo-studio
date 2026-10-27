"""What the server answers, saved and compared: the main check that a change to
how data is stored changes nothing the editor sees.

  python3 checks/api_snapshot.py save DIR      save every client's answers to DIR
  python3 checks/api_snapshot.py compare DIR   fetch again and compare with DIR

Talks to the running server (127.0.0.1:8771). Opens each client in turn and
reopens the one that was open before. Read-only otherwise. In compare, list
order doesn't matter and new fields are allowed; anything changed or missing
is reported.
"""
import json
import os
import sys
import urllib.parse
import urllib.request

URL = "http://127.0.0.1:" + os.environ.get("PHOTO_STUDIO_PORT", "8771")
ENDPOINTS = ["/api/photos", "/api/edits", "/api/people", "/api/cleanup", "/api/deliver", "/api/taste"]
# Live state that legitimately differs between two fetches.
VOLATILE = {"running", "done", "total", "current", "phase", "started", "elapsed", "errors", "last", "folder"}


def get(path):
    with urllib.request.urlopen(URL + path, timeout=120) as r:
        return json.load(r)


def post(path, body):
    req = urllib.request.Request(URL + path, json.dumps(body).encode(), {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=120) as r:
        return json.load(r)


def snapshot():
    top = get("/api/clients")
    out = {"/api/clients": top}
    try:
        for c in top["clients"]:
            name = c["name"]
            post("/api/clients/open", {"name": name})
            shot = {p: get(p) for p in ENDPOINTS}
            photos = [p["n"] for p in shot["/api/photos"]["photos"]]
            for n in photos[::15]:
                shot["/api/photoinfo/" + n] = get("/api/photoinfo/" + urllib.parse.quote(n))
                shot["/api/maskinfo/" + n] = get("/api/maskinfo/" + urllib.parse.quote(n))
            out[name] = shot
    finally:
        if top.get("current"):
            post("/api/clients/open", {"name": top["current"]})
    return out


def canon(x):
    """Lists compared as unordered, dict keys as given."""
    if isinstance(x, dict):
        return {k: canon(v) for k, v in x.items()}
    if isinstance(x, list):
        return sorted((canon(v) for v in x), key=lambda v: json.dumps(v, sort_keys=True))
    return x


def diff(before, after, where, out):
    if isinstance(before, dict) and isinstance(after, dict):
        for k, v in before.items():
            if k in VOLATILE:
                continue
            if k not in after:
                out.append(f"{where}.{k}: missing after")
            else:
                diff(v, after[k], f"{where}.{k}", out)
    elif isinstance(before, list) and isinstance(after, list):
        if len(before) != len(after):
            out.append(f"{where}: {len(before)} items before, {len(after)} after")
        for i, (a, b) in enumerate(zip(before, after)):
            diff(a, b, f"{where}[{i}]", out)
    elif before != after:
        out.append(f"{where}: {json.dumps(before)[:120]} -> {json.dumps(after)[:120]}")


def main():
    mode, d = sys.argv[1], sys.argv[2]
    if mode == "save":
        os.makedirs(d, exist_ok=True)
        snap = snapshot()
        with open(os.path.join(d, "snapshot.json"), "w") as fh:
            json.dump(snap, fh, indent=1, sort_keys=True)
        print(f"saved {len(snap) - 1} clients to {d}")
        return 0
    before = json.load(open(os.path.join(d, "snapshot.json")))
    after = snapshot()
    problems = []
    for key in before:
        diff(canon(before[key]), canon(after.get(key, {})), key, problems)
    for p in problems[:60]:
        print("DIFF", p)
    print(f"{'ok  ' if not problems else 'FAIL'} api snapshot: {len(problems)} differences")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
