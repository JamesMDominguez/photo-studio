"""Your taste: what Photo Studio learns from your own choices, across clients.

Three things, each used only once there's enough to go on:
  keep share   how much of a shoot you keep in Best Of (Prepare suggests that many)
  edit habits  how you change Prepare's starting edits, per kind of light
               ("in shade you add +6 warmth"), added to future starting edits
  picks        which frame of a moment you keep: a small model on sharpness,
               eyes, Apple's photo score and brightness. It's retested on
               moments it hasn't seen and used only if it beats the built-in
               picker clearly.

What it learns from (per client, in .studio/studio.db; see store.py):
  decisions         your Best Of adds/removes, Set aside and Keep, as you make them
  suggested.json    the Best Of Prepare suggested
  starting.json     the starting edits Prepare gave each photo, and its light
  best.json, edits.json, changed.json (which photos you edited by hand)
The result is taste.json in the data folder (paths.TASTE: what's learned, and the on/off switch).
Nothing leaves this Mac.
"""
import json
import os
import time

import numpy as np

import paths

EYES_OK = 0.17         # eye openness below this looks closed or squinting
EDIT_KEYS = ("exposure", "contrast", "highlights", "shadows", "blacks", "warmth", "tint",
             "vibrance", "saturation", "p_exposure", "p_warmth", "b_exposure", "b_warmth", "b_saturation")
MIN_SHOOT = 100        # photos, for a shoot's keep share to count
MIN_EDITS = 8          # hand-edited photos of one kind of light, before learning a habit
MIN_OFFSET = 3         # smaller habits are noise
MIN_PAIRS = 300        # kept-vs-passed-over pairs, before testing a pick model
PICK_MARGIN = 0.05     # how much better than the built-in picker it must be
LIGHT_NAMES = {"shade": "shade", "backlit": "backlit (sun behind people)", "sun": "full sun"}
SLIDER_NAMES = {"exposure": "exposure", "contrast": "contrast", "highlights": "highlights", "shadows": "shadows",
                "blacks": "blacks", "warmth": "warmth", "tint": "tint", "vibrance": "vibrance",
                "saturation": "saturation", "p_exposure": "people brightness", "p_warmth": "people warmth",
                "b_exposure": "background brightness", "b_warmth": "background warmth",
                "b_saturation": "background saturation"}
FEATURES = ("sharpness", "eyes open", "eyes closed", "photo score", "exposure off")


def _read_json(path, default):
    try:
        with open(path) as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return default


def _write_json(path, data):
    tmp = path + ".tmp"
    with open(tmp, "w") as fh:
        json.dump(data, fh, indent=1, sort_keys=True)
    os.replace(tmp, path)


def load():
    t = _read_json(paths.TASTE, {})
    t.setdefault("on", True)
    return t


def set_on(on):
    t = load()
    t["on"] = bool(on)
    _write_json(paths.TASTE, t)
    return t


def forget():
    """Start over: drop what's learned (your decisions stay in each client)."""
    _write_json(paths.TASTE, {"on": load()["on"], "forgot": time.strftime("%Y-%m-%d %H:%M")})
    return load()


def log(shoot, kind, photo, **extra):
    """Record one of your decisions as you make it (saved with the client)."""
    shoot.store.log(kind, photo, **extra)


def decisions(shoot):
    """[{t, kind, photo, ...}], oldest first."""
    return shoot.store.decisions()


# ---------------------------------------------------------------------------
# Frame features, shared by learning and by Prepare

def frame_features(stats, eyes, looks, frames):
    """One row per frame, relative to the other frames of its moment."""
    sh = np.array([stats[n]["sharp"] for n in frames], np.float64)
    e = np.array([eyes.get(n) if eyes.get(n) is not None else np.nan for n in frames], np.float64)
    e = np.where(np.isnan(e), np.nanmedian(e) if np.isfinite(e).any() else 0.25, e)
    lk = np.array([looks.get(n, 0.0) or 0.0 for n in frames], np.float64)
    br = np.array([abs(stats[n]["mean"] - 0.5) for n in frames], np.float64)
    return np.stack([sh / max(sh.max(), 1e-6), (e - e.mean()) / 0.05, (e < EYES_OK).astype(float),
                     lk - lk.mean(), br - br.mean()], 1)


def rule_score(stats, eyes, frames):
    """Roughly how the built-in picker ranks frames (sharp, well exposed, eyes open)."""
    q = np.array([stats[n]["sharp"] - 40 * abs(stats[n]["mean"] - 0.5) for n in frames], np.float64)
    e = np.array([1.0 if eyes.get(n) is None or eyes[n] >= EYES_OK else 0.0 for n in frames])
    return q / max(q.max(), 1e-6) + e


def _fit(X, y, l2=1.0, it=3000, lr=0.1):
    mu, sd = X.mean(0), X.std(0) + 1e-6
    Z = (X - mu) / sd
    w, b = np.zeros(Z.shape[1]), 0.0
    for _ in range(it):
        p = 1 / (1 + np.exp(-(Z @ w + b)))
        w -= lr * (Z.T @ (p - y) / len(y) + l2 * w / len(y))
        b -= lr * (p - y).mean()
    return w, mu, sd


def _pair_acc(score, moments):
    """How often a kept frame scores above a passed-over one, within moments."""
    ok = tot = 0.0
    for m in moments:
        X, y = m[0], m[1]
        sc = score(m)
        for i in np.where(y == 1)[0]:
            for j in np.where(y == 0)[0]:
                tot += 1
                ok += (sc[i] > sc[j]) + 0.5 * (sc[i] == sc[j])
    return ok / tot if tot else None


# ---------------------------------------------------------------------------
# Learning

def learn(get_shoot):
    """Look at every client and update taste.json."""
    import cleanup
    t = load()
    shares, edit_deltas, moments_data, n_decisions = [], {}, [], 0
    for name in sorted(os.listdir(paths.CLIENTS)) if os.path.isdir(paths.CLIENTS) else []:
        root = os.path.join(paths.CLIENTS, name)
        if name.startswith(".") or not os.path.isdir(os.path.join(root, ".studio")):
            continue
        shoot = get_shoot(name)
        if not shoot or not shoot.store.get("prepared.json", {}).get("done"):
            continue
        dec = decisions(shoot)
        n_decisions += len(dec)
        best = set(shoot.store.get("best.json", []))
        aside = set(shoot.store.get("aside.json", {}))
        photos = [p for p in shoot.photos if p["n"] not in aside]
        reviewed = any(d["kind"].startswith("best") for d in dec) or not shoot.store.has("suggested.json")
        # 1. Keep share, from shoots you've gone through.
        if len(photos) >= MIN_SHOOT and best and reviewed:
            shares.append(len(best & {p["n"] for p in photos}) / len(photos))
        # 2. Edit habits: your changes to Prepare's starting edits.
        starting = shoot.store.get("starting.json", {})
        edits = shoot.store.get("edits.json", {})
        for k in shoot.store.get("changed.json", {}):
            st = starting.get(k)
            if not st or k not in edits:
                continue
            d = edit_deltas.setdefault(st["kind"], {})
            for key in EDIT_KEYS:
                d.setdefault(key, []).append(edits[k].get(key, 0) - st["s"].get(key, 0))
        # 3. Picks: in each moment, the frames you kept against the ones you didn't.
        stats = shoot.store.get("analysis.json", {})
        eyes = shoot.store.get("eyes.json", {})
        looks = shoot.store.get("aesthetics.json", {})
        if not reviewed:
            continue
        for m in cleanup.moments(shoot.photos):
            m = [n for n in m if n in stats]
            y = np.array([n in best for n in m], float)
            if len(m) < 2 or y.all() or not y.any():
                continue
            moments_data.append((frame_features(stats, eyes, looks, m), y, m, (stats, eyes)))

    out = {"on": t.get("on", True), "when": time.strftime("%Y-%m-%d %H:%M"), "decisions": n_decisions}
    if shares:
        out["keep_share"] = round(float(np.median(shares)), 3)
        out["keep_shoots"] = len(shares)
    habits = {}
    for kind, d in edit_deltas.items():
        n = len(next(iter(d.values()), []))
        if n < MIN_EDITS:
            continue
        for key, vals in d.items():
            off = int(round(float(np.median(vals)) * n / (n + MIN_EDITS)))   # careful with few examples
            if abs(off) >= MIN_OFFSET:
                habits.setdefault(kind, {})[key] = off
        out.setdefault("edit_counts", {})[kind] = n
    if habits:
        out["edit_habits"] = habits
    pairs = sum(int(y.sum() * (len(y) - y.sum())) for _, y, _, _ in moments_data)
    out["pick_pairs"] = pairs
    if pairs >= MIN_PAIRS and len(moments_data) >= 10:
        rng = np.random.default_rng(0)
        idx = rng.permutation(len(moments_data))
        acc_l, acc_r = [], []
        for f in np.array_split(idx, 5):
            fs = set(f.tolist())
            train = [moments_data[i] for i in idx if i not in fs]
            test = [moments_data[i] for i in f]
            w, mu, sd = _fit(np.concatenate([x for x, _, _, _ in train]), np.concatenate([y for _, y, _, _ in train]))
            acc_l.append(_pair_acc(lambda m: ((m[0] - mu) / sd) @ w, test))
            acc_r.append(_pair_acc(lambda m: rule_score(m[3][0], m[3][1], m[2]), test))
        out["pick_test"] = {"learned": round(float(np.mean(acc_l)), 3), "built_in": round(float(np.mean(acc_r)), 3)}
        if np.mean(acc_l) >= np.mean(acc_r) + PICK_MARGIN:
            w, mu, sd = _fit(np.concatenate([x for x, _, _, _ in moments_data]), np.concatenate([y for _, y, _, _ in moments_data]))
            out["pick_model"] = {"w": w.round(4).tolist(), "mu": mu.round(4).tolist(), "sd": sd.round(4).tolist()}
    _write_json(paths.TASTE, out)
    return out


# ---------------------------------------------------------------------------
# Using it (Prepare)

def keep_share(default):
    t = load()
    if t.get("on") and t.get("keep_share"):
        return min(0.4, max(0.08, t["keep_share"]))
    return default


def starting_edits(kind, recipe):
    """Prepare's recipe for this light, plus your habits."""
    t = load()
    out = dict(recipe)
    if t.get("on"):
        for key, off in t.get("edit_habits", {}).get(kind, {}).items():
            out[key] = int(max(-100, min(100, out.get(key, 0) + off)))
    return out


def pick_scores(stats, eyes, looks, frames):
    """Your learned preference among these frames, or None (use the built-in picker)."""
    t = load()
    m = t.get("pick_model")
    if not (t.get("on") and m):
        return None
    X = frame_features(stats, eyes, looks, frames)
    return ((X - np.array(m["mu"])) / np.array(m["sd"])) @ np.array(m["w"])


# ---------------------------------------------------------------------------
# In plain words, for the page

def describe():
    t = load()
    lines = []
    if t.get("keep_share"):
        share = t["keep_share"]
        lines.append({"what": "How many you keep",
                      "text": f"You keep about 1 in {max(2, round(1 / share))} photos in Best Of ({round(share * 100)}%), so Prepare suggests about that many.",
                      "used": True})
    else:
        lines.append({"what": "How many you keep", "text": "Not learned yet: finish going through a shoot's Best Of (100+ photos).", "used": False})
    habits = t.get("edit_habits", {})
    if habits:
        for kind, h in habits.items():
            bits = ", ".join(f"{SLIDER_NAMES[k]} {v:+d}" for k, v in sorted(h.items(), key=lambda kv: -abs(kv[1])))
            lines.append({"what": f"Edits in {LIGHT_NAMES.get(kind, kind)}",
                          "text": f"You usually change the starting edits by {bits}, so new shoots start there "
                                  f"({t.get('edit_counts', {}).get(kind, 0)} photos).", "used": True})
    else:
        counts = t.get("edit_counts", {})
        lines.append({"what": "Edit habits",
                      "text": "Learning from the photos you edit by hand after Prepare, per kind of light. "
                              f"It needs about {MIN_EDITS} edited photos of one kind of light first"
                              + (f" (so far: {', '.join(f'{LIGHT_NAMES.get(k, k)} {n}' for k, n in counts.items())})." if counts else "."),
                      "used": False})
    pt = t.get("pick_test")
    if t.get("pick_model"):
        lines.append({"what": "Which frame you pick",
                      "text": f"Learned from your Best Of: it chose your frame {round(pt['learned'] * 100)}% of the time on moments it hadn't seen, "
                              f"against {round(pt['built_in'] * 100)}% for the built-in picker, so Prepare uses it.", "used": True})
    elif pt:
        lines.append({"what": "Which frame you pick",
                      "text": f"Tested, not used yet: it matched your choice {round(pt['learned'] * 100)}% of the time against "
                              f"{round(pt['built_in'] * 100)}% for the built-in picker. Your picks depend on things like "
                              "expressions it can't judge yet; it'll retry as you review more shoots.", "used": False})
    else:
        lines.append({"what": "Which frame you pick",
                      "text": "Not enough reviewed moments yet to test against the built-in picker.", "used": False})
    return {"on": t.get("on", True), "when": t.get("when"), "decisions": t.get("decisions", 0), "lines": lines}
