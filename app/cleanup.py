"""Cleanup: suggests photos to set aside, with a reason, for a quick review.

Each photo is compared with the frame Photo Studio would keep from the same
moment: the most similar Best Of pick in its burst, or else the burst's best
frame. Reasons:
  duplicate  almost the same picture as the kept frame, and no better
  blurry     much softer than the kept frame (or than the scene in general)
  eyes       someone's eyes closed, where the kept frame has them open
  exposure   far too dark or too bright to save
  nopeople   nobody in it, in a shoot that's nearly all people
Never suggested: Best Of picks, photos you edited by hand,
photos already set aside, and photos you chose to keep in an earlier review.

Saved with the client (store.py documents, in .studio/studio.db):
  eyes.json     eye openness per photo (about a minute per 450 photos to measure)
  cleanup.json  {"when", "photos": {photo: {"reasons", "keeper"}}, "kept": [...]}
  aside.json    {photo: {"when", "reasons"}}: set aside (hidden, never deleted)
"""
import time

import numpy as np
from PIL import Image

from prepare import BURST_GAP, EYES_OK, analyse, eye_score

REASONS = {"duplicate": "Near-duplicate", "eyes": "Eyes closed", "blurry": "Blurry",
           "exposure": "Too dark or too bright", "nopeople": "No people"}
DUP_DIFF = 0.06      # average difference of tiny gray copies: under this, the same picture
BLUR_VS_KEEPER = 0.6  # sharpness under this share of the kept frame's: blurry
BLUR_VS_SCENE = 0.5   # ...or under this share of the scene's typical sharpness
DARK, BRIGHT = 0.12, 0.88
PEOPLE_MIN = 0.003    # share of the photo covered by people, below which: nobody
PEOPLE_SHOOT = 0.8    # "nopeople" only in shoots where this share has people


def scan(shoot, tick=None):
    """Work out suggestions for the whole shoot; writes cleanup.json.
    tick(done, total, what) reports progress."""
    tick = tick or (lambda *a: None)
    shoot.refresh()
    photos = list(shoot.photos)
    keys = [p["n"] for p in photos]
    stats = shoot.store.get("analysis.json", {})
    missing = [k for k in keys if k not in stats]
    for i, k in enumerate(missing):
        tick(i, len(missing), "Measuring photos")
        stats[k] = analyse(shoot, k)
    if missing:
        shoot.store.put("analysis.json", stats)

    # Eyes, for every photo (cached).
    eyes = shoot.store.get("eyes.json", {})
    todo = [k for k in keys if k not in eyes]
    for i in range(0, len(todo), 20):
        tick(i, len(todo), "Checking eyes")
        got = eye_score(shoot, todo[i:i + 20])
        eyes.update({k: got.get(k) for k in todo[i:i + 20]})
        shoot.store.put("eyes.json", eyes)

    best = set(shoot.store.get("best.json", []))
    hand = set(shoot.store.get("changed.json", {}))
    aside = set(shoot.store.get("aside.json", {}))
    old = shoot.store.get("cleanup.json", {})
    kept = set(old.get("kept", []))
    skip = best | hand | aside | kept

    tiny = {}
    people = {}

    def small(k):
        if k not in tiny:
            tiny[k] = np.asarray(Image.open(shoot.thumb(k)).convert("L").resize((32, 21), Image.BOX), np.float32) / 255
        return tiny[k]

    def has_people(k):
        if k not in people:
            try:
                people[k] = float((np.asarray(Image.open(shoot.mask(k)).convert("L"), np.float32) > 128).mean()) >= PEOPLE_MIN
            except Exception:
                people[k] = True   # can't tell: don't suggest it for this
        return people[k]

    bursts = moments(photos)
    scene = {p["n"]: p["scene"] for p in photos}
    sharp_by_scene = {}
    for p in photos:
        sharp_by_scene.setdefault(p["scene"], []).append(stats[p["n"]]["sharp"])
    scene_sharp = {k: float(np.median(v)) for k, v in sharp_by_scene.items()}
    quality = lambda n: stats[n]["sharp"] - 40 * abs(stats[n]["mean"] - 0.5)
    candidates = [n for n in keys if n not in skip]
    shoot_has_people = np.mean([has_people(k) for k in keys[::max(1, len(keys) // 60)]]) >= PEOPLE_SHOOT if keys else False

    out, done = {}, 0
    for b in bursts:
        picks = [n for n in b if n in best]
        for n in b:
            if n in skip:
                continue
            done += 1
            tick(done, len(candidates), "Comparing frames")
            keeper = (min(picks, key=lambda k: np.abs(small(n) - small(k)).mean()) if picks
                      else max(b, key=quality))
            r = []
            st = stats[n]
            if keeper != n:
                if (np.abs(small(n) - small(keeper)).mean() < DUP_DIFF and quality(n) <= quality(keeper)):
                    r.append("duplicate")
                e, ek = eyes.get(n), eyes.get(keeper)
                if e is not None and e < EYES_OK and (ek is None or ek >= EYES_OK):
                    r.append("eyes")
                if st["sharp"] < BLUR_VS_KEEPER * stats[keeper]["sharp"]:
                    r.append("blurry")
            if "blurry" not in r and st["sharp"] < BLUR_VS_SCENE * scene_sharp[scene[n]]:
                r.append("blurry")
            if st["mean"] < DARK or st["mean"] > BRIGHT:
                r.append("exposure")
            if shoot_has_people and not has_people(n):
                r.append("nopeople")
            if r:
                out[n] = {"reasons": r, "keeper": keeper if keeper != n else None}
    result = {"when": time.strftime("%Y-%m-%d %H:%M"), "photos": out, "kept": sorted(kept)}
    shoot.store.put("cleanup.json", result)
    return result


def moments(photos):
    """Photos grouped into moments (bursts: frames a few seconds apart, same scene)."""
    ordered = sorted(photos, key=lambda p: (p["t"], p["n"]))
    out, cur, prev = [], [], None
    for p in ordered:
        if prev is not None and (p["t"] - prev["t"] > BURST_GAP or p["scene"] != prev["scene"]):
            out.append(cur)
            cur = []
        cur.append(p["n"])
        prev = p
    if cur:
        out.append(cur)
    return out


def moments_summary(shoot):
    """The Moments page: one entry per moment, in shooting order. Its cover is
    a Best Of pick, else the sharpest frame still in the shoot."""
    photos, by_key = shoot.photos, shoot.by_key
    stats = shoot.store.get("analysis.json", {})
    out = []
    for m in moments(photos):
        ps = [by_key[n] for n in m]
        best = [p["n"] for p in ps if p.get("best")]
        live = [p["n"] for p in ps if not p.get("aside")]
        cover = best[0] if best else max(live or m, key=lambda n: stats.get(n, {}).get("sharp", 0))
        groups = [p["group"] for p in ps if p.get("group")]
        out.append({"cover": cover, "frames": len(m), "keys": m, "best": len(best), "aside": len(m) - len(live),
                    "scene": ps[0]["scene"],
                    "group": max(set(groups), key=groups.count) if groups else ""})
    return {"ready": bool(photos), "moments": out}


def photo_info(shoot, key):
    """What the Review tab shows for one photo: eyes, sharpness within its
    moment, Apple's photo score, any Clean up suggestion, and the moment's
    other frames."""
    stats = shoot.store.get("analysis.json", {})
    if key not in stats:
        stats[key] = analyse(shoot, key)
    eyes = shoot.store.get("eyes.json", {})
    if key not in eyes:   # one photo takes a fraction of a second
        eyes[key] = eye_score(shoot, [key]).get(key)
        with shoot.lock:
            saved = shoot.store.get("eyes.json", {})
            saved[key] = eyes[key]
            shoot.store.put("eyes.json", saved)
    moment = next((m for m in moments(shoot.photos) if key in m), [key])
    sharp = sorted(moment, key=lambda n: -stats.get(n, {}).get("sharp", 0))
    cl = shoot.store.get("cleanup.json", {})
    sug = cl.get("photos", {}).get(key)
    p = shoot.by_key[key]
    return {
        "eyes": eyes.get(key), "eyes_ok": EYES_OK,
        "sharp_rank": sharp.index(key) + 1 if key in sharp else None,
        "sharp_vs_best": (stats[key]["sharp"] / max(stats.get(sharp[0], {}).get("sharp", 1), 1e-6)) if sharp else None,
        "brightness": stats[key]["mean"],
        "score": shoot.store.get("aesthetics.json", {}).get(key),
        "suggestion": {"reasons": [REASONS[r] for r in sug["reasons"]], "keeper": sug.get("keeper")} if sug else None,
        "kept": key in set(cl.get("kept", [])),
        "aside": bool(p.get("aside")), "best": bool(p.get("best")),
        "moment": [{"n": n, "best": bool(shoot.by_key[n].get("best")), "aside": bool(shoot.by_key[n].get("aside"))}
                   for n in moment if n in shoot.by_key],
    }


def set_aside(shoot, keys, on, reasons=None):
    """Set photos aside (hidden everywhere but the Set aside tab) or bring them
    back. Setting a Best Of pick aside takes it out of Best Of. Nothing on disk
    is moved or deleted."""
    with shoot.lock:
        aside = shoot.store.get("aside.json", {})
        best = shoot.store.get("best.json", [])
        keys = [k for k in keys if k in shoot.by_key]
        for k in keys:
            if on:
                aside[k] = {"when": time.strftime("%Y-%m-%d %H:%M"), "reasons": list(reasons or [])}
            else:
                aside.pop(k, None)
        shoot.store.put("aside.json", aside)
        out_of_best = [k for k in keys if on and k in best]
        if out_of_best:
            shoot.store.put("best.json", sorted(set(best) - set(out_of_best)))
        # Reviewed photos leave the suggestions either way.
        cl = shoot.store.get("cleanup.json", {})
        if cl.get("photos"):
            for k in keys:
                cl["photos"].pop(k, None)
            shoot.store.put("cleanup.json", cl)
    shoot.refresh()
    return {"aside": len(aside), "removed_from_best": len(out_of_best)}


def keep(shoot, keys):
    """You looked at these and want them: never suggest them again."""
    with shoot.lock:
        cl = shoot.store.get("cleanup.json", {})
        cl["kept"] = sorted(set(cl.get("kept", [])) | set(keys))
        for k in keys:
            cl.get("photos", {}).pop(k, None)
        shoot.store.put("cleanup.json", cl)
    return {"kept": len(cl["kept"])}


def suggestions(shoot):
    """Suggestions still to review, in shoot order, with labels."""
    cl = shoot.store.get("cleanup.json", {})
    aside = shoot.store.get("aside.json", {})
    t = {p["n"]: (p["t"], p["n"]) for p in shoot.photos}
    items = [{"n": k, "reasons": v["reasons"], "keeper": v.get("keeper"),
              "labels": [REASONS[r] for r in v["reasons"]]}
             for k, v in cl.get("photos", {}).items() if k in t and k not in aside]
    items.sort(key=lambda it: t[it["n"]])
    return {"when": cl.get("when"), "photos": items, "reasons": REASONS}
