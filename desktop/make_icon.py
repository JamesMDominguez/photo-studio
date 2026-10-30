"""Draws Photo Studio's app icon (the instant camera from app/web/logo.svg)
at every size macOS wants, into an .iconset folder for iconutil.
  python3 make_icon.py OUT.iconset
The shapes are logo.svg's, on its 96-unit grid; change both together.
"""
import os
import sys

from PIL import Image, ImageDraw

SKY = (157, 191, 217)
INK = (43, 38, 32)
CREAM = (251, 243, 230)
SUN = (242, 179, 61)
TERRACOTTA = (210, 105, 60)
SAGE = (127, 162, 122)
LENS = (110, 156, 196)
SLOT = (90, 82, 74)


def draw(size):
    s = size * 4                                    # draw big, shrink smooth
    im = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    m = s * 0.09                                    # macOS icon margin
    k = (s - 2 * m) / 96                            # logo.svg units to pixels

    def box(x, y, w, h):
        return (m + x * k, m + y * k, m + (x + w) * k, m + (y + h) * k)

    def rect(x, y, w, h, fill, r=0):
        d.rounded_rectangle(box(x, y, w, h), radius=r * k, fill=fill)

    def circle(cx, cy, r, fill):
        d.ellipse(box(cx - r, cy - r, 2 * r, 2 * r), fill=fill)

    rect(0, 0, 96, 96, SKY, 22)
    rect(18, 18, 60, 62, INK, 10)                   # the body; the bottom stays dark
    rect(18, 18, 60, 44, CREAM, 10)
    rect(18, 50, 60, 12, CREAM)
    rect(18, 55, 60, 2.4, SUN)                      # the stripe
    rect(18, 57.4, 60, 2.4, TERRACOTTA)
    rect(18, 59.8, 60, 2.2, SAGE)
    rect(23, 24, 9, 7, INK, 2)                      # viewfinder
    rect(60, 24, 12, 7, SUN, 2)                     # flash
    circle(48, 38, 13, INK)                         # lens
    circle(48, 38, 7.5, LENS)
    circle(45.5, 35.5, 2, CREAM)
    rect(31, 69, 34, 3.5, SLOT, 1.75)               # where the print comes out
    return im.resize((size, size), Image.LANCZOS)


def main(out):
    os.makedirs(out, exist_ok=True)
    for base in (16, 32, 128, 256, 512):
        draw(base).save(os.path.join(out, f"icon_{base}x{base}.png"))
        draw(base * 2).save(os.path.join(out, f"icon_{base}x{base}@2x.png"))


if __name__ == "__main__":
    main(sys.argv[1])
