"""Preview vs export: renders one photo with each set of settings below twice,
with server.py's render() (what exports use) and web/render.js's
renderPixels() (the live preview, run in Node), and fails if any pixel
differs by more than 1 step out of 255.

Run with check.sh. Reads a photo's previews and outlines from the first
available client; never changes its edits.
"""
import json
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import numpy as np
from PIL import Image
import segments
import server as S

CASES = {
    "plain": [],
    "people+gradient": [{"parts": [{"type": "people"}, {"type": "linear", "op": "intersect", "x1": 0, "y1": 0.3, "x2": 0, "y2": 0.9}], "adj": {"exposure": 40, "warmth": 20}}],
    "sky+range": [{"parts": [{"type": "sky"}, {"type": "range", "op": "intersect", "lo": 60, "hi": 100, "soft": 10}], "adj": {"highlights": -60, "saturation": 30}}],
    "radial-inverted": [{"parts": [{"type": "radial", "cx": 0.5, "cy": 0.5, "rx": 0.4, "ry": 0.4, "feather": 50, "invert": True}], "adj": {"exposure": -40}}],
    "skin-smooth": [{"parts": [{"type": "face", "region": "skin"}], "adj": {"smooth": 80, "exposure": 10}}],
    "teeth+eyes-whiten": [{"parts": [{"type": "face", "region": "teeth"}, {"type": "face", "region": "eyes", "op": "add"}], "adj": {"whiten": 70}}],
    "scene": [{"parts": [{"type": "ground"}], "adj": {"exposure": -30, "warmth": 20}},
              {"parts": [{"type": "greenery"}, {"type": "water", "op": "add"}], "adj": {"saturation": -40, "contrast": 20}}],
    "lens-blur": "blur",
}


def main():
    shoot, key = None, None
    for c in S.list_clients():
        sh = S.Shoot(os.path.join(S.CLIENTS, c["name"]))
        if sh.photos:
            shoot, key = sh, sh.photos[0]["n"]
            break
    if not shoot:
        print("parity: skipped (no client with photos)")
        return 0
    pv = np.asarray(Image.open(shoot.preview(key)).convert("RGB"))
    H, W = pv.shape[:2]
    pmu = np.asarray(Image.open(shoot.mask(key)).convert("L"))
    m = S.refine_mask(pmu.astype(np.float32) / 255)
    base = {k: v for k, v in shoot.edits().get(key, {}).items() if k != "masks"}
    tmp = tempfile.mkdtemp(prefix="parity-")
    pv.tofile(os.path.join(tmp, "src.raw"))
    pmu.tofile(os.path.join(tmp, "people.raw"))
    jobs = []
    for name, masks in CASES.items():
        s = dict(base)
        s["blur"] = 70 if masks == "blur" else 0
        s["masks"] = [] if masks == "blur" else S.clean_masks(masks)
        p = S.settings_to_params(s)
        src, files = {"people": m}, {}
        for n in sorted(S.mask_sources(s) - {"people"}):
            f = S.mask_source_file(shoot, key, n)
            if not f:
                continue
            im = np.asarray(Image.open(f).convert("RGB" if n == "detail" else "L").resize((W, H)))
            src[n] = (im.astype(np.float32) - 128) / 510 if n == "detail" else im.astype(np.float32) / 255
            files[n] = f"{name}.{n.replace(':', '_')}.raw"
            im.tofile(os.path.join(tmp, files[n]))
        f = pv.astype(np.float32) / 255
        lens = None
        if p["blur"]:
            lf = segments.lens(shoot, key)
            p["blur"] = min(p["blur"], lf["cap"] / 100)   # same cap as export_one()
            s["blur"] = round(p["blur"] * 100)
            lens = {"keep": f"{name}.lens-keep.raw", "depth": f"{name}.lens-depth.raw", "levels": []}
            np.asarray(Image.open(lf["keep"]).convert("L")).tofile(os.path.join(tmp, lens["keep"]))
            np.asarray(Image.open(lf["depth"]).convert("L")).tofile(os.path.join(tmp, lens["depth"]))
            lvs = []
            for i, q in enumerate(lf["levels"]):
                a = np.asarray(Image.open(q).convert("RGB"))
                a.tofile(os.path.join(tmp, f"{name}.lens-{i}.raw"))
                lens["levels"].append(f"{name}.lens-{i}.raw")
                lvs.append(a.astype(np.float32) / 255)
            dep = np.asarray(Image.open(lf["depth"]).convert("L"), np.float32) / 255
            keep = np.asarray(Image.open(lf["keep"]).convert("L"), np.float32) / 255
            f = S.lens_blur(f, keep, dep, lvs, p["blur"])
        center = S.look_center(m) if p["look"] else (0.5, 0.5)
        pos = S.look_pos(s, W, H, np.arange(H), 1.0, center)
        (S.render(f, m, p, pos, src) * 255 + 0.5).astype(np.uint8).tofile(os.path.join(tmp, f"{name}.py.raw"))
        jobs.append({"name": name, "settings": s, "sources": files, "lens": lens, "center": list(center)})
    with open(os.path.join(tmp, "jobs.json"), "w") as fh:
        json.dump({"W": W, "H": H, "jobs": jobs}, fh)
    r = subprocess.run(["node", os.path.join(HERE, "parity.mjs"), tmp])
    for f in os.listdir(tmp):
        os.remove(os.path.join(tmp, f))
    os.rmdir(tmp)
    return r.returncode


if __name__ == "__main__":
    sys.exit(main())
