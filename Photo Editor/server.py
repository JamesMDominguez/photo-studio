"""Photo Studio: local editor server for client shoots.

Each client shoot is a folder in "Clients" with its photos in "Originals".
The server makes previews and people outlines, saves your settings, and
exports full-size photos to the shoot's "Exports" folder. "Prepare" sorts a
new shoot into scenes, applies starting edits, suggests Best Of picks and
finds who is in each photo (see people.py).
Only listens on this computer (127.0.0.1).

Run: python3 server.py   (or double-click "Start Photo Studio.command")
"""
import datetime
import hashlib
import io
import json
import os
import queue
import re
import signal
import sqlite3
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlsplit

import numpy as np
from PIL import Image, ImageOps

import cleanup
import delivery
import extras
import paths
import people
import segments
import store
import taste

APP = paths.ENGINE                 # this code (see paths.py for where everything lives)
CLIENTS = paths.CLIENTS            # ~/Pictures/Photo Studio/Clients
VISION = os.path.join(paths.BIN, "vision-mask")
EYES = os.path.join(paths.BIN, "eyes")
AESTHETICS = os.path.join(paths.BIN, "aesthetics")
SETTINGS_FILE = paths.LAST_OPEN    # which client was open last
PORT = int(os.environ.get("PHOTO_STUDIO_PORT") or 8771)   # another port only for tests
PREVIEW = 1400   # long side of the editing preview, in pixels
THUMB = 320      # long side of the photo-list thumbnails
CARD = 800       # long side of the client cards' cover photos
SCENE_GAP = 45   # seconds without a shot that start a new scene
BURST_GAP = 6    # seconds between frames that still count as one burst
STRIP = 256      # rows processed at a time during export, to keep memory low
PHOTO_EXT = (".jpg", ".jpeg")
UPLOAD_MAX = 300 * 1024 * 1024   # one dropped photo, at most
TURNAROUND = 14  # days from the session date (in the client's name) to the due date

from render import *

# ---------------------------------------------------------------------------
# Small helpers

def read_json(path, default):
    try:
        with open(path) as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return default


def write_json(path, data):
    tmp = path + ".tmp"
    with open(tmp, "w") as fh:
        json.dump(data, fh, indent=1, sort_keys=True)
    os.replace(tmp, path)


def capture_seconds(path):
    try:
        ex = Image.open(path).getexif()
        t = ex.get_ifd(0x8769).get(36867) or ex.get(306)
        d, tm = t.split(" ")
        h, mi, s = map(int, tm.split(":"))
        return int(d.replace(":", "")) * 86400 + h * 3600 + mi * 60 + s
    except Exception:
        return int(os.path.getmtime(path))


gen_lock = threading.Lock()  # one preview or Vision job at a time (keeps memory low)


# ---------------------------------------------------------------------------
# A client shoot: Clients/<name>/Originals (+ .studio for the editor's data)

_stores, _stores_lock = {}, threading.Lock()


def client_store(data):
    """A client's store (.studio/studio.db), one per client folder, opened once.
    The first time, the client's old JSON files are moved in (store.open_store)."""
    key = os.path.realpath(data)
    with _stores_lock:
        if key not in _stores:
            os.makedirs(data, exist_ok=True)
            _stores[key] = store.open_store(data)
        return _stores[key]


def close_stores():
    """Fold every open client's pending changes into its studio.db (on quit and
    before a restart), so the database file alone is complete."""
    with _stores_lock:
        open_now = list(_stores.values())
    for st in open_now:
        try:
            st.checkpoint()
        except sqlite3.Error as e:
            print(f"Couldn't finish saving {st.db}: {e}", flush=True)


def quit_cleanly(signum, frame):
    """Quitting the Mac app or closing the Terminal window."""
    close_stores()
    os._exit(0)


class Shoot:
    def __init__(self, folder):
        self.root = folder
        self.name = os.path.basename(folder)
        self.originals = os.path.join(folder, "Originals")
        self.exports = os.path.join(folder, "Exports")
        self.data = os.path.join(folder, ".studio")
        for d in ("previews", "masks", "thumbs"):
            os.makedirs(self.cache(d), exist_ok=True)
        os.makedirs(self.originals, exist_ok=True)
        self.lock = threading.RLock()
        self.store = client_store(self.data)   # everything precious about this shoot
        self.photos, self.by_key = [], {}
        self.refresh()

    def path(self, name):
        return os.path.join(self.data, name)

    def cache(self, name):
        """Rebuildable files (previews, outlines, face prints): .studio/cache/,
        safe to delete; everything precious is in the store."""
        return os.path.join(self.data, "cache", name)

    # --- photo list -------------------------------------------------------
    def scan(self):
        keys = []
        for root, dirs, files in os.walk(self.originals):
            dirs[:] = sorted(d for d in dirs if not d.startswith("."))
            for f in sorted(files):
                if f.lower().endswith(PHOTO_EXT) and not f.startswith("."):
                    keys.append(os.path.relpath(os.path.join(root, f), self.originals).replace(os.sep, "/"))
        return keys

    def refresh(self):
        """Re-read the Originals folder (cheap when nothing changed)."""
        with self.lock:
            keys = self.scan()
            self.store.sync_photos(keys)   # new photos, renames, gone ones
            times = self.store.get("times.json", {})
            changed = False
            for k in keys:
                if k not in times:
                    times[k] = capture_seconds(self.original(k))
                    changed = True
            if changed:
                self.store.put("times.json", times)
            best = set(self.store.get("best.json", []))
            groups = self.store.get("groups.json", {})
            flags = self.store.get("flags.json", {})
            caps = self.store.get("blurcaps.json", {})
            aside = self.store.get("aside.json", {})
            sig = set(self.store.get("signature.json", []))
            items = [{"n": k, "t": times[k]} for k in keys]
            items.sort(key=lambda p: (p["t"], p["n"]))
            scene, prev = 0, None
            for p in items:
                if prev is not None and p["t"] - prev >= SCENE_GAP:
                    scene += 1
                prev = p["t"]
                p["scene"] = scene + 1
                p["best"] = p["n"] in best
                p["group"] = groups.get(p["n"], "")
                p["flag"] = flags.get(p["n"], "")
                if p["n"] in caps:
                    p["blurcap"] = caps[p["n"]]
                if p["n"] in aside:
                    p["aside"] = True
                if p["n"] in sig:
                    p["sig"] = True
            items.sort(key=lambda p: p["n"])
            self.photos = items
            self.by_key = {p["n"]: p for p in items}
            return items

    def original(self, key):
        return os.path.join(self.originals, *key.split("/"))

    def cache_name(self, key):
        return key.replace("/", "__")

    # --- saved settings ---------------------------------------------------
    def edits(self):
        return self.store.get("edits.json", {})

    def save_edits(self, e):
        self.store.put("edits.json", e)

    def set_best(self, key, on):
        with self.lock:
            best = set(self.store.get("best.json", []))
            if (key in best) != on:
                taste.log(self, "best_add" if on else "best_remove", key)
            (best.add if on else best.discard)(key)
            self.store.put("best.json", sorted(best))
            self.by_key[key]["best"] = on
            return {"best": on, "count": len(best)}

    def set_groups(self, items):
        with self.lock:
            g = self.store.get("groups.json", {})
            for k, v in items.items():
                if k not in self.by_key:
                    continue
                v = (v or "").strip()[:40]
                if v:
                    g[k] = v
                else:
                    g.pop(k, None)
                self.by_key[k]["group"] = v
            self.store.put("groups.json", g)

    # --- previews, outlines, thumbnails -----------------------------------
    def preview(self, key):
        out = os.path.join(self.cache("previews"), self.cache_name(key))
        if not out.lower().endswith(".jpg"):
            out += ".jpg"
        if not os.path.exists(out):
            with gen_lock:
                if not os.path.exists(out):
                    im = Image.open(self.original(key))
                    icc = im.info.get("icc_profile")
                    im.draft("RGB", (PREVIEW * 2, PREVIEW * 2))
                    im = ImageOps.exif_transpose(im).convert("RGB")
                    im.thumbnail((PREVIEW, PREVIEW), Image.LANCZOS)
                    kw = {"quality": 92}
                    if icc:
                        kw["icc_profile"] = icc
                    im.save(out + ".part", "JPEG", **kw)
                    os.replace(out + ".part", out)
        return out

    def thumb(self, key):
        out = os.path.join(self.cache("thumbs"), self.cache_name(key))
        if not out.lower().endswith(".jpg"):
            out += ".jpg"
        if not os.path.exists(out):
            im = Image.open(self.preview(key)).convert("RGB")
            im.thumbnail((THUMB, THUMB), Image.LANCZOS)
            im.save(out + ".part", "JPEG", quality=80)
            os.replace(out + ".part", out)
        return out

    def mask(self, key):
        base = os.path.join(self.cache("masks"), self.cache_name(key).rsplit(".", 1)[0])
        out = base + ".png"
        if not os.path.exists(out):
            prev = self.preview(key)
            with gen_lock:
                if not os.path.exists(out):
                    subprocess.run(["nice", "-n", "10", VISION, prev, out + ".part.png", base + ".faces.json"],
                                   check=True, capture_output=True, timeout=120)
                    os.replace(out + ".part.png", out)
        return out


# ---------------------------------------------------------------------------
# Which shoot is open

state_lock = threading.Lock()
shoots = {}
current = {"shoot": None}


def session_date(name):
    """The session date in a client's name ("Garcia Family - 2026-11-02"), or None."""
    m = re.search(r"(\d{4})-(\d{2})-(\d{2})", name)
    try:
        return datetime.date(*map(int, m.groups())) if m else None
    except ValueError:
        return None


def stale_exports(p, changed):
    """Exported photos changed in the editor after they were exported."""
    exp = os.path.join(p, "Exports")
    if not os.path.isdir(exp) or not changed:
        return 0
    when = {f.rsplit(".", 1)[0]: os.path.getmtime(os.path.join(exp, f)) for f in os.listdir(exp) if f.lower().endswith(".jpg")}
    return sum(1 for k, t in changed.items() if k.replace("/", "__").rsplit(".", 1)[0] in when
               and t > when[k.replace("/", "__").rsplit(".", 1)[0]])


def list_clients():
    os.makedirs(CLIENTS, exist_ok=True)
    out = []
    for d in sorted(os.listdir(CLIENTS)):
        p = os.path.join(CLIENTS, d)
        if os.path.isdir(p) and not d.startswith("."):
            orig = os.path.join(p, "Originals")
            names = [os.path.relpath(os.path.join(r, f), orig).replace(os.sep, "/")
                     for r, _, fs in os.walk(orig) for f in fs
                     if f.lower().endswith(PHOTO_EXT) and not f.startswith(".")] if os.path.isdir(orig) else []
            n = len(names)
            data = os.path.join(p, ".studio")
            st = client_store(data)
            prep = st.get("prepared.json", {})
            exp = os.path.join(p, "Exports")
            groups = st.get("groups.json", {})
            counts = {}
            for g in groups.values():
                counts[g] = counts.get(g, 0) + 1
            covered = prepared_photos(st) if prep.get("done") else set()
            out.append({"name": d, "count": n, "prepared": bool(prep.get("done")),
                        "new_photos": sum(1 for k in names if k not in covered) if prep.get("done") else 0,
                        "prepared_when": prep.get("when"),
                        "scenes": len(prep.get("scenes", {})),
                        "best": len(st.get("best.json", [])),
                        "flagged": len(st.get("flags.json", {})),
                        "edited": len(st.get("edits.json", {})),
                        "grouped": len(groups), "groups": counts,
                        "blurlimited": (lambda e, caps: sum(1 for k, cap in caps.items() if e.get(k, {}).get("blur", 0) > cap))(
                            st.get("edits.json", {}), st.get("blurcaps.json", {})),
                        "people": len(st.get("people.json", {}).get("people", [])),
                        "named": sum(1 for v in st.get("names.json", {}).values() if v.get("name")),
                        "aside": len(st.get("aside.json", {})),
                        "cleanup": (lambda cl, a: sum(1 for k in cl.get("photos", {}) if k not in a))(
                            st.get("cleanup.json", {}), st.get("aside.json", {})),
                        "exported": sum(1 for f in os.listdir(exp) if f.lower().endswith(".jpg")) if os.path.isdir(exp) else 0})
            # Due date (set by hand, or session date + TURNAROUND), delivered,
            # and the last photo changed, for the Home page.
            meta = st.get("client.json", {})
            changed = st.get("changed.json", {})
            sd = session_date(d)
            due = meta.get("due") or (str(sd + datetime.timedelta(days=TURNAROUND)) if sd else None)
            last = max(changed.items(), key=lambda kv: kv[1], default=None)
            best = set(st.get("best.json", []))
            out[-1].update(cover=client_cover(st, names, best, meta), best_edited=len(best & set(changed)),
                           session=str(sd) if sd else None, due=due, due_set=bool(meta.get("due")),
                           delivered=meta.get("delivered"), stale=stale_exports(p, changed),
                           last_photo=last[0] if last else None, last_when=last[1] if last else None)
    return out


def client_cover(st, names, best, meta):
    """The photo on the client's card: the one you chose ("Use as cover"),
    else the best-looking Best Of pick (Apple's photo score), else the first
    photo. A path relative to Originals, or None."""
    have = set(names)
    if meta.get("cover") in have:
        return meta["cover"]
    picks = [k for k in best if k in have]
    if picks:
        score = st.get("aesthetics.json", {})
        return max(sorted(picks), key=lambda k: score.get(k, -2))
    return min(names) if names else None


def get_shoot(name):
    """A client's shoot without switching the editor to it (None if no such client)."""
    folder = os.path.join(CLIENTS, name or "")
    if not name or not os.path.isdir(folder) or os.path.dirname(os.path.abspath(folder)) != os.path.abspath(CLIENTS):
        return None
    with state_lock:
        if name not in shoots:
            shoots[name] = Shoot(folder)
        return shoots[name]


def open_shoot(name):
    folder = os.path.join(CLIENTS, name)
    if not os.path.isdir(folder) or os.path.dirname(os.path.abspath(folder)) != os.path.abspath(CLIENTS):
        raise ValueError("no such client")
    with state_lock:
        if name not in shoots:
            shoots[name] = Shoot(folder)
        current["shoot"] = shoots[name]
        write_json(SETTINGS_FILE, {"last": name})
    return shoots[name]


def safe_folder_name(name):
    bad = '/\\:*?"<>|'
    name = "".join("-" if c in bad else c for c in name).strip().strip(".")
    return name[:80]


# ---------------------------------------------------------------------------
# Prepare: scenes, starting edits, auto-crop, and Best Of suggestions (see prepare.py).

import prepare as prep_mod
from prepare import (EYES_OK, LOOKS_BETTER, PICK_SHARE, RECIPES, analyse,
                     auto_crop, eye_score, haze_fix, lighting, photo_scores,
                     prepared_photos)

prep_state = {"running": False, "shoot": None, "phase": "", "done": 0, "total": 0, "error": None, "summary": None}
prep_lock = threading.Lock()


def prepare(shoot, redo_picks=False):
    def phase(name, total):
        with prep_lock:
            prep_state.update(phase=name, done=0, total=total)

    def tick():
        with prep_lock:
            prep_state["done"] += 1

    return prep_mod.run(sys.modules[__name__], shoot, redo_picks, phase, tick)


def prepare_worker(shoot, redo_picks):
    try:
        summary = prepare(shoot, redo_picks)
        with prep_lock:
            prep_state.update(summary=summary, phase="Done")
    except Exception as e:  # report it in the editor
        with prep_lock:
            prep_state.update(error=str(e), phase="Stopped")
    finally:
        with prep_lock:
            prep_state["running"] = False
        events.send("prepare", client=shoot.name, finished=True)


def start_prepare(shoot, redo_picks=False):
    with prep_lock:
        if prep_state["running"]:
            return False
        prep_state.update(running=True, shoot=shoot.name, phase="Starting", done=0, total=0, error=None, summary=None)
    events.send("prepare", client=shoot.name)
    threading.Thread(target=prepare_worker, args=(shoot, redo_picks), daemon=True).start()
    return True


# ---------------------------------------------------------------------------
# Cleanup scan, in the background (see cleanup.py).

cleanup_state = {"running": False, "shoot": None, "phase": "", "done": 0, "total": 0, "error": None}
cleanup_lock = threading.Lock()


def cleanup_worker(shoot):
    last = [0.0]

    def tick(done, total, what):
        with cleanup_lock:
            cleanup_state.update(done=done, total=total, phase=what)
        if time.time() - last[0] > 0.5:   # progress events, not too many
            last[0] = time.time()
            events.send("cleanup", client=shoot.name)
    try:
        cleanup.scan(sys.modules[__name__], shoot, tick)
        with cleanup_lock:
            cleanup_state.update(phase="Done")
    except Exception as e:
        with cleanup_lock:
            cleanup_state.update(error=str(e), phase="Stopped")
    finally:
        with cleanup_lock:
            cleanup_state["running"] = False
        events.send("cleanup", client=shoot.name, finished=True)


deliver_state = {"running": False, "shoot": None, "kind": None, "done": 0, "total": 0, "error": None, "result": None}
deliver_lock = threading.Lock()


def deliver_worker(shoot, kind):
    last = [0.0]

    def tick(done, total):
        with deliver_lock:
            deliver_state.update(done=done, total=total)
        if time.time() - last[0] > 0.5:
            last[0] = time.time()
            events.send("deliver", client=shoot.name)
    try:
        res = delivery.run(sys.modules[__name__], shoot, kind, tick)
        with deliver_lock:
            deliver_state.update(result=res)
    except Exception as e:
        with deliver_lock:
            deliver_state.update(error=str(e))
    finally:
        with deliver_lock:
            deliver_state["running"] = False
        events.send("deliver", client=shoot.name, finished=True)


def start_deliver(shoot, kind):
    with deliver_lock:
        if deliver_state["running"]:
            return False
        deliver_state.update(running=True, shoot=shoot.name, kind=kind, done=0, total=0, error=None, result=None)
    threading.Thread(target=deliver_worker, args=(shoot, kind), daemon=True).start()
    return True


def start_cleanup(shoot):
    with cleanup_lock:
        if cleanup_state["running"]:
            return False
        cleanup_state.update(running=True, shoot=shoot.name, phase="Starting", done=0, total=0, error=None)
    threading.Thread(target=cleanup_worker, args=(shoot,), daemon=True).start()
    return True


# ---------------------------------------------------------------------------
# Full-size export, one photo at a time in the background.

export_q = queue.Queue()
export_state = {"total": 0, "done": 0, "current": None, "errors": [], "last": None, "folder": None}
export_lock = threading.Lock()


def mask_source_file(shoot, key, name):
    """The outline PNG (preview size) behind a mask source, or None."""
    try:
        if name == "people":
            return shoot.mask(key)
        if name == "subject":
            return segments.subject(shoot, key)
        if name == "sky":
            return segments.sky(shoot, key)
        if name in SCENE_PARTS:
            return segments.scene_area(shoot, key, name)
        if name == "detail":
            return segments.detail(shoot, key)
        if name.startswith("lens:"):   # lens:keep, lens:depth, lens:info, lens:1 .. lens:4
            lf = segments.lens(shoot, key)
            return lf.get(name[5:]) or lf["levels"][int(name[5:]) - 1]
        faces = shoot.store.get("people.json", {}).get("faces", {}).get(key, [])
        if name.startswith("person:"):
            return segments.person_masks(shoot, key, faces).get(name[7:])
        if name.startswith("face:"):
            return segments.face_parts(shoot, key, faces).get(name[5:])
    except (subprocess.SubprocessError, OSError, ValueError, IndexError):
        return None
    return None


def export_one(shoot, key, settings, dst=None, keywords=None):
    """Full-size copy of one photo with its settings, into the Exports folder
    (or to dst). keywords: tags written into the file (searchable in any photo app)."""
    im = Image.open(shoot.original(key))
    icc = im.info.get("icc_profile")
    exif = im.getexif()
    im = ImageOps.exif_transpose(im).convert("RGB")
    exif[0x0112] = 1  # pixels are now upright
    W, H = im.size
    arr = np.asarray(im)
    del im

    if needs_mask(settings):
        mask = Image.open(shoot.mask(key)).convert("L").resize((W, H), Image.BILINEAR)
        marr = np.asarray(mask)
        del mask
    else:
        marr = None

    p = settings_to_params(settings)
    center, gscale = (0.5, 0.5), 1.0
    if p["look"]:
        # Same centre and grain grid as the preview (whose mask is preview-sized).
        center = look_center(refine_mask(np.asarray(Image.open(shoot.mask(key)).convert("L"), np.float32) / 255.0))
        pw, ph = Image.open(shoot.preview(key)).size
        gscale = pw / W
    # Mask outlines other than people (which is marr), full size.
    extra = {}
    for name in mask_sources(settings) - {"people"}:
        f = mask_source_file(shoot, key, name)
        if f:
            extra[name] = np.asarray(Image.open(f).convert("RGB" if name == "detail" else "L").resize((W, H), Image.BILINEAR))
    lens = None
    if p["blur"] and marr is not None:
        # Preview-size depth and blur levels, scaled up a strip at a time.
        lf = segments.lens(shoot, key)
        p["blur"] = min(p["blur"], lf["cap"] / 100.0)   # the automatic check's limit
        # The keep outline's finer copy (edge worked out at 2x preview size) when there is one.
        keep = lf["keephd"] if os.path.exists(lf.get("keephd", "")) else lf["keep"]
        lens = [Image.open(keep).convert("L"), Image.open(lf["depth"]).convert("L")] + [Image.open(q).convert("RGB") for q in lf["levels"]]
    out = np.empty_like(arr)
    for r in range(0, H, STRIP):
        f = arr[r:r + STRIP].astype(np.float32) / 255.0
        if marr is None:
            m = np.zeros(f.shape[:2], dtype=np.float32)
        else:
            m = refine_mask(marr[r:r + STRIP].astype(np.float32) / 255.0)
        pos = look_pos(settings, W, H, np.arange(r, min(r + STRIP, H)), gscale, center) if p["look"] or p["masks"] else None
        src = {"people": m} if marr is not None else {}
        for name, a in extra.items():
            if name == "detail":   # signed: 128 = none, 1/510 per step
                src[name] = (a[r:r + STRIP].astype(np.float32) - 128) / 510
            else:
                src[name] = a[r:r + STRIP].astype(np.float32) / 255.0
        if lens:
            rows = f.shape[0]
            up = [np.asarray(im.resize((W, rows), Image.BILINEAR, box=(0, r * im.height / H, im.width, (r + rows) * im.height / H)),
                             np.float32) / 255 for im in lens]
            f = lens_blur(f, up[0], up[1], up[2:], p["blur"])
        out[r:r + STRIP] = (render(f, m, p, pos, src) * 255 + 0.5).astype(np.uint8)
    del arr, marr, extra

    if dst is None:
        os.makedirs(shoot.exports, exist_ok=True)
        name = shoot.cache_name(key)
        if not name.lower().endswith(".jpg"):
            name = name.rsplit(".", 1)[0] + ".jpg"
        dst = os.path.join(shoot.exports, name)
    if keywords:
        exif[0x9C9E] = ";".join(keywords).encode("utf-16le") + b"\x00\x00"   # Windows "Tags"
    kw = {"quality": 95, "subsampling": 0, "exif": exif.tobytes()}
    if keywords:
        kw["xmp"] = delivery.xmp_packet(keywords)   # Apple Photos, Lightroom, Spotlight
    if icc:
        kw["icc_profile"] = icc
    img = Image.fromarray(out)
    del out
    apply_geometry(img, settings).save(dst + ".part", "JPEG", **kw)
    os.replace(dst + ".part", dst)
    return dst


def export_worker():
    while True:
        shoot, key = export_q.get()
        with export_lock:
            export_state["current"] = key
        try:
            with shoot.lock:
                settings = dict(shoot.edits().get(key, {}))
            export_one(shoot, key, settings)
            with export_lock:
                export_state["last"] = key
        except Exception as e:  # keep going with the rest of the queue
            with export_lock:
                export_state["errors"].append(f"{key}: {e}")
        finally:
            with export_lock:
                export_state["done"] += 1
                export_state["current"] = None
            export_q.task_done()
            events.send("export", client=shoot.name)


threading.Thread(target=export_worker, daemon=True).start()


# ---------------------------------------------------------------------------
# Live updates: open pages listen on /api/events (Server-Sent Events). Prepare
# and export progress are sent as they happen; a watcher checks the client
# folders every couple of seconds for photos added (in Finder, say) and for
# settings changed outside the page (another tab, or studio_cli.py).

class Events:
    def __init__(self):
        self.lock = threading.Lock()
        self.listeners = []

    def listen(self):
        q = queue.Queue(maxsize=200)
        with self.lock:
            self.listeners.append(q)
        return q

    def stop(self, q):
        with self.lock:
            if q in self.listeners:
                self.listeners.remove(q)

    def send(self, kind, **data):
        with self.lock:
            for q in self.listeners:
                try:
                    q.put_nowait((kind, data))
                except queue.Full:   # a stuck page: drop rather than grow
                    pass

    @property
    def anyone(self):
        return bool(self.listeners)


events = Events()
WATCH_EVERY = 2.0   # seconds
# The saved documents the page reacts to (named as the old files were, so the
# page's "studio" event is unchanged). Changes are seen through the store's
# revision numbers, which every save bumps.
STUDIO_FILES = ("edits.json", "best.json", "groups.json", "flags.json", "names.json", "aside.json", "cleanup.json", "signature.json",
                "people.json", "prepared.json", "client.json")


def folder_signature(path):
    """(photo count, newest change) for a folder tree, skipping hidden files."""
    n, newest = 0, 0.0
    stack = [path]
    while stack:
        try:
            with os.scandir(stack.pop()) as it:
                for e in it:
                    if e.name.startswith("."):
                        continue
                    if e.is_dir(follow_symlinks=False):
                        stack.append(e.path)
                    elif e.name.lower().endswith(PHOTO_EXT):
                        n += 1
                        newest = max(newest, e.stat().st_mtime)
        except OSError:
            pass
    return n, newest


def watch_clients():
    seen = {}
    while True:
        time.sleep(WATCH_EVERY)
        if not events.anyone:
            seen = {}   # nobody listening: start fresh when someone does
            continue
        try:
            names = sorted(d for d in os.listdir(CLIENTS) if not d.startswith(".") and os.path.isdir(os.path.join(CLIENTS, d)))
        except OSError:
            continue
        now = {"clients": tuple(names)}
        for d in names:
            root = os.path.join(CLIENTS, d)
            now[(d, "photos")] = folder_signature(os.path.join(root, "Originals"))
            now[(d, "exports")] = folder_signature(os.path.join(root, "Exports"))
            try:
                revs = client_store(os.path.join(root, ".studio")).revs()
            except Exception:
                revs = {}
            for f in STUDIO_FILES:
                now[(d, f)] = revs.get(f)
        if seen:
            if now["clients"] != seen.get("clients"):
                events.send("clients")
            for d in names:
                if now[(d, "photos")] != seen.get((d, "photos")):
                    events.send("photos", client=d)
                if now[(d, "exports")] != seen.get((d, "exports")):
                    events.send("exports", client=d)
                changed = [f for f in STUDIO_FILES if now[(d, f)] != seen.get((d, f))]
                if changed:
                    events.send("studio", client=d, files=changed)
        seen = now


threading.Thread(target=watch_clients, daemon=True).start()


# Daily backups: each client's studio.db, once a day (first start of the day,
# then checked hourly), to the backups folder (paths.backups(): the user's
# choice, else ~/Pictures/Photo Studio/Backups) /<client>/, keeping
# the last BACKUPS_KEPT. Everything precious is in that one small file.
BACKUPS_KEPT = 14


def daily_backups():
    day = time.strftime("%Y-%m-%d")
    for d in sorted(os.listdir(CLIENTS)) if os.path.isdir(CLIENTS) else []:
        data = os.path.join(CLIENTS, d, ".studio")
        if d.startswith(".") or not os.path.exists(os.path.join(data, "studio.db")):
            continue
        folder = os.path.join(paths.backups(), d)
        dest = os.path.join(folder, f"studio-{day}.db")
        try:
            if not os.path.exists(dest):
                store.backup(data, dest)
            old = sorted(f for f in os.listdir(folder) if f.startswith("studio-") and f.endswith(".db"))
            for f in old[:-BACKUPS_KEPT]:
                for side in ("", "-wal", "-shm"):   # older backups could have these beside them
                    if os.path.exists(os.path.join(folder, f + side)):
                        os.remove(os.path.join(folder, f + side))
        except (OSError, sqlite3.Error) as e:
            print(f"Backup of {d} failed: {e}", flush=True)


def backup_loop():
    while True:
        daily_backups()
        time.sleep(3600)


threading.Thread(target=backup_loop, daemon=True).start()


# Live updates to Photo Studio itself (like a web dev server's hot reload):
# a change to the editor's styles is swapped in without reloading; a change to
# its page or scripts reloads open pages in place (they come back to the same
# client, photo, tab and filter); a change to the server's own code restarts
# the server, but only once the new code compiles and nothing is running
# (Prepare, Clean up, an export), and then reloads open pages.
CODE_EVERY = 1.0    # seconds between checks
CODE_SETTLE = 1.5   # wait for a burst of saves to finish


def code_files():
    out = {os.path.join(APP, "editor.html"): "page"}
    for f in os.listdir(os.path.join(APP, "web")):
        if f.endswith(".css"):
            out[os.path.join(APP, "web", f)] = "css"
        elif f.endswith(".js"):
            out[os.path.join(APP, "web", f)] = "page"
    for f in os.listdir(APP):
        if f.endswith(".py"):
            out[os.path.join(APP, f)] = "server"
    return out


def code_version():
    """A stamp per kind of the app's own files, so a page that was in the
    background (and missed the live message) can tell what changed."""
    v = {"css": 0.0, "page": 0.0}
    for f, kind in code_files().items():
        if kind in v:
            try:
                v[kind] = max(v[kind], os.stat(f).st_mtime)
            except OSError:
                pass
    v["server"] = STARTED
    return v


STARTED = time.time()


def busy():
    with prep_lock, cleanup_lock, export_lock, deliver_lock:
        return (prep_state["running"] or cleanup_state["running"] or deliver_state["running"]
                or export_q.qsize() > 0 or export_state["current"] is not None)


def watch_code():
    def stamp():
        out = {}
        for f, kind in code_files().items():
            try:
                out[f] = (os.stat(f).st_mtime, kind)
            except OSError:
                pass
        return out
    seen, pending, since = stamp(), {}, 0.0
    while True:
        time.sleep(CODE_EVERY)
        now = stamp()
        changed = {f: k for f, (t, k) in now.items() if seen.get(f, (None,))[0] != t}
        seen = now
        if changed:
            pending.update(changed)
            since = time.time()
            continue
        if not pending or time.time() - since < CODE_SETTLE:
            continue
        kinds = set(pending.values())
        if "server" in kinds:
            bad = None
            for f in [f for f, k in pending.items() if k == "server"] + [f for f, k in code_files().items() if k == "server"]:
                try:
                    with open(f) as fh:
                        compile(fh.read(), f, "exec")
                except SyntaxError as e:
                    bad = f"{os.path.basename(f)} line {e.lineno}: {e.msg}"
                    break
            if bad:
                print("Not restarting, the new code has a mistake:", bad, flush=True)
                events.send("code", what="error", message=bad)
                pending = {}
                continue
            if busy():
                continue   # try again once Prepare/Clean up/export finishes
            print("Server code changed: restarting…", flush=True)
            events.send("code", what="server")
            time.sleep(0.5)   # let the message reach open pages
            close_stores()
            os.execv(sys.executable, [sys.executable] + sys.argv)
        events.send("code", what="page" if "page" in kinds else "css",
                    files=sorted(os.path.basename(f) for f in pending))
        pending = {}


threading.Thread(target=watch_code, daemon=True).start()


# ---------------------------------------------------------------------------
# HTTP

# ---------------------------------------------------------------------------
# Folders page: browse what's on disk under Clients.

def client_path(rel):
    """Absolute path for a path relative to Clients, or None if it leads outside."""
    full = os.path.realpath(os.path.join(CLIENTS, *[p for p in rel.split("/") if p not in ("", ".", "..")]))
    root = os.path.realpath(CLIENTS)
    return full if full == root or full.startswith(root + os.sep) else None


def visible(name):
    return not name.startswith(".")


def folder_tree(path, rel="", depth=0):
    """Folders under path, with how many photos each holds directly."""
    out = []
    try:
        names = sorted(os.listdir(path), key=str.lower)
    except OSError:
        return out
    for d in names:
        full = os.path.join(path, d)
        if visible(d) and os.path.isdir(full):
            r = f"{rel}/{d}" if rel else d
            try:
                n = sum(1 for f in os.listdir(full) if visible(f) and f.lower().endswith(PHOTO_EXT))
            except OSError:
                n = 0
            out.append({"name": d, "path": r, "photos": n,
                        "folders": folder_tree(full, r, depth + 1) if depth < 4 else []})
    return out


def folder_listing(rel):
    full = client_path(rel)
    if not full or not os.path.isdir(full):
        return None
    folders, photos = [], []
    for f in sorted(os.listdir(full), key=str.lower):
        p = os.path.join(full, f)
        if not visible(f):
            continue
        r = f"{rel}/{f}" if rel else f
        if os.path.isdir(p):
            n, cover = 0, None
            for root, dirs, fs in os.walk(p):
                dirs[:] = sorted(d for d in dirs if visible(d))
                pics = sorted(x for x in fs if visible(x) and x.lower().endswith(PHOTO_EXT))
                n += len(pics)
                if pics and cover is None:
                    cover = os.path.relpath(os.path.join(root, pics[0]), CLIENTS).replace(os.sep, "/")
            folders.append({"name": f, "path": r, "photos": n, "cover": cover})
        elif f.lower().endswith(PHOTO_EXT):
            photos.append({"name": f, "path": r, "size": os.path.getsize(p)})
    parts = rel.split("/") if rel else []
    # A photo in a client's Originals opens in the editor.
    key_base = "/".join(parts[2:]) if len(parts) >= 2 and parts[1] == "Originals" else None
    for ph in photos:
        if key_base is not None:
            ph["key"] = f"{key_base}/{ph['name']}" if key_base else ph["name"]
    return {"path": rel, "client": parts[0] if parts else None, "folders": folders, "photos": photos}


def file_image(rel, size):
    """A cached smaller copy of any photo under Clients (size = long side)."""
    full = client_path(rel)
    if not full or not os.path.isfile(full) or not full.lower().endswith(PHOTO_EXT):
        return None
    client = rel.split("/")[0]
    cache = os.path.join(CLIENTS, client, ".studio", "cache", f"files{size}")
    os.makedirs(cache, exist_ok=True)
    st = os.stat(full)
    tag = hashlib.md5(f"{rel}|{st.st_mtime_ns}|{st.st_size}".encode()).hexdigest()
    out = os.path.join(cache, f"{tag}.jpg")
    if not os.path.exists(out):
        with gen_lock:
            im = Image.open(full)
            im.draft("RGB", (size * 2, size * 2))
            im = ImageOps.exif_transpose(im).convert("RGB")
            im.thumbnail((size, size), Image.LANCZOS)
            im.save(out + ".part", "JPEG", quality=85)
            os.replace(out + ".part", out)
    return out


def face_crop(shoot, key, box, size=96):
    """A square crop around one face, from the preview."""
    im = Image.open(shoot.preview(key)).convert("RGB")
    W, H = im.size
    x, y, w, h = box
    cx, cy, r = (x + w / 2) * W, (y + h / 2) * H, max(w * W, h * H) * 0.8
    im = im.crop((int(cx - r), int(cy - r), int(cx + r), int(cy + r))).resize((size, size), Image.LANCZOS)
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=88)
    return buf.getvalue()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def send(self, code, body, ctype="application/json", cache=False):
        if isinstance(body, (dict, list)):
            body = json.dumps(body).encode()
        elif isinstance(body, str):
            body = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "max-age=86400" if cache else "no-store")
        self.end_headers()
        self.wfile.write(body)

    def stream_events(self):
        """GET /api/events: one long response, a message per event (SSE)."""
        q = events.listen()
        try:
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(b"retry: 2000\n\n")
            self.wfile.flush()
            while True:
                try:
                    kind, data = q.get(timeout=15)
                    self.wfile.write(f"event: {kind}\ndata: {json.dumps(data)}\n\n".encode())
                except queue.Empty:
                    self.wfile.write(b": still here\n\n")   # keeps the line open, notices closed tabs
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass
        finally:
            events.stop(q)

    def send_file(self, path, ctype, cache=True):
        with open(path, "rb") as fh:
            self.send(200, fh.read(), ctype, cache=cache)

    def read_json(self):
        n = int(self.headers.get("Content-Length", 0))
        return json.loads(self.rfile.read(n) or b"{}")

    def shoot_key(self, prefix):
        s = current["shoot"]
        if not s:
            return None, None
        key = unquote(self.path[len(prefix):].split("?")[0])
        return (s, key) if key in s.by_key else (s, None)

    def do_GET(self):
        path = self.path.split("?")[0]
        query = {k: v[0] for k, v in parse_qs(urlsplit(self.path).query).items()}
        s = current["shoot"]
        try:
            if path in ("/", "/index.html"):
                self.send_file(os.path.join(APP, "editor.html"), "text/html; charset=utf-8", cache=False)
            elif path.startswith("/web/") and path.count("/") == 2:
                # The editor's own files: editor.css, render.js, app.js
                f = os.path.join(APP, "web", path[5:])
                kind = {".js": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8"}.get(os.path.splitext(f)[1])
                if kind and os.path.isfile(f):
                    self.send_file(f, kind, cache=False)
                else:
                    self.send(404, {"error": "not found"})
            elif path == "/api/events":
                return self.stream_events()
            elif path.startswith("/api/photoinfo/"):
                key = unquote(path[len("/api/photoinfo/"):])
                if not s or key not in s.by_key:
                    return self.send(404, {"error": "not found"})
                self.send(200, cleanup.photo_info(sys.modules[__name__], s, key))
            elif path == "/api/taste":
                self.send(200, taste.describe(sys.modules[__name__]))
            elif path == "/api/deliver":
                with deliver_lock:
                    st = dict(deliver_state)
                if s:
                    st["settings"] = delivery.settings(sys.modules[__name__], s)
                    st["best"] = sum(1 for p in s.photos if p.get("best") and not p.get("aside"))
                    st["signature"] = sum(1 for p in s.photos if p.get("sig") and not p.get("aside"))
                self.send(200, st)
            elif path == "/api/extras":
                self.send(200, extras.status())
            elif path == "/api/version":
                self.send(200, code_version())
            elif path == "/api/clients":
                self.send(200, {"clients": list_clients(), "current": s.name if s else None})
            elif path == "/api/photos":
                if not s:
                    return self.send(200, {"photos": [], "client": None})
                self.send(200, {"photos": s.refresh(), "client": s.name})
            elif path == "/api/edits":
                self.send(200, s.edits() if s else {})
            elif path == "/api/cleanup":
                with cleanup_lock:
                    st = dict(cleanup_state)
                self.send(200, dict(st, **cleanup.suggestions(sys.modules[__name__], s)) if s else st)
            elif path == "/api/prepare":
                with prep_lock:
                    self.send(200, dict(prep_state))
            elif path == "/api/export":
                with export_lock:
                    self.send(200, dict(export_state, queued=export_q.qsize()))
            elif path == "/api/people":
                t = get_shoot(query.get("client")) if "client" in query else s
                self.send(200, people.summary(t) if t else {"ready": False})
            elif path == "/api/folders/tree":
                self.send(200, {"folders": folder_tree(CLIENTS)})
            elif path == "/api/folders":
                rel = unquote(self.path.split("path=", 1)[1].split("&")[0]) if "path=" in self.path else ""
                data = folder_listing(rel)
                self.send(200, data) if data else self.send(404, {"error": "not found"})
            elif path.startswith(("/file-thumb/", "/file-card/", "/file-view/")):
                kind = path.split("/", 2)[1]   # thumb (lists), card (client covers), view (large)
                f = file_image(unquote(path.split("/", 2)[2]), {"file-thumb": THUMB, "file-card": CARD}.get(kind, PREVIEW))
                self.send_file(f, "image/jpeg") if f else self.send(404, {"error": "not found"})
            elif path.startswith("/segment/"):
                # /segment/<subject|sky|greenery|ground|water|people|person:p3|face:eyes[:p3]|detail|lens:..>/<photo>: a mask outline (PNG)
                name, _, key = unquote(path[len("/segment/"):]).partition("/")
                f = mask_source_file(s, key, name) if s and key in s.by_key else None
                kind = {".jpg": "image/jpeg", ".json": "application/json"}.get(os.path.splitext(f or "")[1], "image/png")
                self.send_file(f, kind, cache=False) if f else self.send(404, {"error": "not found"})
            elif path.startswith("/api/maskinfo/"):
                # Who the Masks tab can select in this photo.
                key = unquote(path[len("/api/maskinfo/"):])
                if not s or key not in s.by_key:
                    return self.send(404, {"error": "not found"})
                faces = s.store.get("people.json", {}).get("faces", {}).get(key, [])
                info = people.names(s)
                pids = sorted({pid for _, pid in faces if pid})
                self.send(200, {"persons": [{"pid": pid, "name": info.get(pid, {}).get("name") or f"Person {pid[1:]}"}
                                            for pid in pids]})
            elif path.startswith("/face/"):
                t = get_shoot(query.get("client")) if "client" in query else s
                c = people.cover(t, unquote(path[len("/face/"):])) if t else None
                if not c or c[0] not in t.by_key:
                    return self.send(404, {"error": "not found"})
                size = min(max(int(query.get("size", 96)), 48), 480)
                self.send(200, face_crop(t, *c, size=size), "image/jpeg")
            elif path.startswith(("/preview/", "/mask/", "/thumb/", "/api/autocrop/")):
                prefix = "/" + path.split("/")[1] + "/" if not path.startswith("/api/") else "/api/autocrop/"
                shoot, key = self.shoot_key(prefix)
                if not key:
                    return self.send(404, {"error": "not found"})
                if prefix == "/preview/":
                    self.send_file(shoot.preview(key), "image/jpeg")
                elif prefix == "/mask/":
                    self.send_file(shoot.mask(key), "image/png")
                elif prefix == "/thumb/":
                    self.send_file(shoot.thumb(key), "image/jpeg")
                else:
                    aspect = "orig"
                    if "aspect=" in self.path:
                        aspect = unquote(self.path.split("aspect=", 1)[1].split("&")[0])
                    c = auto_crop(shoot, key, aspect)
                    self.send(200, {"crop": c} if c is not None else {"error": "no people found"})
            else:
                self.send(404, {"error": "not found"})
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as e:
            self.send(500, {"error": str(e)})

    def upload(self):
        """POST /api/upload?path=<client or client/Originals/...>&name=<file>:
        the body is one photo, written into that client's Originals folder
        (dropped onto the Clients page). Never overwrites: a name that's
        already there is skipped."""
        n = int(self.headers.get("Content-Length", 0))
        q = {k: v[0] for k, v in parse_qs(urlsplit(self.path).query).items()}
        parts = [p for p in q.get("path", "").split("/") if p not in ("", ".", "..")]
        if len(parts) == 1:
            parts.append("Originals")   # dropped on the client itself
        name = os.path.basename(q.get("name", "").replace("\\", "/"))
        full = client_path("/".join(parts))
        err = None
        if len(parts) < 2 or parts[1] != "Originals" or not full or not os.path.isdir(os.path.join(CLIENTS, parts[0])):
            err = "Photos can only be added to a client's Originals folder"
        elif not name or name.startswith(".") or not name.lower().endswith(PHOTO_EXT):
            err = "Only JPEG photos can be added"
        elif n > UPLOAD_MAX:
            err = "That file is too big"
        dst = os.path.join(full, name) if full else None
        if err or os.path.exists(dst):
            # Read and drop the body, so the connection stays usable.
            while n > 0:
                n -= len(self.rfile.read(min(n, 1 << 20)) or b"x" * n)
            return self.send(200, {"skipped": err or "already there", "name": name}) if not err else self.send(400, {"error": err})
        os.makedirs(full, exist_ok=True)
        tmp = os.path.join(full, "." + name + ".part")
        with open(tmp, "wb") as fh:
            left = n
            while left > 0:
                chunk = self.rfile.read(min(left, 1 << 20))
                if not chunk:
                    break
                fh.write(chunk)
                left -= len(chunk)
        if left:
            os.remove(tmp)
            return self.send(400, {"error": "The copy was cut off"})
        os.replace(tmp, dst)
        self.send(200, {"ok": True, "name": name})

    def do_POST(self):
        path = self.path.split("?")[0]
        s = current["shoot"]
        if path == "/api/upload":
            try:
                return self.upload()
            except (BrokenPipeError, ConnectionResetError):
                return
            except Exception as e:
                return self.send(500, {"error": str(e)})
        try:
            body = self.read_json()
            if path == "/api/clients/new":
                name = safe_folder_name(body.get("name", ""))
                if not name:
                    return self.send(400, {"error": "Please enter a name"})
                folder = os.path.join(CLIENTS, name)
                if os.path.exists(folder):
                    return self.send(400, {"error": "A client with that name already exists"})
                os.makedirs(os.path.join(folder, "Originals"))
                open_shoot(name)
                subprocess.run(["open", os.path.join(folder, "Originals")])
                self.send(200, {"ok": True, "name": name})
            elif path == "/api/clients/meta":
                # {"name": client, "due": "YYYY-MM-DD" or "", "delivered": true/false, "cover": photo or ""}
                t = get_shoot(body.get("name"))
                if not t:
                    return self.send(404, {"error": "no such client"})
                meta = t.store.get("client.json", {})
                if "due" in body:
                    due = str(body["due"] or "")
                    if due and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", due):
                        return self.send(400, {"error": "bad date"})
                    if due:
                        meta["due"] = due
                    else:
                        meta.pop("due", None)
                if "cover" in body:   # a photo in Originals, or "" for the automatic choice
                    if body["cover"] and body["cover"] not in t.by_key:
                        return self.send(400, {"error": "no such photo"})
                    if body["cover"]:
                        meta["cover"] = body["cover"]
                    else:
                        meta.pop("cover", None)
                if "delivered" in body:
                    if body["delivered"]:
                        meta["delivered"] = time.strftime("%Y-%m-%d")
                    else:
                        meta.pop("delivered", None)
                t.store.put("client.json", meta)
                self.send(200, {"ok": True})
            elif path == "/api/clients/open":
                open_shoot(body.get("name", ""))
                self.send(200, {"ok": True})
            elif path == "/api/clients/reveal":
                if not s:
                    return self.send(400, {"error": "No client open"})
                subprocess.run(["open", s.exports if body.get("what") == "exports" and os.path.isdir(s.exports) else s.originals])
                self.send(200, {"ok": True})
            elif path == "/api/folders/reveal":
                full = client_path(str(body.get("path", "")))
                if not full or not os.path.exists(full):
                    return self.send(404, {"error": "not found"})
                subprocess.run(["open", "-R", full] if os.path.isfile(full) else ["open", full])
                self.send(200, {"ok": True})
            elif not s:
                self.send(400, {"error": "No client open"})
            elif path == "/api/prepare":
                started = start_prepare(s, bool(body.get("redo_picks")))
                self.send(200, {"ok": started})
            elif path == "/api/edits":
                # {"items": {"photo key": {...settings...} or null}}
                items = body.get("items", {})
                with s.lock, s.store.tx():   # one transaction: no lost updates from other writers
                    e = s.edits()
                    before = {k: e.get(k) for k in items}
                    for key, st in items.items():
                        if key not in s.by_key:
                            continue
                        clean = {k: int(v) for k, v in (st or {}).items()
                                 if isinstance(v, (int, float)) and not isinstance(v, bool) and int(v) != 0}
                        masks = clean_masks((st or {}).get("masks"))
                        if masks:
                            clean["masks"] = masks
                        if clean:
                            e[key] = clean
                        else:
                            e.pop(key, None)
                    s.save_edits(e)
                    # When each photo last changed (Home: out-of-date exports, Continue).
                    now = time.time()
                    moved = {k: now for k in items if k in s.by_key and e.get(k) != before.get(k)}
                    if moved:
                        changed = s.store.get("changed.json", {})
                        changed.update(moved)
                        s.store.put("changed.json", changed)
                self.send(200, {"ok": True, "count": len(e)})
            elif path == "/api/best":
                key = body.get("name")
                if key not in s.by_key:
                    return self.send(404, {"error": "not found"})
                self.send(200, s.set_best(key, bool(body.get("best"))))
            elif path == "/api/cleanup":
                self.send(200, {"ok": start_cleanup(s)})
            elif path == "/api/deliver":
                kind = "signature" if body.get("kind") == "signature" else "best"
                self.send(200, {"ok": start_deliver(s, kind)})
            elif path == "/api/deliver/settings":
                self.send(200, delivery.save_settings(sys.modules[__name__], s, body))
            elif path == "/api/signature":
                # {"names": [...], "on": true/false}
                with s.lock:
                    sig = set(s.store.get("signature.json", []))
                    for k in body.get("names", []):
                        if k in s.by_key:
                            (sig.add if body.get("on") else sig.discard)(k)
                            taste.log(s, "signature_add" if body.get("on") else "signature_remove", k)
                    s.store.put("signature.json", sorted(sig))
                s.refresh()
                self.send(200, {"count": len(sig)})
            elif path == "/api/taste":
                taste.set_on(sys.modules[__name__], body.get("on", True))
                self.send(200, taste.describe(sys.modules[__name__]))
            elif path == "/api/extras/install":
                # Fine edges for Lens blur: only when the user clicks Download.
                self.send(200, {"ok": extras.install(on_done=segments.reset_matte)})
            elif path == "/api/taste/learn":
                taste.learn(sys.modules[__name__])
                self.send(200, taste.describe(sys.modules[__name__]))
            elif path == "/api/taste/forget":
                taste.forget(sys.modules[__name__])
                self.send(200, taste.describe(sys.modules[__name__]))
            elif path == "/api/cleanup/keep":
                names = [k for k in body.get("names", []) if k in s.by_key]
                for k in names:
                    taste.log(s, "keep", k)
                self.send(200, cleanup.keep(sys.modules[__name__], s, names))
            elif path == "/api/aside":
                # {"names": [...], "on": true/false, "reasons": [...]}
                for k in body.get("names", []):
                    if k in s.by_key:
                        taste.log(s, "aside" if body.get("on") else "bring_back", k)
                self.send(200, cleanup.set_aside(sys.modules[__name__], s, body.get("names", []), bool(body.get("on")), body.get("reasons")))
            elif path == "/api/groups":
                s.set_groups(body.get("items", {}))
                self.send(200, {"ok": True})
            elif path == "/api/people":
                t = get_shoot(body["client"]) if body.get("client") else s
                if not t:
                    return self.send(404, {"error": "no such client"})
                people.set_name(t, str(body.get("id", "")), body.get("name"), body.get("role"))
                self.send(200, people.summary(t))
            elif path == "/api/people/apply":
                # Fill in suggested groups; keeps groups you set unless "replace".
                sug = people.summary(s).get("suggest", {})
                items = {k: g for k, g in sug.items()
                         if k in s.by_key and (body.get("replace") or not s.by_key[k]["group"])}
                s.set_groups(items)
                self.send(200, {"ok": True, "count": len(items)})
            elif path == "/api/export":
                keys = [k for k in body.get("names", []) if k in s.by_key]
                with export_lock:
                    if export_q.qsize() == 0 and export_state["current"] is None:
                        export_state.update(total=0, done=0, errors=[])
                    export_state["total"] += len(keys)
                    export_state["folder"] = s.exports
                for k in keys:
                    export_q.put((s, k))
                events.send("export", client=s.name)
                self.send(200, {"ok": True, "queued": len(keys)})
            else:
                self.send(404, {"error": "not found"})
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as e:
            self.send(500, {"error": str(e)})


def main():
    last = read_json(SETTINGS_FILE, {}).get("last")
    names = [c["name"] for c in list_clients()]
    if last in names:
        open_shoot(last)
    elif names:
        open_shoot(names[-1])
    for sig in (signal.SIGTERM, signal.SIGHUP):
        signal.signal(sig, quit_cleanly)
    srv = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    print(f"Photo Studio running at http://127.0.0.1:{PORT}/", flush=True)
    print("Leave this window open while you work. Close it to stop.", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        close_stores()


if __name__ == "__main__":
    main()
