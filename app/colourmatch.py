"""Colour match: make the untouched photos of a scene look like one you edited.

"Apply to whole scene" copies the same numbers to every photo, but if the light
changed between frames (a cloud, a step out of the shade) the same numbers give
a different look. This copies the reference's look (every setting except
exposure, warmth, tint, the crop and masks), then sets each photo's own
exposure, warmth and tint, starting from the reference's, so it comes out like
the reference in its own light. Its crop, straighten and masks stay.

  Brightness: the skin of the people who are in both photos (the middle of
  each face), so a different outfit or grouping doesn't pull it.
  Warmth and tint: the background's overall colour. Sun or shade on a face is
  light on that face, not the colour of the scene, and skin alone made sunny
  frames cooler than the reference.

Photos you edited by hand (changed.json) and photos with nobody in common
with the reference are left alone. Works on small renders of the preview, so a scene takes a few
seconds.
"""
import numpy as np
from PIL import Image

from render import GEO_KEYS, LUMA, look_center, look_pos, refine_mask, render, settings_to_params

SIZE = 360            # long side of the small renders used to measure
KEYS = ("exposure", "warmth", "tint")
STEP = 10             # slider step used to see how each slider moves the measure
MAX_MOVE = {"exposure": 30, "warmth": 20, "tint": 20}   # never move further than this from the reference
DEADBAND = 3          # smaller changes than this aren't worth making
MIN_SKIN = 60         # skin pixels (in the small render) needed to compare


def _small(shoot, key):
    """(rgb 0..1, refined people mask) at SIZE, cached per call site."""
    im = Image.open(shoot.preview(key)).convert("RGB")
    im.thumbnail((SIZE, SIZE))
    m = Image.open(shoot.mask(key)).convert("L").resize(im.size, Image.BILINEAR)
    return np.asarray(im, np.float32) / 255, refine_mask(np.asarray(m, np.float32) / 255)


def _skin(shape, faces, who):
    """Mask of the middle of each face (cheeks and nose) of the people in who."""
    H, W = shape
    sel = np.zeros(shape, bool)
    for (x, y, w, h), pid in faces:
        if pid in who:
            sel[int((y + 0.40 * h) * H):int((y + 0.80 * h) * H) + 1, int((x + 0.25 * w) * W):int((x + 0.75 * w) * W) + 1] = True
    return sel


def _measure(rgb, m, settings, sel):
    """Brightness of the skin in sel; warmth (red - blue) and tint (green -
    magenta) of the background, as shares of its brightness."""
    s = {k: v for k, v in settings.items() if k != "masks"}   # local masks need outlines we don't load here
    p = settings_to_params(s)
    H, W = m.shape
    pos = look_pos(s, W, H, np.arange(H), 1.0, look_center(m)) if p["look"] else None
    out = render(rgb, m, p, pos, {"people": m})
    bg = out[m < 0.2]
    if len(bg) < 200:
        bg = out.reshape(-1, 3)
    tot = bg.sum(1) + 1e-6
    return np.array([float((out[sel] @ LUMA).mean()), float(((bg[:, 0] - bg[:, 2]) / tot).mean()),
                     float(((bg[:, 1] - (bg[:, 0] + bg[:, 2]) / 2) / tot).mean())])


def match(shoot, ref, keys):
    """New settings for each of keys so its people look like ref's. Returns
    {photo: settings}; photos it can't or shouldn't change are left out."""
    edits = shoot.edits()
    hand = shoot.store.get("changed.json", {})
    faces = shoot.store.get("people.json", {}).get("faces", {})
    ref_rgb, ref_m = _small(shoot, ref)
    ref_faces = faces.get(ref, [])
    out = {}
    for k in keys:
        if k == ref or k in hand or k not in shoot.by_key:
            continue
        who = {pid for _, pid in ref_faces if pid} & {pid for _, pid in faces.get(k, []) if pid}
        rsel = _skin(ref_m.shape, ref_faces, who)
        rgb, m = _small(shoot, k)
        sel = _skin(m.shape, faces.get(k, []), who)
        if not who or rsel.sum() < MIN_SKIN or sel.sum() < MIN_SKIN:
            continue
        refs = edits.get(ref, {})
        target = _measure(ref_rgb, ref_m, refs, rsel)
        own = edits.get(k, {})
        # The reference's look, with this photo's own crop, straighten and masks.
        start = {kk: v for kk, v in refs.items() if kk not in GEO_KEYS and kk != "masks"}
        start.update({kk: own[kk] for kk in (*GEO_KEYS, "masks") if kk in own})
        s = dict(start)
        meas = lambda st: _measure(rgb, m, st, sel)
        for _ in range(2):   # two Newton steps get within a slider notch
            now = meas(s)
            J = np.stack([meas({**s, key: s.get(key, 0) + STEP}) - now for key in KEYS], 1) / STEP
            try:
                d = np.linalg.solve(J, target - now)
            except np.linalg.LinAlgError:
                break
            for key, dv in zip(KEYS, d):
                lo, hi = start.get(key, 0) - MAX_MOVE[key], start.get(key, 0) + MAX_MOVE[key]
                s[key] = int(round(np.clip(s.get(key, 0) + dv, max(lo, -100), min(hi, 100))))
        for key in KEYS:   # leave tiny differences alone
            if abs(s.get(key, 0) - start.get(key, 0)) < DEADBAND:
                s[key] = start.get(key, 0)
        # The fine-tuning must get closer than the plain copy did.
        if np.abs(meas(s) - target).sum() > np.abs(meas(start) - target).sum():
            s = start
        if s != own:
            out[k] = {kk: v for kk, v in s.items() if v}
    return out


def apply(shoot, ref, keys):
    """Match and save. Not marked as hand edits (they're automatic, like
    Prepare's starting edits). Returns {"matched": [...], "before": {...}} so
    the editor can undo."""
    new = match(shoot, ref, keys)
    hand = shoot.store.get("changed.json", {})
    with shoot.lock:
        edits = shoot.edits()
        before = {k: edits.get(k) for k in new}
        for k, s in new.items():
            edits[k] = s
        shoot.save_edits(edits)
    others = [k for k in keys if k != ref]
    return {"matched": sorted(new), "before": before, "scene": len(others),
            "hand": sum(1 for k in others if k in hand)}


def undo(shoot, before):
    """Put back the settings apply() replaced (also not marked as hand edits)."""
    with shoot.lock:
        edits = shoot.edits()
        for k, s in (before or {}).items():
            if k not in shoot.by_key:
                continue
            if s:
                edits[k] = s
            else:
                edits.pop(k, None)
        shoot.save_edits(edits)
    return {"ok": True}
