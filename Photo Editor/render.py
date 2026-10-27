"""Image rendering math: tone, colour, masks, portrait retouch, look pass, and geometry.

web/render.js has the same math in JavaScript for the live preview;
checks/parity.py verifies that both produce identical pixels (within 1/255).
"""
import numpy as np
from PIL import Image

import segments

LUMA = np.array([0.299, 0.587, 0.114], dtype=np.float32)

# Look settings, on top of the per-photo sliders. Hues are degrees (0-360),
# the rest -100..100 like the sliders; "look" is just which look was applied.
LOOK_KEYS = ("l_bright", "l_contrast", "l_fade", "l_sat", "g_hue", "g_sat", "g_lum",
             "sh_hue", "sh_amt", "hi_hue", "hi_amt", "vignette", "grain")
GREEN_HUE, GREEN_WIDTH = 95.0, 55.0   # foliage: yellow-green to green
SQ3 = 1 / np.sqrt(3)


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
# eyes, lips, teeth, brows) come from segments.face_parts().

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
    other SCENE_PARTS), 'person:p3', 'face:eyes', 'face:eyes:p3', and 'detail'."""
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
