"""Photo Studio's colour palettes (web/editor.css tokens) in the Material 3 way: a hue and chroma held fixed, tone =
CIE L* (0 black .. 100 white), chroma reduced only where sRGB can't show it.
(M3 measures hue/chroma in CAM16; CIELAB LCh is close enough for this.)"""
import math
import sys


def srgb_to_lin(c):
    c /= 255
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def lin_to_srgb(c):
    c = 12.92 * c if c <= 0.0031308 else 1.055 * c ** (1 / 2.4) - 0.055
    return c * 255


M = [[0.4124564, 0.3575761, 0.1804375], [0.2126729, 0.7151522, 0.0721750], [0.0193339, 0.1191920, 0.9503041]]
Mi = [[3.2404542, -1.5371385, -0.4985314], [-0.9692660, 1.8760108, 0.0415560], [0.0556434, -0.2040259, 1.0572252]]
W = (0.95047, 1.0, 1.08883)


def f(t):
    return t ** (1 / 3) if t > 216 / 24389 else (24389 / 27 * t + 16) / 116


def fi(t):
    return t ** 3 if t ** 3 > 216 / 24389 else (116 * t - 16) / (24389 / 27)


def hex_to_lch(h):
    r, g, b = (srgb_to_lin(int(h[i:i + 2], 16)) for i in (1, 3, 5))
    x, y, z = (sum(M[i][j] * v for j, v in enumerate((r, g, b))) for i in range(3))
    fx, fy, fz = f(x / W[0]), f(y / W[1]), f(z / W[2])
    L, a, bb = 116 * fy - 16, 500 * (fx - fy), 200 * (fy - fz)
    return L, math.hypot(a, bb), math.degrees(math.atan2(bb, a)) % 360


def lch_to_rgb(L, C, H):
    a, b = C * math.cos(math.radians(H)), C * math.sin(math.radians(H))
    fy = (L + 16) / 116
    x, y, z = W[0] * fi(fy + a / 500), W[1] * fi(fy), W[2] * fi(fy - b / 200)
    return [lin_to_srgb(sum(Mi[i][j] * v for j, v in enumerate((x, y, z)))) for i in range(3)]


def tone(H, C, T):
    lo, hi = 0.0, C
    for _ in range(40):   # largest chroma (up to C) that fits in sRGB
        mid = (lo + hi) / 2
        if all(-0.5 <= v <= 255.5 for v in lch_to_rgb(T, mid, H)):
            lo = mid
        else:
            hi = mid
    r, g, b = (min(255, max(0, round(v))) for v in lch_to_rgb(T, lo, H))
    return f"#{r:02x}{g:02x}{b:02x}"


def lum(h):
    r, g, b = (srgb_to_lin(int(h[i:i + 2], 16)) for i in (1, 3, 5))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(a, b):
    la, lb = sorted((lum(a), lum(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


if __name__ == "__main__":
    for h in sys.argv[1:]:
        L, C, H = hex_to_lch(h)
        print(f"{h}: tone {L:.1f} chroma {C:.1f} hue {H:.1f}")
