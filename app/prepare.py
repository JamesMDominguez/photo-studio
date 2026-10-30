"""Prepare: scenes, starting edits, auto-crop, and Best Of picks for a shoot."""
import json
import os
import subprocess
import time

import numpy as np
from PIL import Image

import paths
import people
import segments
import taste
from render import LUMA, refine_mask, render, settings_to_params

EYES = os.path.join(paths.BIN, "eyes")
AESTHETICS = os.path.join(paths.BIN, "aesthetics")
HORIZON = os.path.join(paths.BIN, "horizon")
TILT_MIN, TILT_MAX = 0.5, 6.0   # straighten tilts in this range (degrees); smaller is fine, bigger is on purpose
TILT_AGREE = 1.5                # Vision's horizon and the water line must agree this closely
BURST_GAP = 6    # seconds between frames that still count as one burst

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

# Starting points per lighting type:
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


def prepared_photos(st):
    """Photos the last Prepare covered (older shoots: the ones it analysed).
    st: the client's store."""
    prep = st.get("prepared.json", {})
    if "photos" in prep:
        return set(prep["photos"])
    return set(st.get("analysis.json", {}))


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


def horizon_tilts(shoot, keys):
    """Vision's horizon tilt per photo (degrees, right side up = +), or none."""
    out = {}
    if not os.path.exists(HORIZON):
        return out
    for i in range(0, len(keys), 40):
        by_path = {shoot.preview(k): k for k in keys[i:i + 40]}
        try:
            res = subprocess.run(["nice", "-n", "10", HORIZON] + list(by_path), capture_output=True, text=True, timeout=600)
        except (subprocess.SubprocessError, OSError):
            return out
        for line in res.stdout.splitlines():
            try:
                r = json.loads(line)
            except ValueError:
                continue
            if r.get("file") in by_path and r.get("angle") is not None:
                out[by_path[r["file"]]] = -r["angle"]   # Vision's angle is the other way round
    return out


def water_tilt(shoot, key):
    """Tilt of the top edge of the water (degrees, right side up = +) from the
    scene model, or None when there's no long, straight water line."""
    lp = segments.scene_labels(shoot, key)
    if not lp:
        return None
    lab = np.asarray(Image.open(lp))
    hit = np.isin(lab, [segments.LABELS.index(n) for n in segments.SCENE_AREAS["water"]])
    n = lab.shape[1]
    cols = np.where(hit.any(0))[0]
    if len(cols) < 0.6 * n:
        return None
    ys = np.array([np.where(hit[:, c])[0].min() for c in cols], float)
    A = np.stack([cols, np.ones_like(cols)], 1).astype(float)
    for _ in range(2):   # drop columns far off the line (a head, a branch) and refit
        k, b = np.linalg.lstsq(A, ys, rcond=None)[0]
        res = ys - A @ [k, b]
        keep = np.abs(res) < max(3, 2.5 * res.std())
        A, ys = A[keep], ys[keep]
    if len(ys) < 0.5 * n or res[keep].std() > 0.025 * n:
        return None
    W, H = Image.open(shoot.preview(key)).size
    return float(-np.degrees(np.arctan(k * H / W)))   # the map squeezes the photo to a square


def straighten(shoot, keys, tick=lambda: None):
    """Straighten settings ({photo: angle in tenths of a degree}) for tilted
    horizons over water. Vision alone is fooled by sloping hills and tree lines,
    so the water's own edge has to agree; forests and fields are left alone."""
    out = {}
    tilts = horizon_tilts(shoot, keys)
    for k in keys:
        a = tilts.get(k)
        if a is not None and TILT_MIN <= abs(a) <= TILT_MAX:
            w = water_tilt(shoot, k)
            if w is not None and abs(w - a) <= TILT_AGREE:
                out[k] = int(round(a * 10))
        tick()
    return out


def run(shoot, redo_picks=False, on_phase=None, on_tick=None, get_shoot=None):
    phase = on_phase or (lambda name, total: None)
    tick = on_tick or (lambda: None)

    shoot.refresh()
    if get_shoot:
        try:   # what you've taught it so far, across clients
            taste.learn(get_shoot)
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
    phase("Straightening horizons", len(todo))
    tilted = straighten(shoot, todo, tick)
    phase("Applying starting edits", len(todo))
    new = {}
    started = {}   # what each photo started with, to learn from your changes
    kinds = {}
    for sid, rows in scenes.items():
        kind = lighting(rows)
        kinds[sid] = kind
        base = taste.starting_edits(kind, RECIPES[kind])   # plus your habits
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
            if r["n"] in tilted:
                s["angle"] = tilted[r["n"]]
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
    #    or a clearly better-looking frame of the same moment.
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
        target = max(len(bursts), int(round(taste.keep_share(PICK_SHARE) * len(keys))))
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
            close = [n for n in ranked[:3] if quality(n) >= 0.85 * quality(ranked[0])]
            wider = [n for n in ranked if quality(n) >= 0.80 * quality(ranked[0])]
            scores = eye_score(shoot, wider)
            pick = max(close, key=lambda n: (scores.get(n) if scores.get(n) is not None else 0.3, quality(n)))
            better = [n for n in wider if n in looks and pick in looks and looks[n] >= looks[pick] + LOOKS_BETTER
                      and (scores.get(n) is None or scores[n] >= EYES_OK)]
            if better:
                pick = max(better, key=looks.get)
            mine = taste.pick_scores(stats, scores, looks, wider)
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
