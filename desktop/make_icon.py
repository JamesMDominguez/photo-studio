"""Draws Photo Studio's app icon (the amber camera tile from the editor's
header) at every size macOS wants, into an .iconset folder for iconutil.
  python3 make_icon.py OUT.iconset
"""
import os
import sys

from PIL import Image, ImageDraw

AMBER = (185, 120, 31)        # --accent in web/editor.css
CREAM = (251, 250, 248)


def draw(size):
    s = size * 4                                    # draw big, shrink smooth
    im = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    m = s * 0.09                                    # macOS icon margin
    d.rounded_rectangle((m, m, s - m, s - m), radius=s * 0.19, fill=AMBER)
    # Camera body, lens and top bump, in cream.
    w = s * 0.12
    body = (s * 0.24, s * 0.36, s * 0.76, s * 0.70)
    d.rounded_rectangle(body, radius=s * 0.06, outline=CREAM, width=int(w * 0.45))
    d.rounded_rectangle((s * 0.39, s * 0.29, s * 0.61, s * 0.37), radius=s * 0.03, fill=CREAM)
    r = s * 0.10
    cx, cy = s * 0.5, s * 0.53
    d.ellipse((cx - r, cy - r, cx + r, cy + r), outline=CREAM, width=int(w * 0.45))
    return im.resize((size, size), Image.LANCZOS)


def main(out):
    os.makedirs(out, exist_ok=True)
    for base in (16, 32, 128, 256, 512):
        draw(base).save(os.path.join(out, f"icon_{base}x{base}.png"))
        draw(base * 2).save(os.path.join(out, f"icon_{base}x{base}@2x.png"))


if __name__ == "__main__":
    main(sys.argv[1])
