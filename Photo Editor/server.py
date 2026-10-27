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

LUMA = np.array([0.299, 0.587, 0.114], dtype=np.float32)


# ---------------------------------------------------------------------------
# The edit itself. web/render.js has the same math in JavaScript for the live
# preview; keep the two in step.

def settings_to_params(s):
    g = lambda k: float(s.get(k, 0)) / 100.0
    return {
        "ev": g("exposure") * 1.5, "pev": g("p_exposure"), "bev": g("b_exposure"),
        "warm": g("warmth"), "pwarm": g("p_warmth"), "bwarm": g("b_warmth"),
        "tint": g("tint"), "con": g("contrast"), "hi": g("highlights"),
        "sh": g("shadows"), "blk": g("blacks"), "vib": g("vibrance"), "sat": g("saturation"),
        "bsat": g("b_saturation"), "blur": g("blur"),
        # Look (see LOOK_KEYS): scaled by the look's strength.
        "look": any(s.get(k) for k in LOOK_KEYS), "S": 1 - g("look_less"),
        "lb": g("l_bright"), "lc": g("l_contrast"), "lf": g("l_fade"), "ls": g("l_sat"),
        "gh": g("g_hue"), "gs": g("g_sat"), "gl": g("g_lum"),
        "shh": float(s.get("sh_hue", 0)), "sha": g("sh_amt"), "hih": float(s.get("hi_hue", 0)), "hia": g("hi_amt"),
        "vg": g("vignette"), "gr": g("grain"),
        "masks": [mk for mk in s.get("masks") or [] if mk.get("on", True) and mk.get("adj")],
    }


# Look settings, on top of the per-photo sliders. Hues are degrees (0-360),
# the rest -100..100 like the sliders; "look" is just which look was applied.
LOOK_KEYS = ("l_bright", "l_contrast", "l_fade", "l_sat", "g_hue", "g_sat", "g_lum",
             "sh_hue", "sh_amt", "hi_hue", "hi_amt", "vignette", "grain")
GREEN_HUE, GREEN_WIDTH = 95.0, 55.0   # foliage: yellow-green to green
SQ3 = 1 / np.sqrt(3)


def smooth(t):
    t = np.clip(t, 0, 1)
    return t * t * (3 - 2 * t)


def grain_noise(gx, gy):
    """Fixed noise in -0.5..0.5 per whole-number position (same hash as web/render.js)."""
    n = gx.astype(np.uint32) * np.uint32(374761393) + gy.astype(np.uint32) * np.uint32(668265263)
    n = (n ^ (n >> np.uint32(13))) * np.uint32(1274126177)
    n = n ^ (n >> np.uint32(16))
    return (n & np.uint32(0xFFFF)).astype(np.float32) / 65535 - 0.5


def look_pass(out, m, p, pos):
    """The look: tone, colour grading, greens, vignette and grain.
    m: refined people mask (skin is kept more natural); pos: pixel positions
    for vignette and grain, or None."""
    S = p["S"]
    kp = 1 - 0.6 * m
    y = np.maximum(out @ LUMA, 1e-4)
    t = np.clip(y, 0, 1)
    if p["lb"]:
        t = np.power(t, 1 - 0.35 * p["lb"] * S)
    if p["lc"]:
        t = t + p["lc"] * S * 0.5 * (smooth(t) - t)
    if p["lf"] > 0:
        f = 0.16 * p["lf"] * S
        t = f + t * (1 - f)
    elif p["lf"] < 0:
        bp = -0.08 * p["lf"] * S
        t = np.clip((t - bp) / (1 - bp), 0, 1)
    out *= (t / y)[..., None]

    if p["ls"]:
        lum = (out @ LUMA)[..., None]
        out = lum + (out - lum) * (1 + p["ls"] * S * 0.6 * kp)[..., None]

    if p["gh"] or p["gs"] or p["gl"]:
        r, g, b = out[..., 0], out[..., 1], out[..., 2]
        a, bb = r - (g + b) / 2, 0.8660254 * (g - b)
        hue = np.degrees(np.arctan2(bb, a))
        d = (hue - GREEN_HUE + 180) % 360 - 180
        w = smooth(1 - np.abs(d) / GREEN_WIDTH) * np.clip(np.hypot(a, bb) / 0.12, 0, 1) * kp * S
        th = np.radians(30.0) * p["gh"] * w
        c, sn = np.cos(th), np.sin(th)
        mean = (r + g + b) / 3
        rot = np.stack([r * c + SQ3 * (b - g) * sn + mean * (1 - c),
                        g * c + SQ3 * (r - b) * sn + mean * (1 - c),
                        b * c + SQ3 * (g - r) * sn + mean * (1 - c)], -1)
        lum = (rot @ LUMA)[..., None]
        out = (lum + (rot - lum) * (1 + p["gs"] * w)[..., None]) * (1 + 0.35 * p["gl"] * w)[..., None]

    for hue, amt, wt in ((p["shh"], p["sha"], (1 - t) ** 2), (p["hih"], p["hia"], t * t)):
        if amt:
            h = np.radians(hue)
            col = np.array([np.cos(h), np.cos(h - 2.0943951), np.cos(h + 2.0943951)], np.float32)
            out = out + col * (0.18 * amt * S * wt * kp)[..., None]

    if pos is not None and p["vg"]:
        xs, ys = pos["x"], pos["y"]
        x0, y0, x1, y1 = pos["frame"]
        hw, hh = (x1 - x0) / 2, (y1 - y0) / 2
        cx, cy = pos["center"]
        d = np.sqrt(((xs - cx) / hw) ** 2 + ((ys - cy) / hh) ** 2) / 1.4142
        out = out * (1 + p["vg"] * S * 0.55 * smooth((d - 0.35) / 0.75))[..., None]

    if pos is not None and p["gr"]:
        # Grain is laid out on the preview's pixel grid, so it looks the same in
        # the editor and in the full-size export (smoothly scaled up there).
        gx, gy = pos["gx"], pos["gy"]
        x0, y0 = np.floor(gx), np.floor(gy)
        fx, fy = gx - x0, gy - y0
        n = ((grain_noise(x0, y0) * (1 - fx) + grain_noise(x0 + 1, y0) * fx) * (1 - fy)
             + (grain_noise(x0, y0 + 1) * (1 - fx) + grain_noise(x0 + 1, y0 + 1) * fx) * fy)
        out = out + (n * 0.09 * p["gr"] * S * (0.4 + 2.4 * t * (1 - t)))[..., None]
    return out


def look_center(m):
    """Where a vignette centres: the frame centre pulled 60% toward the people."""
    tot = float(m.sum())
    if tot < 0.01 * m.size:
        return 0.5, 0.5
    H, W = m.shape
    cx = float((m.sum(0) * (np.arange(W) + 0.5)).sum()) / tot / W
    cy = float((m.sum(1) * (np.arange(H) + 0.5)).sum()) / tot / H
    return 0.5 + 0.6 * (cx - 0.5), 0.5 + 0.6 * (cy - 0.5)


def look_pos(s, W, H, rows, gscale, center):
    """Pixel positions (0..1 of the full photo) for rows of a W x H photo."""
    l, t = s.get("crop_l", 0) / 10000.0, s.get("crop_t", 0) / 10000.0
    r, b = s.get("crop_r", 0) / 10000.0, s.get("crop_b", 0) / 10000.0
    x0, y0, x1, y1 = l, t, 1 - r, 1 - b
    cx = min(max(center[0], x0), x1)
    cy = min(max(center[1], y0), y1)
    xi = np.arange(W, dtype=np.float32)[None, :]
    yi = rows.astype(np.float32)[:, None]
    return {"x": (xi + 0.5) / W, "y": (yi + 0.5) / H, "frame": (x0, y0, x1, y1), "center": (cx, cy), "aspect": W / H,
            "gx": np.broadcast_to(xi * gscale, (len(rows), W)), "gy": np.broadcast_to(yi * gscale, (len(rows), W))}


def refine_mask(m):
    """Vision's mask fades softly into the background; firm it up so
    background edits don't spill onto people (and vice versa)."""
    t = np.clip((m - 0.3) / 0.4, 0, 1)
    return t * t * (3 - 2 * t)


# ---------------------------------------------------------------------------
# Masks: local adjustments. Each mask is a list of parts combined in order
# (the first is the base; later ones add, subtract or intersect), plus its own
# sliders. Outlines (subject, people, each person, sky) come from segments.py;
# gradients and ranges are worked out per pixel. Portrait parts ("face": skin,
# eyes, lips, teeth, brows) come from segments.face_parts(). editor.html has the
# same math.

MASK_ADJ = ("exposure", "contrast", "highlights", "shadows", "warmth", "tint", "saturation", "smooth", "whiten")
ONE_SIDED = ("smooth", "whiten")   # 0..100
PART_NUM = {"linear": ("x1", "y1", "x2", "y2"), "radial": ("cx", "cy", "rx", "ry", "feather"),
            "range": ("lo", "hi", "soft"), "color": ("hue", "width")}
SCENE_PARTS = ("sky", "greenery", "ground", "water")   # from segments.sky() / scene_area()
PART_TYPES = ("subject", "people", "background", "person", "face") + SCENE_PARTS + tuple(PART_NUM)


def clean_masks(v):
    """Keep only well-formed masks from the editor."""
    out = []
    for mk in (v if isinstance(v, list) else [])[:12]:
        if not isinstance(mk, dict):
            continue
        parts = []
        for pt in (mk.get("parts") if isinstance(mk.get("parts"), list) else [])[:6]:
            if not isinstance(pt, dict) or pt.get("type") not in PART_TYPES:
                continue
            q = {"type": pt["type"]}
            if pt.get("op") in ("add", "subtract", "intersect"):
                q["op"] = pt["op"]
            if pt.get("invert"):
                q["invert"] = True
            for k in PART_NUM.get(pt["type"], ()):
                try:
                    q[k] = round(float(pt.get(k, 0)), 4)
                except (TypeError, ValueError):
                    q[k] = 0.0
            if pt["type"] == "person":
                q["pid"] = str(pt.get("pid", ""))[:8]
            if pt["type"] == "face":
                if pt.get("region") not in segments.FACE_REGIONS:
                    continue
                q["region"] = pt["region"]
                if pt.get("pid"):
                    q["pid"] = str(pt["pid"])[:8]
            parts.append(q)
        if not parts:
            continue
        adj = {}
        for k, val in (mk.get("adj") if isinstance(mk.get("adj"), dict) else {}).items():
            if k in MASK_ADJ and isinstance(val, (int, float)) and int(val):
                adj[k] = max(0 if k in ONE_SIDED else -100, min(100, int(val)))
        clean = {"name": str(mk.get("name", ""))[:40], "on": mk.get("on", True) is not False,
                 "parts": parts, "adj": adj}
        if mk.get("from"):   # copied by "Apply masks to whole scene" from this photo
            clean["from"] = str(mk["from"])[:200]
        out.append(clean)
    return out


def face_source(pt):
    return "face:" + pt.get("region", "") + (":" + pt["pid"] if pt.get("pid") else "")


def mask_sources(s):
    """Outlines the masks in settings s need: 'people', 'subject', 'sky' (and the
    other SCENE_PARTS), 'person:p3',
    'face:eyes', 'face:eyes:p3', and 'detail' for Smooth skin."""
    need = set()
    for mk in s.get("masks") or []:
        if mk.get("adj", {}).get("smooth"):
            need.add("detail")
        for pt in mk.get("parts", []):
            t = pt.get("type")
            if t in ("people", "background"):
                need.add("people")
            elif t == "subject" or t in SCENE_PARTS:
                need.add(t)
            elif t == "person":
                need.add("person:" + pt.get("pid", ""))
            elif t == "face":
                need.add(face_source(pt))
    return need


def hue_chroma(out):
    r, g, b = out[..., 0], out[..., 1], out[..., 2]
    a, bb = r - (g + b) / 2, 0.8660254 * (g - b)
    return np.degrees(np.arctan2(bb, a)), np.hypot(a, bb)


def part_weight(pt, out, src, pos):
    t = pt["type"]
    shape = out.shape[:2]
    if t == "subject" or t in SCENE_PARTS:
        w = src.get(t)
    elif t == "people":
        w = src.get("people")
    elif t == "background":
        w = None if src.get("people") is None else 1 - src["people"]
    elif t == "person":
        w = src.get("person:" + pt.get("pid", ""))
    elif t == "face":
        w = src.get(face_source(pt))
    elif t == "linear":
        a = pos["aspect"]
        X, Y = pos["x"] * a, pos["y"]
        dx, dy = (pt["x2"] - pt["x1"]) * a, pt["y2"] - pt["y1"]
        n = max(dx * dx + dy * dy, 1e-6)
        w = 1 - smooth(((X - pt["x1"] * a) * dx + (Y - pt["y1"]) * dy) / n)
    elif t == "radial":
        d = np.sqrt(((pos["x"] - pt["cx"]) / max(pt["rx"], 1e-3)) ** 2 + ((pos["y"] - pt["cy"]) / max(pt["ry"], 1e-3)) ** 2)
        f = max(pt["feather"] / 100, 0.01)
        w = 1 - smooth((d - (1 - f)) / f)
    elif t == "range":
        L = np.clip(out @ LUMA, 0, 1) * 100
        sf = max(pt["soft"], 1.0)
        w = smooth((L - (pt["lo"] - sf)) / sf) * smooth(((pt["hi"] + sf) - L) / sf)
    else:  # color
        hue, ch = hue_chroma(out)
        d = (hue - pt["hue"] + 180) % 360 - 180
        w = smooth(1 - np.abs(d) / max(pt["width"], 1.0)) * np.clip(ch / 0.08, 0, 1)
    if w is None:
        w = np.zeros(shape, np.float32)
    w = np.broadcast_to(w, shape)
    return 1 - w if pt.get("invert") else w


def mask_weight(mk, out, src, pos):
    w = None
    for pt in mk["parts"]:
        c = part_weight(pt, out, src, pos)
        op = pt.get("op", "add")
        if w is None:
            w = c
        elif op == "add":
            w = np.maximum(w, c)
        elif op == "subtract":
            w = w * (1 - c)
        else:
            w = w * c
    return w


def local_adjust(out, adj):
    """A mask's sliders, same meaning as the main ones."""
    g = lambda k: adj.get(k, 0) / 100.0
    k = 2.0 ** (g("exposure") * 1.5 / 2.2)
    w = g("warmth")
    o = out * np.array([(1 + 0.12 * w) * k, (1 - 0.08 * g("tint")) * k, (1 - 0.12 * w) * k], np.float32)
    y = np.maximum(o @ LUMA, 1e-4)
    yc = np.minimum(y, 1.0)
    t = np.clip((yc - 0.45) / 0.55, 0, 1)
    hw = t * t * (3 - 2 * t) * (1.15 - yc)
    y2 = np.clip(yc + g("shadows") * 0.8 * yc * (1 - yc) ** 2 + g("highlights") * 0.5 * hw, 0, 1)
    y3 = y2 + g("contrast") * 0.35 * (y2 * y2 * (3 - 2 * y2) - y2)
    o = o * (y3 / y)[..., None]
    if g("saturation"):
        lum = (o @ LUMA)[..., None]
        o = lum + (o - lum) * (1 + g("saturation"))
    if g("whiten"):
        # Teeth and eye whites: less yellow, a little brighter.
        a = g("whiten")
        lum = o @ LUMA
        o = lum[..., None] + (o - lum[..., None]) * (1 - 0.6 * a)
        y = np.maximum(lum, 1e-4)
        o = o * ((y + 0.3 * a * np.clip(y, 0, 1) * (1 - np.clip(y, 0, 1))) / y)[..., None]
    return o


def smooth_skin(out, rgb, amt, detail):
    """Smooth skin: take away the preview-scale blotchy detail (segments.detail()),
    scaled by how much brighter or darker the edit has made the pixel."""
    gain = np.clip((out @ LUMA) / np.maximum(rgb @ LUMA, 0.02), 0, 4)
    return out - detail * (amt * gain)[..., None]


def render(rgb, m, p, pos=None, src=None):
    """rgb: float32 (..., 3) in 0..1, m: refined mask (...,) in 0..1.
    pos: pixel positions from look_pos(), for vignette, grain and gradients;
    src: mask outlines for these pixels ({"people": ..., "subject": ...})."""
    bg = 1 - m
    ev = p["ev"] + m * p["pev"] + bg * p["bev"]
    w = p["warm"] + m * p["pwarm"] + bg * p["bwarm"]
    out = np.empty_like(rgb)
    # White balance, then exposure (2^(ev/2.2) is ev stops in linear light).
    k = np.power(2.0, ev / 2.2)
    out[..., 0] = rgb[..., 0] * (1 + 0.12 * w) * k
    out[..., 1] = rgb[..., 1] * (1 - 0.08 * p["tint"]) * k
    out[..., 2] = rgb[..., 2] * (1 - 0.12 * w) * k

    # Tone: shadows, highlights and contrast on brightness, applied as a
    # ratio so colours keep their hue.
    y = np.maximum(out @ LUMA, 1e-4)
    yc = np.minimum(y, 1.0)
    # Highlights work on the bright end only (sky, haze, bright water):
    # strongest around 0.8-0.95, gentler on pure white, ~nothing on midtones.
    t = np.clip((yc - 0.45) / 0.55, 0, 1)
    hw = t * t * (3 - 2 * t) * (1.15 - yc)
    y2 = yc + p["sh"] * 0.8 * yc * (1 - yc) ** 2 + p["hi"] * 0.5 * hw
    y2 = np.clip(y2, 0, 1)
    y3 = y2 + p["con"] * 0.35 * (y2 * y2 * (3 - 2 * y2) - y2)
    # Blacks: negative moves the black point up (cuts haze, deepens darks),
    # positive lifts the darks for a faded look.
    if p["blk"] < 0:
        bp = -0.15 * p["blk"]
        y3 = np.clip((y3 - bp) / (1 - bp), 0, 1)
    elif p["blk"] > 0:
        lf = 0.10 * p["blk"]
        y3 = lf + y3 * (1 - lf)
    out *= (y3 / y)[..., None]

    # Saturation and vibrance (vibrance boosts muted colours most).
    lum = out @ LUMA
    mx = out.max(-1)
    mn = out.min(-1)
    sat = np.clip((mx - mn) / np.maximum(mx, 1e-4), 0, 1)
    f = 1 + p["sat"] + bg * p["bsat"] + p["vib"] * (1 - sat)
    out = lum[..., None] + (out - lum[..., None]) * f[..., None]
    for mk in p["masks"]:
        w = mask_weight(mk, out, src or {}, pos)
        base = out
        if mk["adj"].get("smooth") and (src or {}).get("detail") is not None:
            base = smooth_skin(out, rgb, mk["adj"]["smooth"] / 100.0, src["detail"])
        out = out + (local_adjust(base, mk["adj"]) - out) * w[..., None]
    if p["look"]:
        out = look_pass(out, m, p, pos)
    return np.clip(out, 0, 1, out=out)


lens_blur = segments.lens_blur   # the Lens blur mix (web/render.js's lensImage() matches)


def needs_mask(s):
    return any(s.get(k) for k in ("p_exposure", "p_warmth", "b_exposure", "b_warmth", "b_saturation", "blur") + LOOK_KEYS) \
        or "people" in mask_sources(s)


# Crop and straighten. Stored as whole numbers so they save like sliders:
#   angle: tenths of a degree, positive turns the picture clockwise
#   crop_l/t/r/b: how much to trim from each side, in 1/10000 of the width/height
# editor.html draws the same geometry for the preview.
GEO_KEYS = ("angle", "crop_l", "crop_t", "crop_r", "crop_b")


def fill_scale(W, H, deg):
    """Zoom needed so a rotated photo still fills its frame (no empty corners)."""
    a = abs(np.radians(deg))
    c, s = np.cos(a), np.sin(a)
    return max((W * c + H * s) / W, (W * s + H * c) / H)


def apply_geometry(img, s):
    """img: PIL RGB image (upright). Returns the straightened, cropped image."""
    W, H = img.size
    deg = s.get("angle", 0) / 10.0
    if deg:
        k = fill_scale(W, H, deg)
        a = np.radians(deg)
        c, sn = np.cos(a), np.sin(a)
        cx, cy = W / 2.0, H / 2.0
        # Output pixel -> source pixel (inverse of: rotate clockwise, then zoom).
        A, B, D, E = c / k, sn / k, -sn / k, c / k
        img = img.transform((W, H), Image.AFFINE,
                            (A, B, cx - A * cx - B * cy, D, E, cy - D * cx - E * cy),
                            resample=Image.BICUBIC)
    l, t = s.get("crop_l", 0) / 10000.0, s.get("crop_t", 0) / 10000.0
    r, b = s.get("crop_r", 0) / 10000.0, s.get("crop_b", 0) / 10000.0
    if l or t or r or b:
        img = img.crop((round(l * W), round(t * H), round(W - r * W), round(H - b * H)))
    return img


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
            notes = self.store.get("notes.json", {})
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
                if p["n"] in notes:
                    p["note"] = notes[p["n"]]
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

    def set_note(self, key, text):
        """A note on one photo."""
        text = (text or "").strip()[:500]

        def change(notes):
            if text:
                old = notes.get(key, {})
                notes[key] = {"text": text, "when": time.strftime("%Y-%m-%d %H:%M")}
                if old.get("text") == text:   # unchanged: keep existing reply
                    notes[key] = old
            else:
                notes.pop(key, None)
        with self.lock:
            notes = self.store.update("notes.json", {}, change)
            self.by_key[key]["note"] = notes.get(key)
            if not notes.get(key):
                self.by_key[key].pop("note", None)
            return notes.get(key)

    def note_reply(self, key, reply, done=True):
        """Answer a note (studio_cli.py reply)."""
        def change(notes):
            if key in notes:
                notes[key] = {**notes[key], "reply": (reply or "").strip()[:500], **({"done": True} if done else {})}
                if not done:
                    notes[key].pop("done", None)
        with self.lock:
            notes = self.store.update("notes.json", {}, change)
            if key in self.by_key and notes.get(key):
                self.by_key[key]["note"] = notes[key]
            return notes.get(key)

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
                        "notes": sum(1 for v in st.get("notes.json", {}).values() if not v.get("done")),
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


def prepared_photos(st):
    """Photos the last Prepare covered (older shoots: the ones it analysed).
    st: the client's store."""
    prep = st.get("prepared.json", {})
    if "photos" in prep:
        return set(prep["photos"])
    return set(st.get("analysis.json", {}))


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
# Auto crop (centre the people, headroom)

ASPECTS = {"orig": None, "4:5": 4 / 5, "1:1": 1.0, "16:9": 16 / 9}
HEADROOM = 0.10   # space above the tallest head, as a share of the crop height
FOOTROOM = 0.06   # space below the feet when they're in the photo
MIN_SIZE = 0.55   # never crop tighter than this share of the photo (keeps resolution)


def auto_crop(shoot, key, aspect="orig"):
    raw = np.asarray(Image.open(shoot.mask(key)).convert("L")).astype(np.float32) / 255
    H, W = raw.shape
    person = raw > 0.5
    cols, rows = person.sum(0), person.sum(1)
    xs, ys = np.where(cols > 2)[0], np.where(rows > 2)[0]
    if len(xs) == 0 or len(ys) == 0:
        return None
    x0, x1, y0, y1 = xs[0], xs[-1], ys[0], ys[-1]
    touches_bottom = y1 >= H - 3

    # Crop shape (width / height), turned to match the photo's orientation.
    r = ASPECTS.get(aspect)
    if r is None:
        A = W / H
    elif W >= H:
        A = max(r, 1 / r)
    else:
        A = min(r, 1 / r)

    ch = (y1 - y0) / (1 - HEADROOM - (0 if touches_bottom else FOOTROOM))
    cw = ch * A
    if (x1 - x0) > 0.88 * cw:      # make sure everyone fits side to side
        cw = (x1 - x0) / 0.88
        ch = cw / A
    if ch < MIN_SIZE * H and cw < MIN_SIZE * W:
        ch = max(ch, MIN_SIZE * H, MIN_SIZE * W / A)
        cw = ch * A
    if cw > W:
        cw, ch = W, W / A
    if ch > H:
        ch, cw = H, H * A

    left = (x0 + x1) / 2 - cw / 2
    top = H - ch if touches_bottom else y0 - HEADROOM * ch
    left = min(max(left, 0), W - cw)
    top = min(max(top, 0), H - ch)
    ins = {"crop_l": left / W, "crop_t": top / H,
           "crop_r": (W - left - cw) / W, "crop_b": (H - top - ch) / H}
    if r is None and max(ins.values()) < 0.015:
        return {k: 0 for k in ins}  # already well framed
    return {k: int(round(v * 10000)) for k, v in ins.items()}


# ---------------------------------------------------------------------------
# Prepare: scenes, starting edits and Best Of suggestions for a new shoot.

# Starting points per lighting type (tuned on the first shoot):
# recover bright areas with Highlights, open faces with Shadows/People,
# warm up open shade, Vibrance rather than Saturation to protect skin,
# and keep People/Background close together so hair doesn't get a halo.
RECIPES = {
    "shade": {"exposure": 8, "contrast": 8, "highlights": -30, "shadows": 20, "warmth": 12,
              "vibrance": 15, "p_exposure": 12, "p_warmth": 5, "b_exposure": -8},
    "backlit": {"exposure": 15, "contrast": 5, "highlights": -70, "shadows": 25, "warmth": 10,
                "vibrance": 15, "p_exposure": 25, "p_warmth": 8, "b_exposure": -10},
    "sun": {"highlights": -40, "shadows": 30, "warmth": 5, "vibrance": 10,
            "p_exposure": 10, "b_exposure": -5},
}
PICK_SHARE = 0.13        # suggest about this share of the shoot for Best Of
EYES_OK = 0.17           # eye openness below this looks closed or squinting
LOOKS_BETTER = 0.08      # photo score lead that overrules the sharpest/open-eyes pick

prep_state = {"running": False, "shoot": None, "phase": "", "done": 0, "total": 0, "error": None, "summary": None}
prep_lock = threading.Lock()


def analyse(shoot, key):
    """Brightness/sky/sharpness numbers from the preview (cached)."""
    a_im = Image.open(shoot.preview(key)).convert("RGB")
    small = a_im.copy()
    small.thumbnail((480, 480))
    a = np.asarray(small).astype(np.float32) / 255
    y = a @ LUMA
    top = a[: a.shape[0] // 3]
    mid = (y > 0.2) & (y < 0.8)
    m = a[mid].mean(0) if mid.sum() > 100 else a.reshape(-1, 3).mean(0)
    g = np.asarray(a_im.convert("L"), dtype=np.float32)
    h, w = g.shape
    c = g[int(h * 0.15):int(h * 0.85), int(w * 0.2):int(w * 0.8)]
    lap = c[1:-1, 1:-1] * 4 - c[:-2, 1:-1] - c[2:, 1:-1] - c[1:-1, :-2] - c[1:-1, 2:]
    return {"mean": float(y.mean()), "top_white": float(((top @ LUMA) > 0.93).mean()),
            "top_blue": float(((top[..., 2] - top[..., 0]) > 0.12).mean()),
            "cast": float((m[2] - m[0]) / max(m.mean(), 1e-3)),
            "sharp": float(np.percentile(np.abs(lap), 98))}


def lighting(rows):
    med = lambda k: float(np.median([r[k] for r in rows]))
    if med("top_blue") > 0.5:
        return "sun"
    if med("top_white") > 0.08 or med("mean") > 0.6:
        return "backlit"
    return "shade"


def haze_fix(shoot, key, s):
    """Add Blacks (and a little Exposure back) when the darkest tones are lifted."""
    pv = Image.open(shoot.preview(key)).convert("RGB")
    pv.thumbnail((600, 600))
    mk = Image.open(shoot.mask(key)).convert("L").resize(pv.size, Image.BILINEAR)
    a = np.asarray(pv).astype(np.float32) / 255
    m = refine_mask(np.asarray(mk).astype(np.float32) / 255)
    before = render(a, m, settings_to_params(s)) @ LUMA
    p1 = float(np.percentile(before, 1))
    if p1 < 20 / 255:
        return s
    bp = (p1 - 8 / 255) / (1 - 8 / 255)
    blk = -int(min(80, max(15, round(bp / 0.15 * 100 / 5) * 5)))
    for dexp in (0, 5, 10, 15):
        t = dict(s, blacks=blk, exposure=s.get("exposure", 0) + dexp)
        y = render(a, m, settings_to_params(t)) @ LUMA
        if y.mean() >= before.mean() - 0.03:
            break
    return t


def eye_score(shoot, keys):
    """Weakest eye openness per photo (full resolution), None if no clear faces."""
    if not keys:
        return {}
    res = subprocess.run(["nice", "-n", "10", EYES] + [shoot.original(k) for k in keys],
                         capture_output=True, text=True, timeout=600)
    out = {}
    by_path = {shoot.original(k): k for k in keys}
    for line in res.stdout.splitlines():
        try:
            r = json.loads(line)
        except ValueError:
            continue
        k = by_path.get(r.get("file"))
        if not k or "error" in r:
            continue
        W = r["width"]
        vals = [min(f["left"], f["right"]) for f in r["faces"]
                if f["box"][2] * W >= 120 and f["left"] >= 0 and f["right"] >= 0]
        out[k] = min(vals) if vals else None
    return out


def photo_scores(shoot, keys):
    """Apple's on-device photo score per photo (-1..1, expression, framing,
    light and focus), saved with the client (aesthetics.json). {} without the tool.
    Only used to choose between frames of one moment: it marks down playful
    or storytelling shots (peeking round a tree, walking away), so it never
    decides which moments make Best Of."""
    out = shoot.store.get("aesthetics.json", {})
    todo = [k for k in keys if k not in out]
    if todo and os.path.exists(AESTHETICS):
        by_path = {shoot.preview(k): k for k in todo}
        try:
            res = subprocess.run(["nice", "-n", "10", AESTHETICS] + list(by_path),
                                 capture_output=True, text=True, timeout=600)
        except (subprocess.SubprocessError, OSError):
            return out
        for line in res.stdout.splitlines():
            try:
                r = json.loads(line)
            except ValueError:
                continue
            if r.get("file") in by_path and "score" in r:
                out[by_path[r["file"]]] = r["score"]
        shoot.store.put("aesthetics.json", out)
    return out


def prepare(shoot, redo_picks=False):
    def phase(name, total):
        with prep_lock:
            prep_state.update(phase=name, done=0, total=total)

    def tick():
        with prep_lock:
            prep_state["done"] += 1

    shoot.refresh()
    try:   # what you've taught it so far, across clients
        taste.learn(sys.modules[__name__])
    except Exception as e:
        print("Couldn't update what's learned:", e, flush=True)
    photos = list(shoot.photos)
    keys = [p["n"] for p in photos]
    # Photos added since the last Prepare (a second memory card, say).
    covered = prepared_photos(shoot.store)
    added = [k for k in keys if k not in covered] if shoot.store.has("prepared.json") else []

    # 1. Previews, people outlines and numbers for each photo (resumable).
    stats = shoot.store.get("analysis.json", {})
    phase("Making previews and finding people", len(keys))
    for i, k in enumerate(keys):
        shoot.mask(k)
        shoot.thumb(k)
        if k not in stats:
            stats[k] = analyse(shoot, k)
        if i % 20 == 19:
            shoot.store.put("analysis.json", stats)
        tick()
    shoot.store.put("analysis.json", stats)

    # 1b. Who's in each photo.
    phase("Finding who's in each photo", len(keys))
    people.fingerprint(shoot, keys, tick)
    found = people.find_people(shoot, photos)

    # 2. Starting edits per scene lighting (never overwrites your own settings).
    scenes = {}
    for p in photos:
        scenes.setdefault(p["scene"], []).append(dict(stats[p["n"]], n=p["n"]))
    with shoot.lock:
        edits = shoot.edits()
    todo = [k for k in keys if k not in edits]
    phase("Applying starting edits", len(todo))
    new = {}
    started = {}   # what each photo started with, to learn from your changes
    kinds = {}
    for sid, rows in scenes.items():
        kind = lighting(rows)
        kinds[sid] = kind
        base = taste.starting_edits(sys.modules[__name__], kind, RECIPES[kind])   # plus your habits
        cast = float(np.median([r["cast"] for r in rows]))
        if kind == "shade" and cast > 0.1:   # noticeably blue shade: warm more
            base["warmth"] += 8
        scene_mean = float(np.median([r["mean"] for r in rows]))
        for r in rows:
            if r["n"] not in todo:
                continue
            s = dict(base)
            if kind != "backlit":   # match odd frames to their neighbours
                ev = 2.2 * np.log2(max(scene_mean, 0.05) / max(r["mean"], 0.05))
                s["exposure"] = int(round(s.get("exposure", 0) + np.clip(ev / 1.5 * 100 * 0.5, -15, 15)))
            s = haze_fix(shoot, r["n"], s)
            new[r["n"]] = {k: int(v) for k, v in s.items() if v}
            started[r["n"]] = {"kind": kind, "s": new[r["n"]]}
            tick()
    with shoot.lock:
        edits = shoot.edits()
        for k, s in new.items():
            edits.setdefault(k, s)   # you may have edited while this ran
        shoot.save_edits(edits)
        shoot.store.put("starting.json", {**shoot.store.get("starting.json", {}), **started})

    # 3. Best Of suggestions: sharpest frame per burst, avoiding closed eyes,
    #    or a clearly better-looking frame of the same moment. The first time
    #    for the whole shoot; after photos are added, only for the moments
    #    those new photos make (picks you have stay as they are).
    picks_made = None
    first = redo_picks or not shoot.store.has("best.json")
    if first or added:
        set_aside = shoot.store.get("aside.json", {})
        ordered = sorted((p for p in photos if p["n"] not in set_aside), key=lambda p: (p["t"], p["n"]))
        bursts, cur, prev = [], [], None
        for p in ordered:
            if prev is not None and (p["t"] - prev["t"] > BURST_GAP or p["scene"] != prev["scene"]):
                bursts.append(cur)
                cur = []
            cur.append(p["n"])
            prev = p
        if cur:
            bursts.append(cur)
        target = max(len(bursts), int(round(taste.keep_share(sys.modules[__name__], PICK_SHARE) * len(keys))))
        alloc = [1] * len(bursts)
        while sum(alloc) < min(target, len(keys)):
            i = max(range(len(bursts)), key=lambda j: len(bursts[j]) / (alloc[j] + 1) if alloc[j] < len(bursts[j]) else -1)
            alloc[i] += 1
        groups = []
        for b, k in zip(bursts, alloc):
            for chunk in np.array_split(np.arange(len(b)), k):
                if len(chunk):
                    groups.append([b[i] for i in chunk])
        if not first:
            fresh, had = set(added), set(shoot.store.get("best.json", []))
            groups = [g for g in groups if fresh & set(g) and not had & set(g)]
        phase("Picking the best frames", len(groups))
        best, flags = [], {}
        quality = lambda n: stats[n]["sharp"] - 40 * abs(stats[n]["mean"] - 0.5)
        looks = photo_scores(shoot, keys)
        for g in groups:
            ranked = sorted(g, key=quality, reverse=True)[:4]
            # Among frames nearly as sharp as the sharpest, take the one with
            # the most open eyes (a slight squint still passes a fixed bar).
            close = [n for n in ranked[:3] if quality(n) >= 0.85 * quality(ranked[0])]
            wider = [n for n in ranked if quality(n) >= 0.80 * quality(ranked[0])]
            scores = eye_score(shoot, wider)
            pick = max(close, key=lambda n: (scores.get(n) if scores.get(n) is not None else 0.3, quality(n)))
            # A frame Apple's photo score rates clearly better (expressions,
            # framing) wins instead, as long as nobody's eyes are closed.
            better = [n for n in wider if n in looks and pick in looks and looks[n] >= looks[pick] + LOOKS_BETTER
                      and (scores.get(n) is None or scores[n] >= EYES_OK)]
            if better:
                pick = max(better, key=looks.get)
            # Once it has clearly learned which frames you pick, that decides
            # (never a frame with closed eyes).
            mine = taste.pick_scores(sys.modules[__name__], stats, scores, looks, wider)
            if mine is not None:
                ok = [i for i, n in enumerate(wider) if scores.get(n) is None or scores[n] >= EYES_OK]
                if ok:
                    pick = wider[max(ok, key=lambda i: mine[i])]
            best.append(pick)
            if scores.get(pick) is not None and scores[pick] < EYES_OK:
                flags[pick] = "eyes"
            tick()
        with shoot.lock:
            if not first:   # add to what's there
                best = sorted(set(shoot.store.get("best.json", [])) | set(best))
                flags = {**shoot.store.get("flags.json", {}), **flags}
                picks_made = len(best) - len(shoot.store.get("best.json", []))
            shoot.store.put("best.json", sorted(best))
            shoot.store.put("flags.json", flags)
            # What Prepare suggested, so your changes to it can be learned.
            shoot.store.put("suggested.json", sorted(set(shoot.store.get("suggested.json", [])) | set(best)))
        if first:
            picks_made = len(best)

    shoot.store.put("prepared.json", {"done": True, "when": time.strftime("%Y-%m-%d %H:%M"),
                                             "scenes": {str(k): v for k, v in kinds.items()},
                                             "photos": sorted(keys)})
    shoot.refresh()
    return {"photos": len(keys), "scenes": len(scenes), "edited": len(new), "picks": picks_made,
            "added": len(added), "first_picks": first,
            "people": len(found["people"]),
            "flagged": len(shoot.store.get("flags.json", {}))}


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
STUDIO_FILES = ("edits.json", "best.json", "groups.json", "flags.json", "notes.json", "names.json", "aside.json", "cleanup.json", "signature.json",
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
            elif path == "/api/notes/reply":
                # {"client"?, "name", "reply", "done"?}: answering a note (studio_cli.py)
                t = get_shoot(body["client"]) if body.get("client") else s
                if not t or body.get("name") not in t.by_key:
                    return self.send(404, {"error": "not found"})
                self.send(200, {"note": t.note_reply(body["name"], body.get("reply"), body.get("done", True))})
            elif path == "/api/notes":
                key = body.get("name")
                if key not in s.by_key:
                    return self.send(404, {"error": "not found"})
                self.send(200, {"note": s.set_note(key, body.get("text"))})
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
