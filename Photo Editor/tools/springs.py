"""M3 Expressive springs as CSS easing: a linear() curve plus how long the
spring takes to settle. Prints the tokens for web/editor.css.

  python3 tools/springs.py

A spring of mass 1, stiffness k and damping ratio z, let go one unit from its
rest point (M3's motion scheme values, m3.material.io/styles/motion)."""
import math

SPRINGS = {   # name: (stiffness, damping ratio)
    "fast-spatial": (800, 0.6),
    "default-spatial": (380, 0.8),
    "slow-spatial": (200, 0.8),
    "fast-effects": (3800, 1.0),
    "default-effects": (1600, 1.0),
}


def position(k, z, t):
    w0 = math.sqrt(k)
    if z < 1:
        wd = w0 * math.sqrt(1 - z * z)
        return 1 - math.exp(-z * w0 * t) * (math.cos(wd * t) + z * w0 / wd * math.sin(wd * t))
    return 1 - math.exp(-w0 * t) * (1 + w0 * t)


def settle(k, z, within=0.002):
    """Seconds until it stays within `within` of rest."""
    t, last_out = 0.0, 0.0
    while t < 3:
        if abs(1 - position(k, z, t)) > within:
            last_out = t
        t += 0.001
    return last_out


def css(k, z, points=32):
    d = settle(k, z)
    stops = [position(k, z, d * i / points) for i in range(points + 1)]
    stops[-1] = 1
    return round(d * 1000), "linear(" + ", ".join(f"{v:.3f}".rstrip("0").rstrip(".") or "0" for v in stops) + ")"


if __name__ == "__main__":
    for name, (k, z) in SPRINGS.items():
        ms, curve = css(k, z)
        print(f"  --md-sys-motion-spring-{name}: {curve};")
        print(f"  --md-sys-motion-spring-{name}-duration: {ms}ms;")
