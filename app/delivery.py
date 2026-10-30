"""Delivery copies: the client's photos, named, sized and tagged for sending.

Two sets, each written to the client's Exports folder:
  Best Of          <Name>/Full Resolution (for printing)/<Name> - 001.jpg ...
                   <Name>/Web Size (for sharing)/<Name> - 001.jpg ...
  Signature Edits  <Name>/Signature Edits/<Name> - 001.jpg ...
                   (the photos you mark ✦ Signature, with finishing touches:
                   smooth skin, whiten teeth and eyes, lens blur; a photo's
                   own masks or lens blur win, and saved edits never change)
Numbered in shoot order. Each photo is tagged with its group and the names of
the people in it (keywords any photo app can search, and Finder tags). An
optional zip of each set sits next to the folder. A new export replaces the
last one; the old copies go to the Trash. Sending stays yours to do.

Settings per client, in the client's client.json document under "delivery"
(store.py, .studio/studio.db).
"""
import os
import plistlib
import re
import shutil
import subprocess
import time
import zipfile
from xml.sax.saxutils import escape

from PIL import Image

import paths
import people
from render import clean_masks

DEFAULTS = {"name": "", "full": "Full Resolution (for printing)", "web": "Web Size (for sharing)",
            "web_size": 2048, "signature": "Signature Edits", "zip": True,
            "touch": {"smooth": 35, "teeth": 35, "eyes": 15, "blur": 35}}


def default_name(client):
    """'Garcia Family - 2026-11-02' → 'Garcia Family'."""
    n = re.sub(r"\s*\(test\)\s*$", "", client)
    n = re.sub(r"\s*-\s*\d{4}-\d{2}-\d{2}.*$", "", n)
    return n.strip() or client


def defaults():
    """DEFAULTS with the user's own (Settings page, settings.json "delivery")
    on top: they apply to every client that hasn't changed that setting."""
    mine = paths.setting("delivery") or {}
    d = {**DEFAULTS, **{k: mine[k] for k in ("web_size", "zip") if k in mine}}
    d["touch"] = {**DEFAULTS["touch"], **{k: v for k, v in (mine.get("touch") or {}).items() if k in DEFAULTS["touch"]}}
    return d


def save_defaults(changes):
    mine = dict(paths.setting("delivery") or {})
    if "web_size" in changes:
        mine["web_size"] = max(800, min(4096, int(changes["web_size"] or 2048)))
    if "zip" in changes:
        mine["zip"] = bool(changes["zip"])
    if isinstance(changes.get("touch"), dict):
        mine["touch"] = {k: max(0, min(100, int(v))) for k, v in changes["touch"].items() if k in DEFAULTS["touch"]}
    paths.save_setting("delivery", mine)
    return defaults()


def settings(shoot):
    meta = shoot.store.get("client.json", {})
    base = defaults()
    d = {**base, **meta.get("delivery", {})}
    d["touch"] = {**base["touch"], **meta.get("delivery", {}).get("touch", {})}
    d["name"] = d["name"] or default_name(shoot.name)
    return d


def save_settings(shoot, changes):
    with shoot.lock:
        meta = shoot.store.get("client.json", {})
        d = meta.setdefault("delivery", {})
        for k in ("name", "full", "web", "signature"):
            if k in changes:
                v = re.sub(r'[/\\\\:*?"<>|]', "", str(changes[k] or "")).strip()[:80]
                d[k] = v
        if "web_size" in changes:
            d["web_size"] = max(800, min(4096, int(changes["web_size"] or 2048)))
        if "zip" in changes:
            d["zip"] = bool(changes["zip"])
        if isinstance(changes.get("touch"), dict):
            d["touch"] = {k: max(0, min(100, int(v))) for k, v in changes["touch"].items() if k in DEFAULTS["touch"]}
        shoot.store.put("client.json", meta)
    return settings(shoot)


def finishing(s, touch):
    """A photo's saved settings plus finishing touches (for Signature Edits)."""
    s = dict(s)
    if not [m for m in s.get("masks", []) if m.get("adj")]:   # your own masks win
        masks = []
        if touch.get("smooth"):
            masks.append({"name": "Face skin", "parts": [{"type": "face", "region": "skin"}], "adj": {"smooth": touch["smooth"]}})
        if touch.get("teeth"):
            masks.append({"name": "Teeth", "parts": [{"type": "face", "region": "teeth"}], "adj": {"whiten": touch["teeth"]}})
        if touch.get("eyes"):
            masks.append({"name": "Eyes", "parts": [{"type": "face", "region": "eyes"}], "adj": {"whiten": touch["eyes"]}})
        if masks:
            s["masks"] = clean_masks(masks)
    if not s.get("blur") and touch.get("blur"):   # your own Lens blur wins
        s["blur"] = touch["blur"]
    return s


def keywords_for(shoot, key, names):
    words = []
    g = shoot.by_key[key].get("group")
    if g:
        words.append(g)
    words += [n for n in names.get(key, []) if n and n not in words]
    return words


def people_names(shoot):
    """{photo: [names of the people in it]}, from who's who."""
    try:
        info = people.summary(shoot)
    except Exception:
        return {}
    if not info.get("ready"):
        return {}
    named = {p["id"]: p["name"] for p in info.get("people", []) if p.get("name") and p.get("role") != "ignore"}
    return {k: [named[i] for i in ids if i in named] for k, ids in info.get("photos", {}).items()}


def xmp_packet(words):
    items = "".join(f"<rdf:li>{escape(w)}</rdf:li>" for w in words)
    return ('<?xpacket begin="﻿" id="W5M0MpCehiHzreSzNTczkc9d"?>'
            '<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">'
            '<rdf:Description rdf:about="" xmlns:dc="http://purl.org/dc/elements/1.1/">'
            f"<dc:subject><rdf:Bag>{items}</rdf:Bag></dc:subject>"
            '</rdf:Description></rdf:RDF></x:xmpmeta><?xpacket end="w"?>').encode("utf-8")


def finder_tags(path, words):
    if not words:
        return
    data = plistlib.dumps(list(words), fmt=plistlib.FMT_BINARY).hex()
    subprocess.run(["xattr", "-wx", "com.apple.metadata:_kMDItemUserTags", data, path], capture_output=True)


def web_copy(src, dst, size, words):
    im = Image.open(src)
    exif, icc = im.getexif(), im.info.get("icc_profile")
    im = im.convert("RGB")
    im.thumbnail((size, size), Image.LANCZOS)
    kw = {"quality": 88, "exif": exif.tobytes()}
    if icc:
        kw["icc_profile"] = icc
    if words:
        kw["xmp"] = xmp_packet(words)
    im.save(dst + ".part", "JPEG", **kw)
    os.replace(dst + ".part", dst)
    finder_tags(dst, words)


def zip_folder(folder, zip_path):
    tmp = zip_path + ".part"
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_STORED) as z:   # JPEGs don't shrink further
        base = os.path.dirname(folder)
        for root, dirs, files in os.walk(folder):
            dirs[:] = sorted(d for d in dirs if not d.startswith("."))
            for f in sorted(files):
                if not f.startswith("."):
                    full = os.path.join(root, f)
                    z.write(full, os.path.relpath(full, base))
    os.replace(tmp, zip_path)


def to_trash(path):
    if os.path.exists(path):
        r = subprocess.run(["/usr/bin/trash", path], capture_output=True)
        if r.returncode != 0 and os.path.exists(path):   # no trash command: keep it, renamed
            os.replace(path, path + f" (old {time.strftime('%Y-%m-%d %H%M')})")


def run(shoot, kind, export_fn, tick=None):
    """Write one set ("best" or "signature"). tick(done, total) reports progress."""
    tick = tick or (lambda *a: None)
    d = settings(shoot)
    shoot.refresh()
    order = sorted(shoot.photos, key=lambda p: (p["t"], p["n"]))
    if kind == "signature":
        keys = [p["n"] for p in order if p.get("sig") and not p.get("aside")]
    else:
        keys = [p["n"] for p in order if p.get("best") and not p.get("aside")]
    if not keys:
        raise ValueError("No Signature photos marked yet" if kind == "signature" else "No Best Of photos yet")
    edits = shoot.edits()
    names = people_names(shoot)
    digits = max(3, len(str(len(keys))))
    top = os.path.join(shoot.exports, d["name"])
    work = os.path.join(shoot.exports, f".{d['name']} - {kind} (exporting)")
    shutil.rmtree(work, ignore_errors=True)
    if kind == "signature":
        folders = {"full": os.path.join(work, d["signature"])}
    else:
        folders = {"full": os.path.join(work, d["full"]), "web": os.path.join(work, d["web"])}
    for f in folders.values():
        os.makedirs(f, exist_ok=True)
    for i, key in enumerate(keys, 1):
        tick(i - 1, len(keys))
        s = dict(edits.get(key, {}))
        if kind == "signature":
            s = finishing(s, d["touch"])
        words = keywords_for(shoot, key, names)
        fname = f"{d['name']} - {i:0{digits}d}.jpg"
        full = os.path.join(folders["full"], fname)
        export_fn(shoot, key, s, dst=full, keywords=words)
        finder_tags(full, words)
        if "web" in folders:
            web_copy(full, os.path.join(folders["web"], fname), d["web_size"], words)
    tick(len(keys), len(keys))
    # Swap the new set in; the last one goes to the Trash.
    os.makedirs(top, exist_ok=True)
    for f in folders.values():
        final = os.path.join(top, os.path.basename(f))
        to_trash(final)
        os.replace(f, final)
    shutil.rmtree(work, ignore_errors=True)
    out = {"count": len(keys), "folder": top}
    if d["zip"]:
        label = d["name"] if kind == "best" else f"{d['name']} - {d['signature']}"
        zp = os.path.join(shoot.exports, label + ".zip")
        to_trash(zp)
        if kind == "best":
            # Both sizes in one zip, as the client gets them.
            tmpdir = os.path.join(shoot.exports, f".{d['name']} (zipping)")
            shutil.rmtree(tmpdir, ignore_errors=True)
            inner = os.path.join(tmpdir, d["name"])
            os.makedirs(inner)
            for f in (d["full"], d["web"]):
                os.symlink(os.path.join(top, f), os.path.join(inner, f))
            zip_folder_follow(inner, zp)
            shutil.rmtree(tmpdir, ignore_errors=True)
        else:
            zip_folder(os.path.join(top, d["signature"]), zp)
        out["zip"] = zp
    return out


def zip_folder_follow(folder, zip_path):
    """zip_folder, following the symlinks used to gather both sizes."""
    tmp = zip_path + ".part"
    base = os.path.dirname(folder)
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_STORED) as z:
        for root, dirs, files in os.walk(folder, followlinks=True):
            dirs[:] = sorted(d for d in dirs if not d.startswith("."))
            for f in sorted(files):
                if not f.startswith("."):
                    full = os.path.join(root, f)
                    z.write(full, os.path.relpath(full, base))
    os.replace(tmp, zip_path)
