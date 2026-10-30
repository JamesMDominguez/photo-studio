"""Who's in each photo: finds the people in a shoot and suggests groups.

bin/faces fingerprints every face (and the outfit under it) and every whole
figure in a photo. Faces that look alike are sorted into people; figures whose
face is turned away or too small are matched to a person by their outfit,
since people keep the same clothes through a shoot. You name each person once
(and say whether they're a parent, child or grandparent), and every photo gets
a suggested group such as "Whole family", "Couple" or "Grandparents".

Saved with the client (store.py documents, in .studio/studio.db):
  people.json   the people found, who is in each photo, and their face boxes
  names.json    the names and roles you gave each person
Rebuildable, in .studio/cache/:
  faces.jsonl   raw fingerprints, one line per photo (resumable)
  people.npz    each person's average face, to keep their number on a re-run
"""
import paths
import collections
import json
import os
import subprocess

import numpy as np

FACES = os.path.join(paths.BIN, "faces")
BATCH = 20          # photos per run of bin/faces
FACE_CUT = 0.40     # how alike two faces must be to count as one person
MIN_SHARE = 0.04    # a person must have at least this share of all faces
ASSIGN_CUT = 0.75   # how close a leftover face must be to join a person
MIN_QUALITY = 0.2   # leftover faces below this are usually hands or blur
OUTFIT_CUT = 0.16   # how close an outfit must be to count as that person
BURST_SHARE = 0.5   # someone in half a burst's frames is in all of them
BURST_GAP = 6       # seconds, as in server.py

ROLES = ("parent", "child", "grandparent", "other", "ignore")
NUMBERS = "zero one two three four five six seven eight nine ten".split()


def norm(rows):
    a = np.array(rows, np.float32)
    return a / np.maximum(np.linalg.norm(a, axis=-1, keepdims=True), 1e-6)


# ---------------------------------------------------------------------------
# 1. Fingerprints

def fingerprint(shoot, keys, tick):
    """Run bin/faces on photos not done yet. Calls tick() once per photo."""
    path = shoot.cache("faces.jsonl")
    done = set()
    if os.path.exists(path):
        with open(path) as fh:
            for line in fh:
                try:
                    done.add(json.loads(line)["n"])
                except (ValueError, KeyError):
                    pass
    for k in keys:
        if k in done:
            tick()
    todo = [k for k in keys if k not in done]
    for i in range(0, len(todo), BATCH):
        chunk = todo[i:i + BATCH]
        by_path = {shoot.original(k): k for k in chunk}
        res = subprocess.run(["nice", "-n", "10", FACES] + list(by_path), capture_output=True, text=True, timeout=900)
        lines = []
        for line in res.stdout.splitlines():
            try:
                r = json.loads(line)
            except ValueError:
                continue
            k = by_path.get(r.pop("file", None))
            if k and "error" not in r:
                r["n"] = k
                lines.append(json.dumps(r))
        with open(path, "a") as fh:
            fh.write("".join(l + "\n" for l in lines))
        for _ in chunk:
            tick()


# ---------------------------------------------------------------------------
# 2. Sorting faces into people

def cluster(F, photo):
    """Average-linkage clustering of face prints; faces in one photo never merge."""
    n = len(F)
    dist = 1 - F @ F.T
    np.fill_diagonal(dist, np.inf)
    dist[photo[:, None] == photo[None, :]] = np.inf
    size = np.ones(n)
    members = {i: [i] for i in range(n)}
    photos_of = {i: {photo[i]} for i in range(n)}
    while members:
        i, j = np.unravel_index(np.argmin(dist), dist.shape)
        if dist[i, j] > FACE_CUT:
            break
        new = (dist[i] * size[i] + dist[j] * size[j]) / (size[i] + size[j])
        both = photos_of[i] | photos_of[j]
        for k in members:
            if k not in (i, j) and photos_of[k] & both:
                new[k] = np.inf
        new[j] = np.inf
        dist[i, :] = new
        dist[:, i] = new
        dist[i, i] = np.inf
        dist[j, :] = np.inf
        dist[:, j] = np.inf
        size[i] += size[j]
        members[i] += members.pop(j)
        photos_of[i] = both
        photos_of.pop(j)
    return sorted(members.values(), key=len, reverse=True)


def inside_head(fb, bb):
    """Is face box fb this figure's own head (top of the box, near the middle)?"""
    cx, cy = fb[0] + fb[2] / 2, fb[1] + fb[3] / 2
    return (bb[0] + 0.2 * bb[2] <= cx <= bb[0] + 0.8 * bb[2] and bb[1] <= cy <= bb[1] + 0.25 * bb[3]
            and fb[2] >= 0.15 * bb[2])


def find_people(shoot, photos):
    """Sort the shoot's faces into people and work out who is in each photo."""
    rows = []
    with open(shoot.cache("faces.jsonl")) as fh:
        for line in fh:
            try:
                rows.append(json.loads(line))
            except ValueError:
                pass
    known = {p["n"] for p in photos}
    rows = [r for r in rows if r["n"] in known]
    faces = [(r["n"], f) for r in rows for f in r["faces"] if f["face"] and f["body"]]
    result = {"people": [], "photos": {}, "faces": {}}
    if not faces:
        shoot.store.put("people.json", result)
        return result

    F = norm([f["face"] for _, f in faces])
    B = norm([f["body"] for _, f in faces])
    photo = np.array([n for n, _ in faces])
    groups = [g for g in cluster(F, photo) if len(g) >= max(3, MIN_SHARE * len(faces))]
    label = -np.ones(len(faces), int)
    for pi, g in enumerate(groups):
        label[g] = pi

    # Keep each person's number from the last run, so their name stays with them.
    old = shoot.cache("people.npz")
    order = list(range(len(groups)))
    centres = norm([F[g].mean(0) for g in groups]) if groups else np.zeros((0, F.shape[1]))
    if os.path.exists(old) and groups:
        prev = np.load(old)["face"]
        sim = centres @ prev.T
        ids, free = {}, set(range(len(groups)))
        for a, b in sorted(((a, b) for a in range(len(groups)) for b in range(len(prev))), key=lambda ab: -sim[ab]):
            if a in free and b not in ids.values() and sim[a, b] > 0.8:
                ids[a] = b
                free.discard(a)
        nxt = max(list(ids.values()) + [len(prev) - 1]) + 1
        for a in sorted(free):
            ids[a] = nxt
            nxt += 1
        order = [ids[a] for a in range(len(groups))]
    pid = lambda pi: f"p{order[pi] + 1}"

    # Leftover faces (turned, tilted) join the closest person not already in that photo.
    by_photo = collections.defaultdict(list)
    for i, (n, _) in enumerate(faces):
        by_photo[n].append(i)
    if groups:
        cb = norm([B[g].mean(0) for g in groups])
        d = (1 - F @ centres.T) + 0.5 * (1 - B @ cb.T)
        for n, ids_ in by_photo.items():
            taken = {label[i] for i in ids_ if label[i] >= 0}
            for i in sorted((i for i in ids_ if label[i] < 0), key=lambda i: d[i].min()):
                if faces[i][1]["quality"] < MIN_QUALITY:
                    continue
                for k in np.argsort(d[i]):
                    if k not in taken:
                        if d[i, k] < ASSIGN_CUT:
                            label[i] = k
                            taken.add(k)
                        break

    present = {n: {int(label[i]) for i in by_photo.get(n, []) if label[i] >= 0} for n in known}

    # Figures whose face we couldn't read: match the outfit.
    fidx = {(n, tuple(f["box"])): i for i, (n, f) in enumerate(faces)}
    samples, sample_label, bodies = [], [], []
    for r in rows:
        for b in r.get("people", []):
            if not b["print"]:
                continue
            bodies.append((r["n"], b))
            own = {int(label[fidx[(r["n"], tuple(f["box"]))]]) for f in r["faces"]
                   if (r["n"], tuple(f["box"])) in fidx and inside_head(f["box"], b["box"])}
            own.discard(-1)
            if len(own) == 1:
                samples.append(b["print"])
                sample_label.append(own.pop())
    if samples and bodies:
        X, y = norm(samples), np.array(sample_label)
        sims = norm([b["print"] for _, b in bodies]) @ X.T
        for (n, _), s in zip(bodies, sims):
            for k in range(len(groups)):
                m = np.sort(s[y == k])
                # Second nearest, so a figure can't vouch for itself.
                if len(m) >= 2 and 1 - m[-2] < OUTFIT_CUT:
                    present[n].add(k)

    # Someone in most frames of a burst is in all of them (a head turned for a moment).
    bursts, cur, prev = [], [], None
    for p in sorted(photos, key=lambda p: (p["t"], p["n"])):
        if prev and (p["t"] - prev["t"] > BURST_GAP or p["scene"] != prev["scene"]):
            bursts.append(cur)
            cur = []
        cur.append(p["n"])
        prev = p
    if cur:
        bursts.append(cur)
    for b in bursts:
        cnt = collections.Counter(x for n in b for x in present[n])
        common = {x for x, c in cnt.items() if c >= BURST_SHARE * len(b)}
        for n in b:
            present[n] |= common

    for pi, g in enumerate(groups):
        best = max(g, key=lambda i: faces[i][1]["quality"])
        result["people"].append({"id": pid(pi), "count": sum(pi in s for s in present.values()),
                                 "cover": [faces[best][0], faces[best][1]["box"]]})
    result["people"].sort(key=lambda p: -p["count"])
    result["photos"] = {n: sorted(pid(k) for k in s) for n, s in present.items() if s}
    result["faces"] = {n: [[faces[i][1]["box"], pid(label[i]) if label[i] >= 0 else None] for i in ids_]
                       for n, ids_ in by_photo.items()}
    if groups:
        full = np.zeros((max(order) + 1, F.shape[1]), np.float32)
        if os.path.exists(old):
            prev = np.load(old)["face"]
            full[:len(prev)] = prev
        full[order] = centres
        np.savez(old, face=full)
    shoot.store.put("people.json", result)
    return result


# ---------------------------------------------------------------------------
# 3. Names and group suggestions

def names(shoot):
    return shoot.store.get("names.json", {})


def set_name(shoot, pid, name=None, role=None):
    with shoot.lock:
        n = names(shoot)
        e = n.setdefault(pid, {})
        if name is not None:
            e["name"] = name.strip()[:30]
        if role is not None:
            e["role"] = role if role in ROLES else ""
        shoot.store.put("names.json", n)


def suggest_group(ids, info, everyone):
    """Group name for a photo with these people in it, or "" if unsure."""
    ids = [i for i in ids if info.get(i, {}).get("role") != "ignore"]
    if not ids:
        return ""
    label = lambda i: info.get(i, {}).get("name") or ""
    if set(ids) >= everyone and len(everyone) > 1:
        return "Whole family"
    roles = collections.Counter(info.get(i, {}).get("role") or "" for i in ids)
    total = collections.Counter(info.get(i, {}).get("role") or "" for i in everyone)
    if roles["grandparent"] and not roles[""] and not roles["other"]:
        return "Grandparents"
    if not roles[""] and not roles["other"]:
        if roles["parent"] and roles["child"] and (roles["parent"], roles["child"]) == (total["parent"], total["child"]):
            n = len(ids)
            return f"Family of {NUMBERS[n]}" if n < len(NUMBERS) else "Family"
        if roles["parent"] and not roles["child"]:
            return "Couple" if roles["parent"] == 2 else label(ids[0])
        if roles["child"] and not roles["parent"]:
            return "Kids" if roles["child"] > 1 else label(ids[0])
        if roles["parent"] and roles["child"]:
            return "Parents & kids"
    named = sorted({label(i) for i in ids if label(i)})
    if len(named) != len(ids):
        return ""
    return " & ".join(named) if len(named) <= 3 else "Group"


def summary(shoot):
    """Everything the editor shows on the People tab."""
    data = shoot.store.get("people.json", None)
    if data is None:
        return {"ready": False}
    info = names(shoot)
    # People you gave the same name are one person.
    canon = {}
    for p in data["people"]:
        nm = (info.get(p["id"], {}).get("name") or "").lower()
        first = next((q["id"] for q in data["people"] if nm and (info.get(q["id"], {}).get("name") or "").lower() == nm), p["id"])
        canon[p["id"]] = first
    photos = {n: sorted({canon.get(i, i) for i in ids}) for n, ids in data["photos"].items()}
    everyone = {canon[p["id"]] for p in data["people"] if info.get(canon[p["id"]], {}).get("role") != "ignore"}
    suggest = {n: suggest_group(ids, info, everyone) for n, ids in photos.items()}
    people = []
    for p in data["people"]:
        if canon[p["id"]] != p["id"]:
            continue
        people.append({"id": p["id"], "name": info.get(p["id"], {}).get("name", ""),
                       "role": info.get(p["id"], {}).get("role", ""),
                       "count": sum(p["id"] in ids for ids in photos.values())})
    return {"ready": True, "people": people, "photos": photos, "suggest": {n: g for n, g in suggest.items() if g},
            "faces": data.get("faces", {})}


COVER_MIN = 3   # coverage: fewer Best Of than this for a person, or this many photos of a group with none, is worth a note


def coverage(shoot):
    """Who and what is missing from Best Of, for the client page: people in too
    few picks, kinds of shot (Dad alone, the grandparents…) taken but not picked,
    and picks with closed eyes. Quiet when nothing is missing."""
    d = summary(shoot)
    best = set(shoot.store.get("best.json", []))
    if not d.get("ready") or not best:
        return {"ready": False}
    aside = shoot.store.get("aside.json", {})
    least = min(COVER_MIN, max(1, round(len(best) / 4)))   # a small set: only flag someone missing entirely
    issues = []
    for q in d["people"]:
        if q["role"] == "ignore" or not q["count"]:
            continue
        n = sum(q["id"] in d["photos"].get(k, []) for k in best)
        if n < least:
            who = q["name"] or f"Person {q['id'][1:]}"
            issues.append({"kind": "person", "pid": q["id"],
                           "text": f"{who} isn't in any Best Of" if not n else f"{who} is in only {n} Best Of"})
    shot = collections.Counter(g for k, g in d["suggest"].items() if k not in aside and g != "Group")
    picked = collections.Counter(d["suggest"][k] for k in best if k in d["suggest"])
    solo = {(q["name"] or ""): q["id"] for q in d["people"] if q["name"]}
    for g, n in shot.most_common():
        if n >= COVER_MIN and not picked[g] and not any(i["kind"] == "person" and i.get("pid") == solo.get(g) for i in issues):
            issues.append({"kind": "group", "group": g, "pid": solo.get(g),
                           "text": f"{g + ' alone' if g in solo else g}: {n} taken, none in Best Of"})
    eyes = sum(1 for k in best if shoot.store.get("flags.json", {}).get(k) == "eyes")
    if eyes:
        issues.append({"kind": "eyes", "text": f"{eyes} Best Of may have closed eyes"})
    return {"ready": True, "people": sum(1 for q in d["people"] if q["role"] != "ignore"), "issues": issues}


def cover(shoot, pid):
    """(photo key, face box) for a person's clearest face."""
    data = shoot.store.get("people.json", {"people": []})
    for p in data["people"]:
        if p["id"] == pid:
            return p["cover"]
    return None
