"""Outlines for the Masks tab: subject, each person, and sky.

bin/segments (Apple Vision) gives the main subject and up to four separate
people. Group photos often have more, so each named person's outline is built
from three things: Vision's per-person outline when it holds just that one
face, the everyone-outline Prepare already made, and where each person's face
is (people.json). Every person-pixel goes to the nearest of those starting
areas. The sky is found from colour and brightness: bright, blue or white
areas joined to the top of the frame, never on people.

All outlines are grayscale PNGs the size of the preview, cached in
.studio/cache/segments/ (white = selected).
"""
import paths
import functools
import json
import os
import subprocess
import threading

import numpy as np
from PIL import Image, ImageOps
from scipy import ndimage

SEGMENTS = os.path.join(paths.BIN, "segments")
lock = threading.Lock()   # one Vision job at a time (keeps memory low)
_photo_locks, _photo_locks_guard = {}, threading.Lock()


def one_at_a_time(fn):
    """The editor asks for several outlines of a photo at once (Lens blur's
    five layers, say). Each builder runs once per photo and outline; the other
    requests wait and then reuse the saved files, instead of building them
    side by side and tripping over each other's half-written files."""
    @functools.wraps(fn)
    def run(shoot, key, *args):
        with _photo_locks_guard:
            name = tuple(a for a in args if isinstance(a, str))   # e.g. scene_area's "sky"
            lk = _photo_locks.setdefault((fn.__name__, shoot.root, key) + name, threading.Lock())
        with lk:
            return fn(shoot, key, *args)
    return run


def folder(shoot):
    d = shoot.cache("segments")
    os.makedirs(d, exist_ok=True)
    return d


def base(shoot, key):
    return os.path.join(folder(shoot), shoot.cache_name(key).rsplit(".", 1)[0])


def vision(shoot, key):
    """Run bin/segments once per photo; returns {"persons": n, "subject": bool}."""
    b = base(shoot, key)
    info = b + ".json"
    if os.path.exists(info):
        with open(info) as fh:
            return json.load(fh)
    with lock:
        if not os.path.exists(info):
            res = subprocess.run(["nice", "-n", "10", SEGMENTS, shoot.preview(key), b],
                                 capture_output=True, text=True, timeout=180, check=True)
            with open(info + ".part", "w") as fh:
                fh.write(res.stdout.strip() or "{}")
            os.replace(info + ".part", info)
    with open(info) as fh:
        return json.load(fh)


def load(path, size=None):
    im = Image.open(path).convert("L")
    if size and im.size != size:
        im = im.resize(size, Image.BILINEAR)
    return np.asarray(im, np.float32) / 255


def save(arr, path):
    Image.fromarray(np.clip(arr * 255 + 0.5, 0, 255).astype(np.uint8)).save(path + ".part.png")
    os.replace(path + ".part.png", path)


def subject(shoot, key):
    info = vision(shoot, key)
    p = base(shoot, key) + ".subject.png"
    return p if info.get("subject") and os.path.exists(p) else None


@one_at_a_time
def person_masks(shoot, key, faces):
    """{person id: path} for each recognised person in the photo.
    faces: [[box (x, y, w, h, 0..1 top-left), person id or None], ...]."""
    b = base(shoot, key)
    known = [(box, pid) for box, pid in faces if pid]
    out = {pid: f"{b}.{pid}.png" for _, pid in known}
    if all(os.path.exists(p) for p in out.values()):
        return out
    info = vision(shoot, key)
    people = load(shoot.mask(key))
    H, W = people.shape
    centres = {pid: (min(W - 1, int((x + w / 2) * W)), min(H - 1, int((y + h / 2) * H))) for (x, y, w, h), pid in known}
    seeds = np.zeros((H, W), np.int32)   # 0 = unassigned, i + 1 = known[i]
    ids = [pid for _, pid in known]
    # Vision's own per-person outlines, but only when it found everyone
    # separately (with more people it merges some, which misleads).
    if info.get("persons", 0) >= len(known):
        for n in range(1, info.get("persons", 0) + 1):
            inst = load(f"{b}.person{n}.png", (W, H))
            inside = [pid for pid, (cx, cy) in centres.items() if inst[cy, cx] > 0.5]
            if len(inside) == 1:
                seeds[(inst > 0.5) & (seeds == 0)] = ids.index(inside[0]) + 1
    else:
        # The body under each face, biggest faces first so a child held in
        # front of an adult keeps their own body.
        for i in sorted(range(len(known)), key=lambda i: -known[i][0][3]):
            (x, y, w, h), _ = known[i]
            x0, x1 = int((x - 0.2 * w) * W), int((x + 1.2 * w) * W) + 1
            y0, y1 = int((y + h) * H), int((y + h * 7.5) * H) + 1
            col = np.zeros((H, W), bool)
            col[max(0, y0):min(H, y1), max(0, x0):min(W, x1)] = True
            seeds[col & (people > 0.5)] = i + 1
    # Each face, and a little of the body under it, is always that person's.
    for i, ((x, y, w, h), pid) in enumerate(known):
        x0, x1 = int(x * W), int((x + w) * W) + 1
        y0, y1 = int(y * H), int((y + h * 1.6) * H) + 1
        seeds[max(0, y0):min(H, y1), max(0, x0):min(W, x1)] = i + 1
    # Everything else on a person goes to the nearest seed.
    if seeds.any():
        _, (iy, ix) = ndimage.distance_transform_edt(seeds == 0, return_indices=True)
        label = seeds[iy, ix]
    else:
        label = seeds
    for i, pid in enumerate(ids):
        m = (label == i + 1).astype(np.float32)
        m = ndimage.gaussian_filter(m, 1.5)          # soft seams between people
        save(np.minimum(m, 1) * people, out[pid])
    return out


@one_at_a_time
def sky(shoot, key):
    """The sky: the scene model's sky, plus bright blue-or-white gaps joined
    to the top edge (sky seen through branches, which the model calls tree)."""
    by_colour = sky_by_colour(shoot, key)
    model = scene_area(shoot, key, "sky")
    if not model:
        return by_colour
    p = base(shoot, key) + ".sky-all.png"
    if not os.path.exists(p):
        H, W = load(model).shape
        save(np.maximum(load(model), load(by_colour, (W, H))), p)
    return p


@one_at_a_time
def sky_by_colour(shoot, key):
    """Bright blue-or-white areas joined to the top edge, never on people."""
    p = base(shoot, key) + ".sky.png"
    if os.path.exists(p):
        return p
    rgb = np.asarray(Image.open(shoot.preview(key)).convert("RGB"), np.float32) / 255
    people = load(shoot.mask(key), (rgb.shape[1], rgb.shape[0]))
    r, g, bl = rgb[..., 0], rgb[..., 1], rgb[..., 2]
    luma = 0.299 * r + 0.587 * g + 0.114 * bl
    mx, mn = rgb.max(-1), rgb.min(-1)
    sat = (mx - mn) / np.maximum(mx, 1e-4)
    # How sky-like each pixel is: bright, blue or nearly colourless, and smooth
    # (sky has no texture; hazy bark and leaves do).
    bright = np.clip((luma - 0.55) / 0.2, 0, 1)
    tone = np.clip(np.maximum((bl - r) / 0.08, (0.15 - sat) / 0.08), 0, 1)
    mean = ndimage.gaussian_filter(luma, 3)
    rough = np.sqrt(np.maximum(ndimage.gaussian_filter(luma * luma, 3) - mean * mean, 0))
    smooth_ = np.clip((0.06 - rough) / 0.04, 0, 1)
    like = bright * tone * smooth_ * (1 - people)
    # Joined to the top edge (checked on a smaller copy so gaps between
    # branches still count as one sky).
    small = np.asarray(Image.fromarray((like * 255).astype(np.uint8)).resize(
        (max(1, rgb.shape[1] // 4), max(1, rgb.shape[0] // 4)), Image.BILINEAR), np.float32) / 255
    cand = ndimage.binary_closing(small > 0.35, iterations=2)
    lab, n = ndimage.label(cand)
    top = set(np.unique(lab[: max(1, lab.shape[0] // 40)])) - {0}
    region = np.isin(lab, list(top)).astype(np.float32)
    region = ndimage.binary_dilation(region > 0, iterations=2).astype(np.float32)
    region = np.asarray(Image.fromarray((region * 255).astype(np.uint8)).resize(
        (rgb.shape[1], rgb.shape[0]), Image.BILINEAR), np.float32) / 255
    save(ndimage.gaussian_filter(like * region, 1.0), p)
    return p


# ---------------------------------------------------------------------------
# Portrait parts: face skin, eyes, lips, teeth and brows, drawn from
# bin/landmarks (Vision's face points). Each part exists for everyone in the
# photo ("face-eyes.png") and for each named person ("face-eyes.p3.png").

LANDMARKS = os.path.join(paths.BIN, "landmarks")
FACE_REGIONS = ("skin", "eyes", "lips", "teeth", "brows")
# (No body skin: clothes in skin-like colours, such as mustard or tan, can't be
# told apart from arms and hands by colour alone.)


def landmarks(shoot, key, faces=()):
    """Vision's face points for the photo; faces (people.json boxes) are measured
    too when Vision's own face finder misses them."""
    p = base(shoot, key) + ".landmarks.json"
    if not os.path.exists(p):
        with lock:
            if not os.path.exists(p):
                boxes = json.dumps([box for box, _ in faces])
                res = subprocess.run(["nice", "-n", "10", LANDMARKS, shoot.preview(key), boxes],
                                     capture_output=True, text=True, timeout=120, check=True)
                with open(p + ".part", "w") as fh:
                    fh.write(res.stdout.strip() or "{}")
                os.replace(p + ".part", p)
    with open(p) as fh:
        return json.load(fh)


def draw(size, polys=(), lines=(), width=1):
    """A 0..1 mask of filled polygons and thick lines, at size (W, H)."""
    from PIL import ImageDraw
    im = Image.new("L", size, 0)
    d = ImageDraw.Draw(im)
    for pts in polys:
        if len(pts) > 2:
            d.polygon([tuple(q) for q in pts], fill=255)
    for pts in lines:
        if len(pts) > 1:
            d.line([tuple(q) for q in pts], fill=255, width=max(1, int(round(width))), joint="curve")
            r = width / 2
            for x, y in (pts[0], pts[-1]):
                d.ellipse((x - r, y - r, x + r, y + r), fill=255)
    return np.asarray(im, np.float32) / 255


def hull(points):
    """Convex hull (monotone chain) of [[x, y], ...]."""
    pts = sorted(map(tuple, points))
    if len(pts) < 3:
        return pts
    cross = lambda o, a, b: (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])
    lo, hi = [], []
    for p in pts:
        while len(lo) >= 2 and cross(lo[-2], lo[-1], p) <= 0:
            lo.pop()
        lo.append(p)
    for p in reversed(pts):
        while len(hi) >= 2 and cross(hi[-2], hi[-1], p) <= 0:
            hi.pop()
        hi.append(p)
    return lo[:-1] + hi[:-1]


def skin_tone(rgb):
    """Hue (degrees), colour strength relative to brightness, and brightness."""
    r, g, b = rgb[..., 0], rgb[..., 1], rgb[..., 2]
    L = rgb @ np.array([0.299, 0.587, 0.114], np.float32)
    hue = np.degrees(np.arctan2(0.8660254 * (g - b), r - (g + b) / 2))
    return hue, np.hypot(r - (g + b) / 2, 0.8660254 * (g - b)) / np.maximum(L, 0.02), L


def skin_like(rgb, ref, loose=1.0):
    """How close each pixel is to the skin tone ref = (hue, strength, brightness)."""
    hue, rc, L = skin_tone(rgb)
    dh = np.abs((hue - ref[0] + 180) % 360 - 180)
    col = np.clip(1 - (dh - 8 * loose) / (8 * loose), 0, 1) * np.clip(1 - (np.abs(rc - ref[1]) - 0.05 * loose) / (0.04 * loose), 0, 1)
    ratio = L / max(ref[2], 1e-3)
    lum = np.clip((ratio - 0.35) / 0.2, 0, 1) * np.clip((1.9 - ratio) / 0.3, 0, 1)
    return col * lum


def one_face(f, rgb, people):
    """The parts of one face: {region: 0..1 mask}, or None. people: the
    everyone-outline, which keeps the forehead from spilling into the background."""
    H, W = rgb.shape[:2]
    size = (W, H)
    s = f["box"][3] * H                      # face height in pixels
    blur = lambda m, k: ndimage.gaussian_filter(m, max(0.5, k * s))
    eyes = draw(size, [f["leftEye"], f["rightEye"]], [f["leftEye"] + f["leftEye"][:1], f["rightEye"] + f["rightEye"][:1]], 0.03 * s)
    brows = draw(size, [], [f["leftBrow"], f["rightBrow"]], 0.07 * s)
    outer, inner = draw(size, [f["outerLips"]]), draw(size, [f["innerLips"]])
    lips = np.clip(outer - inner, 0, 1)
    # Teeth: the bright, pale part of the open mouth.
    hue, rc, L = skin_tone(rgb)
    mx, mn = rgb.max(-1), rgb.min(-1)
    sat = (mx - mn) / np.maximum(mx, 1e-4)
    teeth = inner * np.clip((L - 0.25) / 0.15, 0, 1) * np.clip((0.6 - sat) / 0.2, 0, 1)
    # Face skin: jaw outline plus a forehead above the brows, in the face's
    # own "up" direction (so tilted heads work).
    le, re = np.mean(f["leftEye"], 0), np.mean(f["rightEye"], 0)
    ex, ey = re - le
    up = np.array([ey, -ex]) / max(np.hypot(ex, ey), 1e-3)
    mouth = np.mean(f["outerLips"], 0)
    if np.dot((le + re) / 2 - mouth, up) < 0:
        up = -up
    browpts = np.array(f["leftBrow"] + f["rightBrow"])
    chin = max(np.dot(np.array(f["contour"]) - browpts.mean(0), -up)) if f["contour"] else s
    forehead = browpts + up * 0.45 * chin
    area = draw(size, [hull(f["contour"] + browpts.tolist() + forehead.tolist())])
    features = np.clip(ndimage.maximum_filter(np.maximum(np.maximum(eyes, brows), outer), size=max(3, int(0.04 * s))), 0, 1)
    cheeks = (area > 0.5) & (features < 0.1)
    if cheeks.sum() < 20:
        return None
    # Median hue, taken as an angle so reds either side of 0 average properly.
    h = np.radians(hue[cheeks])
    ref = (float(np.degrees(np.arctan2(np.median(np.sin(h)), np.median(np.cos(h))))),
           float(np.median(rc[cheeks])), float(np.median(L[cheeks])))
    # Shine on the forehead and cheeks is too pale to match the tone; it is
    # still skin inside the face outline.
    shine = np.clip((L / max(ref[2], 1e-3) - 1.0) / 0.15, 0, 1)
    skin = blur(area * np.maximum(skin_like(rgb, ref, 3.0), shine) * (1 - features) * people, 0.012)
    return {"skin": skin, "eyes": blur(eyes, 0.008), "lips": blur(lips, 0.006),
            "teeth": blur(teeth, 0.004), "brows": blur(brows, 0.012)}


@one_at_a_time
def face_parts(shoot, key, faces):
    """{"eyes": path, "eyes:p3": path, ...} for this photo (made on first use).
    faces: people.json's [[box, person id or None], ...] for naming them."""
    b = base(shoot, key)
    done = b + ".faces-done"
    if os.path.exists(done):
        with open(done) as fh:
            names = json.load(fh)
        return {k: f"{b}.face-{k.replace(':', '.')}.png" for k in names["parts"]}
    info = landmarks(shoot, key, faces)
    rgb = np.asarray(Image.open(shoot.preview(key)).convert("RGB"), np.float32) / 255
    H, W = rgb.shape[:2]
    people = np.clip((load(shoot.mask(key), (W, H)) - 0.2) / 0.3, 0, 1)
    known = [(box, pid) for box, pid in faces if pid]
    every = {r: np.zeros((H, W), np.float32) for r in FACE_REGIONS}
    per, found = {}, False
    for f in info.get("faces", []):
        if not (f.get("contour") and f.get("leftEye") and f.get("outerLips") and f.get("leftBrow")):
            continue
        parts = one_face(f, rgb, people)
        if not parts:
            continue
        found = True
        for r, m in parts.items():
            every[r] = np.maximum(every[r], m)
        # Whose face: the nearest named face box (same 0..1 coordinates).
        x, y, w, h = f["box"]
        dist = lambda k: np.hypot(k[0][0] + k[0][2] / 2 - x - w / 2, k[0][1] + k[0][3] / 2 - y - h / 2)
        best = min(known, key=dist, default=None)
        if best and dist(best) < max(w, h):
            per[best[1]] = parts
    out = dict(every) if found else {}
    for pid, parts in per.items():
        for r, m in parts.items():
            out[f"{r}:{pid}"] = m
    for k, m in out.items():
        save(m, f"{b}.face-{k.replace(':', '.')}.png")
    with open(done + ".part", "w") as fh:
        json.dump({"parts": sorted(out)}, fh)
    os.replace(done + ".part", done)
    return {k: f"{b}.face-{k.replace(':', '.')}.png" for k in out}


@one_at_a_time
def detail(shoot, key):
    """Skin detail for Smooth skin: the blotchy middle detail of the preview
    (fine texture above, overall shape below, both left out), as an RGB PNG
    with 128 = none and 1/510 per step. Subtracting it evens skin out while
    the export keeps its own full-size pore texture."""
    p = base(shoot, key) + ".detail.png"
    if os.path.exists(p):
        return p
    rgb = np.asarray(Image.open(shoot.preview(key)).convert("RGB"), np.float32) / 255
    band = np.stack([ndimage.gaussian_filter(rgb[..., c], 0.8) - ndimage.gaussian_filter(rgb[..., c], 3.5)
                     for c in range(3)], -1)
    enc = np.clip(128 + band * 510 + 0.5, 0, 255).astype(np.uint8)
    Image.fromarray(enc, "RGB").save(p + ".part.png")
    os.replace(p + ".part.png", p)
    return p


# ---------------------------------------------------------------------------
# Lens blur (the Background "Lens blur" slider). People stay sharp; everything
# else blurs by how far it is from the people's distance, like a real lens.
# Distance comes from Apple's Depth Anything V2 model (bin/depth, models/).
# Without it, it's guessed from the people outline: the background blurs more
# the further it rises above the people's feet, the ground in front a little.
# Made once per photo at preview size:
#   lens-keep.png    who stays sharp: every person any detector finds
#   lens.json        {"cap": n}: the most Lens blur (0..100) that leaves every
#                    person sharp (see blur_cap()); the slider stops there
#   lens-depth.png   how far back each pixel is (0..1)
#   lens-1..4.jpg    the photo blurred by LENS_SIGMAS[1:], people left out so
#                    their colours don't glow into the background. JPEG, as
#                    blurred images lose nothing visible and it's ~5x smaller
#                    than PNG (preview and export read the same file).
# The slider then picks a blur per pixel between these (server.lens_blur()).

LENS_SIGMAS = (0, 1.5, 3, 6, 12)   # preview pixels; 0 is the sharp photo
DEPTH = os.path.join(paths.BIN, "depth")
DEPTH_MODEL = paths.model("DepthAnythingV2SmallF16")   # None if not installed


def closeness(shoot, key):
    """The depth model's map for this photo (0 far .. 1 near), or None without the model."""
    p = base(shoot, key) + ".depth.png"
    if not os.path.exists(p):
        if not (os.path.exists(DEPTH) and DEPTH_MODEL):
            return None
        with lock:
            if not os.path.exists(p):
                try:
                    subprocess.run(["nice", "-n", "10", DEPTH, DEPTH_MODEL, shoot.preview(key), p + ".part.png"],
                                   capture_output=True, timeout=300, check=True)
                except (subprocess.SubprocessError, OSError):
                    return None
                os.replace(p + ".part.png", p)
    return p


def depth_from_model(c, firm, extra=()):
    """How out of focus each pixel is (0..1), focused on the people.
    c: closeness 0..1; firm: people outline; extra: more distances in focus
    (people the outline missed). Blur grows with the difference in closeness
    (which is how a lens works), measured against the nearest of them."""
    cfs = ([float(np.median(c[firm > 0.5]))] if (firm > 0.5).any() else []) + list(extra)
    # The model's people edges are soft, so near people the background would
    # read as half-near and stay sharp in a ring. Fill that ring from the
    # background around it instead.
    ring = ndimage.binary_dilation(firm > 0.5, iterations=max(2, c.shape[1] // 120))
    w = ndimage.gaussian_filter(1 - ring.astype(np.float32), 2)
    s = max(2.0, c.shape[1] / 100)
    filled = ndimage.gaussian_filter(c * w, s) / np.maximum(ndimage.gaussian_filter(w, s), 1e-3)
    c = c * w + filled * (1 - w)
    d = np.min([np.abs(c - cf) / max(cf, 0.2) for cf in cfs], 0)
    t = np.clip((d - 0.04) / 0.96, 0, 1)
    return t * t * (3 - 2 * t)


def lens_blur(f, m, depth, levels, amt):
    """Lens blur: each pixel picks its blur between the sharp photo f and the
    blurred levels, by depth and the slider amt (0..1); m is who stays sharp
    (lens()'s keep outline). web/render.js's lensImage() does the same."""
    s = amt * LENS_SIGMAS[-1] * depth
    col = f
    for k, lv in enumerate(levels):
        lo, hi = LENS_SIGMAS[k], LENS_SIGMAS[k + 1]
        col = col + (lv - col) * np.clip((s - lo) / (hi - lo), 0, 1)[..., None]
    return col + (f - col) * m[..., None]


SHARP_ENOUGH = 0.85   # each person keeps at least this share of their fine detail


def people_cores(shoot, key, rgb):
    """The inside of every person any detector finds (edges left out, as they
    blend with the background anyway), for checking sharpness. Specks are
    skipped: the scene model sometimes calls a small object a person."""
    H, W = rgb.shape[:2]
    firm = lambda m: (lambda t: t * t * (3 - 2 * t))(np.clip((m - 0.3) / 0.4, 0, 1))
    found = firm(load(shoot.mask(key), (W, H))) > 0.5
    try:
        info, b = vision(shoot, key), base(shoot, key)
        if info.get("subject") and os.path.exists(b + ".subject.png"):
            found |= load(b + ".subject.png", (W, H)) > 0.5
        for n in range(1, info.get("persons", 0) + 1):
            found |= load(f"{b}.person{n}.png", (W, H)) > 0.5
    except (subprocess.SubprocessError, OSError, ValueError):
        pass
    lp = scene_labels(shoot, key)
    if lp:
        hit = (np.asarray(Image.open(lp)) == LABELS.index("person")).astype(np.uint8) * 255
        found |= np.asarray(Image.fromarray(hit).resize((W, H), Image.NEAREST)) > 0
    lab, n = ndimage.label(found)
    cores = []
    for i in range(1, n + 1):
        core = ndimage.binary_erosion(lab == i, iterations=max(2, W // 250))
        if core.sum() >= 0.0005 * H * W:
            cores.append(core)
    return cores


def blur_cap(rgb, keep, depth, levels, cores):
    """The automatic check: the most Lens blur (0..100) at which every person
    keeps SHARP_ENOUGH of their fine detail (compared with no blur). 100
    when nobody loses any; lower when some detector found a person the keep
    outline and focus didn't protect."""
    luma = np.array([0.299, 0.587, 0.114], np.float32)
    y0 = np.abs(ndimage.laplace(rgb @ luma))
    base_ = [max(float(y0[c].mean()), 1e-6) for c in cores]

    def ok(amt):
        y = np.abs(ndimage.laplace(lens_blur(rgb, keep, depth, levels, amt) @ luma))
        return all(float(y[c].mean()) / b >= SHARP_ENOUGH for c, b in zip(cores, base_))
    if not cores or ok(1.0):
        return 100
    lo, hi = 0, 100           # ok(lo), not ok(hi)
    while hi - lo > 2:
        mid = (lo + hi) // 2
        lo, hi = (mid, hi) if ok(mid / 100) else (lo, mid)
    return lo


def keep_sharp(shoot, key, rgb, c):
    """Who stays sharp, for Lens blur: (keep outline, extra focus distances).
    The people outline is the most exact, so it's used as is wherever it
    found someone. It misses small or turned-away people (walking shots); for
    those, Vision's own outlines are added where they have the person (their
    edges are tight), and each missed person's distance becomes another
    distance in focus, so they, their hats and the ground at their feet stay
    sharp and the blur grows smoothly behind them. The scene model's blobby
    outlines are never used as edges (they left sharp boxes of background);
    it only helps find who was missed and how far away they are.
    c: closeness from the depth model (0 far .. 1 near), or None."""
    H, W = rgb.shape[:2]
    firm = lambda m: (lambda t: t * t * (3 - 2 * t))(np.clip((m - 0.3) / 0.4, 0, 1))
    keep = firm(load(shoot.mask(key), (W, H)))
    apple = [np.zeros((H, W), np.float32)]
    try:
        info, b = vision(shoot, key), base(shoot, key)
        if info.get("subject") and os.path.exists(b + ".subject.png"):
            apple.append(firm(load(b + ".subject.png", (W, H))))
        for n in range(1, info.get("persons", 0) + 1):
            apple.append(firm(load(f"{b}.person{n}.png", (W, H))))
    except (subprocess.SubprocessError, OSError, ValueError):
        pass
    apple = np.max(apple, 0)
    found = apple > 0.5
    lp = scene_labels(shoot, key)
    if lp:
        hit = (np.asarray(Image.open(lp)) == LABELS.index("person")).astype(np.uint8) * 255
        found |= np.asarray(Image.fromarray(hit).resize((W, H), Image.NEAREST)) > 0
    have = ndimage.binary_dilation(keep > 0.5, iterations=max(2, W // 300))
    lab, n = ndimage.label(found)
    focus = []
    for i in range(1, n + 1):
        blob = lab == i
        if blob.sum() < 0.0005 * H * W or (have & blob).sum() >= 0.7 * blob.sum():
            continue   # a speck, or the people outline already has this person
        mine = apple * (blob & ~have)
        keep = np.maximum(keep, mine)          # Apple's tight edges, where it has them
        if c is not None:
            core = ndimage.binary_erosion(blob, iterations=max(2, W // 250))
            focus.append(float(np.median(c[core if core.any() else blob])))
    return fill_small_holes(keep, c), focus


# ViTMatte small (models/vitmatte-small, downloaded with the user's OK): redraws
# a thin band along each person's edge, so twigs and background right next to a
# head blur instead of staying sharp with it. The rest of the outline is kept as
# is. Runs in tiles to stay light on memory; skipped if the model or the
# transformers library is missing.
MATTE_TILE, MATTE_PAD = 512, 48
_matte = {}
_matte_lock = threading.Lock()


def matte_model():
    """ViTMatte (fine edges), or (None, None, None) when it isn't installed.
    Looked up when first needed; reset_matte() after a download."""
    with _matte_lock:
        if "model" not in _matte:
            try:
                MATTE_DIR = paths.model_dir("vitmatte-small")
                if not MATTE_DIR:
                    raise ImportError("fine edges not downloaded")
                paths.use_packages()
                import torch
                from transformers import VitMatteForImageMatting, VitMatteImageProcessor
                torch.set_num_threads(4)
                _matte["proc"] = VitMatteImageProcessor.from_pretrained(MATTE_DIR)
                _matte["model"] = VitMatteForImageMatting.from_pretrained(MATTE_DIR).eval()
                _matte["torch"] = torch
            except Exception:   # not installed or not downloaded: plain outline
                _matte["model"] = None
        return _matte["model"], _matte.get("proc"), _matte.get("torch")


def reset_matte():
    """Look for the fine-edge model again (after it was downloaded)."""
    with _matte_lock:
        _matte.clear()


MATTE_SCALE = 2   # the edge is worked out at twice the preview's size


def keep_edges_hd(shoot, key, keep, path):
    """Redraw keep's edge with ViTMatte on a 2x-preview copy of the original
    (at preview size, twigs by a head are a pixel wide: too thin to tell
    apart), save that for exports, and return it shrunk back to preview size
    for the preview, so the two still match."""
    H, W = keep.shape
    HW, HH = W * MATTE_SCALE, H * MATTE_SCALE
    im = Image.open(shoot.original(key))
    im.draft("RGB", (HW, HH))
    im = ImageOps.exif_transpose(im).convert("RGB").resize((HW, HH), Image.LANCZOS)
    up = np.asarray(Image.fromarray((np.clip(keep, 0, 1) * 255 + 0.5).astype(np.uint8)).resize((HW, HH), Image.BILINEAR), np.float32) / 255
    hd = matte_edges(np.asarray(im, np.float32) / 255, up)
    del im, up
    save(hd, path)
    return np.asarray(Image.open(path).resize((W, H), Image.BOX), np.float32) / 255


def matte_edges(rgb, keep):
    """keep, with its edge band redrawn by ViTMatte."""
    model, proc, torch = matte_model()
    if model is None:
        return keep
    H, W = keep.shape
    fg = ndimage.binary_erosion(keep > 0.98, iterations=max(3, W // 250))
    bg = ~ndimage.binary_dilation(keep > 0.02, iterations=max(2, W // 500))
    unknown = ~fg & ~bg
    if not unknown.any():
        return keep
    tri = np.where(fg, 255, np.where(bg, 0, 128)).astype(np.uint8)
    img = (np.clip(rgb, 0, 1) * 255 + 0.5).astype(np.uint8)
    alpha = keep.copy()
    step = MATTE_TILE - 2 * MATTE_PAD
    for y in range(0, H, step):
        for x in range(0, W, step):
            # Each tile writes only its middle; the padding gives the model context.
            ys, ye, xs, xe = y, min(H, y + step), x, min(W, x + step)
            if not unknown[ys:ye, xs:xe].any():
                continue
            y0, y1, x0, x1 = max(0, ys - MATTE_PAD), min(H, ye + MATTE_PAD), max(0, xs - MATTE_PAD), min(W, xe + MATTE_PAD)
            with torch.no_grad():
                inp = proc(images=Image.fromarray(img[y0:y1, x0:x1]), trimaps=Image.fromarray(tri[y0:y1, x0:x1]), return_tensors="pt")
                a = model(**inp).alphas[0, 0].numpy()[:y1 - y0, :x1 - x0]
            sl = (slice(ys, ye), slice(xs, xe))
            inner = a[ys - y0:ye - y0, xs - x0:xe - x0]
            alpha[sl] = np.where(unknown[sl], np.clip(inner, 0, 1), alpha[sl])
    return alpha.astype(np.float32)


def fill_small_holes(keep, c=None):
    """Solid inside each person: Apple's outline is weak at dark eyes and on
    some clothing (a strap, a shadowed shirt), and blurred background then
    shows through there (a gray eye). Small enclosed gaps are filled; bigger
    ones only if Apple half-saw them as part of the person and, with the depth
    model (c: closeness), they're about as near as the person around them.
    Background seen between an arm and the body stays blurred."""
    H, W = keep.shape
    solid = keep > 0.9
    holes, n = ndimage.label(ndimage.binary_fill_holes(solid) & ~solid)
    if not n:
        return keep
    idx = np.arange(1, n + 1)
    sizes = ndimage.sum(np.ones_like(keep), holes, index=idx)
    means = ndimage.mean(keep, holes, index=idx)
    fill = [i for i, n, m in zip(idx, sizes, means)
            if n < (W / 40) ** 2 or (n < (W / 15) ** 2 and m > 0.25 and (c is None or near_as_around(holes == i, solid, c)))]
    return np.where(np.isin(holes, fill), 1.0, keep).astype(np.float32)


def near_as_around(hole, solid, c):
    """Is this hole about as near as the person right around it?"""
    ring = ndimage.binary_dilation(hole, iterations=4) & solid
    return ring.any() and np.median(c[hole]) >= np.median(c[ring]) - 0.05


@one_at_a_time
def lens(shoot, key):
    """{"keep": path, "depth": path, "levels": [path, ...]} for this photo (made on first use)."""
    b = base(shoot, key)
    out = {"keep": b + ".lens-keep.png", "keephd": b + ".lens-keep-hd.png", "depth": b + ".lens-depth.png", "info": b + ".lens.json",
           "levels": [f"{b}.lens-{i}.jpg" for i in range(1, len(LENS_SIGMAS))]}
    if all(os.path.exists(p) for p in [out["keep"], out["keephd"], out["depth"], out["info"]] + out["levels"]):
        with open(out["info"]) as fh:
            info = json.load(fh)
        # Made before fine edges were downloaded: made again, with them.
        if info.get("fine", True) or matte_model()[0] is None:
            out["cap"] = info.get("cap", 100)
            return out
    for i in range(1, len(LENS_SIGMAS)):   # older, larger PNG layers
        if os.path.exists(f"{b}.lens-{i}.png"):
            os.remove(f"{b}.lens-{i}.png")
    rgb = np.asarray(Image.open(shoot.preview(key)).convert("RGB"), np.float32) / 255
    H, W = rgb.shape[:2]
    cp = closeness(shoot, key)
    c = load(cp, (W, H)) if cp else None
    firm, focus = keep_sharp(shoot, key, rgb, c)
    firm = keep_edges_hd(shoot, key, firm, out["keephd"])
    save(firm, out["keep"])
    # Depth from the model, or else from where the people stand.
    rows = np.nonzero(firm > 0.5)[0]
    if c is not None and (len(rows) or focus):
        depth = depth_from_model(c, firm, focus)
    elif len(rows):
        top, feet = np.percentile(rows, 1), np.percentile(rows, 99)
        y = np.arange(H, dtype=np.float32) + 0.5
        ramp = lambda t: (lambda c: c * c * (3 - 2 * c))(np.clip(t, 0, 1))
        d = np.where(y < feet, ramp((feet - y) / max(0.35 * (feet - top), 1)),
                     0.5 * ramp((y - feet) / max(H - feet, 0.1 * H)))
        if feet > 0.97 * H:
            # Feet out of frame: the bottom edge may be ground near them or
            # just more background (a waist-up photo), so it stays a bit blurred.
            d = 0.35 + 0.65 * d
        depth = np.broadcast_to(d[:, None], (H, W))
    else:
        depth = np.zeros((H, W), np.float32)     # no people: nothing to focus on
    save(depth, out["depth"])
    # Blurred copies; the background only, so people don't bleed into it.
    w = (1 - firm) ** 2
    for s, path in zip(LENS_SIGMAS[1:], out["levels"]):
        den = ndimage.gaussian_filter(w, s)
        # Deep inside people there's no background to blur; fade to a plain
        # blur there (never seen: people stay sharp) without a hard edge,
        # which JPEG would turn into blocks.
        t = np.clip((den - 0.01) / 0.09, 0, 1)
        lv = np.empty_like(rgb)
        for c in range(3):
            num = ndimage.gaussian_filter(rgb[..., c] * w, s)
            plain = ndimage.gaussian_filter(rgb[..., c], s)
            lv[..., c] = plain + (np.where(den > 1e-4, num / np.maximum(den, 1e-6), plain) - plain) * t
        Image.fromarray(np.clip(lv * 255 + 0.5, 0, 255).astype(np.uint8), "RGB").save(path + ".part.jpg", "JPEG", quality=90)
        os.replace(path + ".part.jpg", path)
    # The automatic check, on exactly the files the preview and export read.
    cap = blur_cap(rgb, load(out["keep"]), load(out["depth"]),
                   [np.asarray(Image.open(q).convert("RGB"), np.float32) / 255 for q in out["levels"]],
                   people_cores(shoot, key, rgb))
    with open(out["info"] + ".part", "w") as fh:
        json.dump({"cap": cap, "fine": matte_model()[0] is not None}, fh)
    os.replace(out["info"] + ".part", out["info"])
    # Every photo's limit, for the photo list and Home (saved with the client).
    shoot.store.update("blurcaps.json", {}, lambda caps: caps.__setitem__(key, cap))
    out["cap"] = cap
    return out


# ---------------------------------------------------------------------------
# Scene areas for the Masks tab (Sky, Trees & grass, Ground, Water), from
# Apple's DETR scene model (bin/scene, models/). It labels a 448 x 448 copy of
# the photo; the labels are stretched back and snapped to the photo's own
# edges with a guided filter, and never cover people.

SCENE = os.path.join(paths.BIN, "scene")
SCENE_MODEL = paths.model("DETRResnet50SemanticSegmentationF16INT8")   # None if not installed
# The model's label names, by number (COCO panoptic; "--" = unused).
LABELS = ["--", "person", "bicycle", "car", "motorcycle", "airplane", "bus", "train", "truck", "boat", "traffic light", "fire hydrant", "--", "stop sign", "parking meter", "bench", "bird", "cat", "dog", "horse", "sheep", "cow", "elephant", "bear", "zebra", "giraffe", "--", "backpack", "umbrella", "--", "--", "handbag", "tie", "suitcase", "frisbee", "skis", "snowboard", "sports ball", "kite", "baseball bat", "baseball glove", "skateboard", "surfboard", "tennis racket", "bottle", "--", "wine glass", "cup", "fork", "knife", "spoon", "bowl", "banana", "apple", "sandwich", "orange", "broccoli", "carrot", "hot dog", "pizza", "donut", "cake", "chair", "couch", "potted plant", "bed", "--", "dining table", "--", "--", "toilet", "--", "tv", "laptop", "mouse", "remote", "keyboard", "cell phone", "microwave", "oven", "toaster", "sink", "refrigerator", "--", "book", "clock", "vase", "scissors", "teddy bear", "hair drier", "toothbrush", "--", "banner", "blanket", "--", "bridge", "--", "--", "--", "--", "cardboard", "--", "--", "--", "--", "--", "--", "counter", "--", "curtain", "--", "--", "door", "--", "--", "--", "--", "--", "floor (wood)", "flower", "--", "--", "fruit", "--", "--", "gravel", "--", "--", "house", "--", "light", "--", "--", "mirror", "--", "--", "--", "--", "net", "--", "--", "pillow", "--", "--", "platform", "playingfield", "--", "railroad", "river", "road", "--", "roof", "--", "--", "sand", "sea", "shelf", "--", "--", "snow", "--", "stairs", "--", "--", "--", "--", "tent", "--", "towel", "--", "--", "wall (brick)", "--", "--", "--", "wall (stone)", "wall (tile)", "wall (wood)", "water (other)", "--", "window (blind)", "window (other)", "--", "--", "tree", "fence", "ceiling", "sky (other)", "cabinet", "table", "floor (other)", "pavement", "mountain", "grass", "dirt", "paper", "food (other)", "building (other)", "rock", "wall (other)", "rug"]
SCENE_AREAS = {
    "sky": ("sky (other)",),
    "greenery": ("tree", "grass", "flower", "potted plant"),
    "ground": ("dirt", "road", "pavement", "gravel", "sand", "snow", "playingfield", "railroad",
               "floor (wood)", "floor (other)", "rug", "platform"),
    "water": ("sea", "river", "water (other)"),
}


def scene_labels(shoot, key):
    """The model's label map for this photo (448 x 448 PNG), or None without the model."""
    p = base(shoot, key) + ".scene.png"
    if not os.path.exists(p):
        if not (os.path.exists(SCENE) and SCENE_MODEL):
            return None
        with lock:
            if not os.path.exists(p):
                try:
                    subprocess.run(["nice", "-n", "10", SCENE, SCENE_MODEL, shoot.preview(key), p + ".part.png"],
                                   capture_output=True, timeout=300, check=True)
                except (subprocess.SubprocessError, OSError):
                    return None
                os.replace(p + ".part.png", p)
    return p


def guided(I, p, r, eps):
    """Guided filter (He et al.): p's edges moved onto the guide image I's edges."""
    f = lambda x: ndimage.uniform_filter(x, 2 * r + 1)
    mI, mp = f(I), f(p)
    a = (f(I * p) - mI * mp) / (f(I * I) - mI * mI + eps)
    b = mp - a * mI
    return f(a) * I + f(b)


EMPTY_PEOPLE = 0.01   # an everyone-outline under this share of the photo is checked again


def fill_missing_people(shoot, key, path):
    """Vision's person outline is made for people who fill the frame; small,
    faraway or half-hidden people (a family walking away down a path, a child
    peeking round a tree) can come back as nothing. When the outline is nearly
    empty and the scene model sees people, use its people instead, snapped to
    the photo's edges. Returns True if the outline was replaced."""
    m = load(path)
    if (m > 0.5).mean() >= EMPTY_PEOPLE:
        return False
    lp = scene_labels(shoot, key)
    if not lp:
        return False
    hit = np.asarray(Image.open(lp)) == LABELS.index("person")
    if hit.mean() < 0.002:
        return False
    rgb = np.asarray(Image.open(shoot.preview(key)).convert("RGB"), np.float32) / 255
    H, W = rgb.shape[:2]
    p = np.asarray(Image.fromarray((hit * 255).astype(np.uint8)).resize((W, H), Image.BILINEAR), np.float32) / 255
    luma = rgb @ np.array([0.299, 0.587, 0.114], np.float32)
    p = np.clip(guided(luma, p, max(3, W // 300), 2e-3), 0, 1)
    save(np.maximum(m, p), path)
    return True


@one_at_a_time
def scene_area(shoot, key, name):
    """Outline PNG (preview size) of one SCENE_AREAS area, or None if the
    photo has none of it (or there's no model)."""
    p = base(shoot, key) + f".scene-{name}.png"
    if os.path.exists(p):
        return p
    lp = scene_labels(shoot, key)
    if not lp:
        return None
    lab = np.asarray(Image.open(lp))
    # The model's people are blobby; give their pixels the nearest other
    # label (so ground between legs counts) and cut people out exactly below.
    who = lab == LABELS.index("person")
    if who.any() and not who.all():
        _, (iy, ix) = ndimage.distance_transform_edt(who, return_indices=True)
        lab = lab[iy, ix]
    ids = [LABELS.index(n) for n in SCENE_AREAS[name]]
    hit = np.isin(lab, ids)
    if hit.mean() < 0.002:
        return None
    rgb = np.asarray(Image.open(shoot.preview(key)).convert("RGB"), np.float32) / 255
    H, W = rgb.shape[:2]
    m = np.asarray(Image.fromarray((hit * 255).astype(np.uint8)).resize((W, H), Image.BILINEAR), np.float32) / 255
    luma = rgb @ np.array([0.299, 0.587, 0.114], np.float32)
    m = np.clip(guided(luma, m, max(4, W // 200), 2e-3), 0, 1)
    people = np.clip((load(shoot.mask(key), (W, H)) - 0.3) / 0.4, 0, 1)
    people = people * people * (3 - 2 * people)   # same as server.refine_mask()
    save(m * (1 - people), p)
    return p
