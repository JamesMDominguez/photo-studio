// The preview's colour math: the same as render() and friends in server.py,
// so what you see is what exports. checks/parity.py compares the two.
// Pure functions only (no page state), so the check can run them in Node.

// Same as LOOK_KEYS in server.py ("look" just remembers which look was applied).
export const LOOK_KEYS = ["l_bright", "l_contrast", "l_fade", "l_sat", "g_hue", "g_sat", "g_lum",
                   "sh_hue", "sh_amt", "hi_hue", "hi_amt", "vignette", "grain"];
export const AI_KEYS = ["p_exposure", "p_warmth", "b_exposure", "b_warmth", "b_saturation", "blur"];
export const faceSource = pt => "face:" + pt.region + (pt.pid ? ":" + pt.pid : "");
export const SCENE_PARTS = ["sky", "greenery", "ground", "water"];
// ---------------------------------------------------------------- render
// Same math as render() in server.py, so the preview matches the export.
export function params(s) {
  const g = k => (s[k] || 0) / 100;
  return { ev: g("exposure") * 1.5, pev: g("p_exposure"), bev: g("b_exposure"),
    warm: g("warmth"), pwarm: g("p_warmth"), bwarm: g("b_warmth"), tint: g("tint"),
    con: g("contrast"), hi: g("highlights"), sh: g("shadows"), blk: g("blacks"),
    vib: g("vibrance"), sat: g("saturation"), bsat: g("b_saturation"),
    // Look, same as settings_to_params() in server.py.
    look: LOOK_KEYS.some(k => s[k]), S: 1 - g("look_less"),
    lb: g("l_bright"), lc: g("l_contrast"), lf: g("l_fade"), ls: g("l_sat"),
    gh: g("g_hue"), gs: g("g_sat"), gl: g("g_lum"),
    shh: s.sh_hue || 0, sha: g("sh_amt"), hih: s.hi_hue || 0, hia: g("hi_amt"),
    vg: g("vignette"), gr: g("grain"),
    masks: (s.masks || []).filter(mk => mk.on !== false && mk.adj && Object.values(mk.adj).some(Boolean)) };
}

// Masks, same as part_weight() / mask_weight() / local_adjust() in server.py.
export function partWeight(pt, r, g, b, i, xn, yn, src, aspect) {
  let w;
  switch (pt.type) {
    case "subject": case "sky": case "greenery": case "ground": case "water": w = src[pt.type] ? src[pt.type][i] : 0; break;
    case "people": w = src.people ? src.people[i] : 0; break;
    case "background": w = src.people ? 1 - src.people[i] : 0; break;
    case "person": { const a = src["person:" + pt.pid]; w = a ? a[i] : 0; break; }
    case "face": { const a = src[faceSource(pt)]; w = a ? a[i] : 0; break; }
    case "linear": {
      const dx = (pt.x2 - pt.x1) * aspect, dy = pt.y2 - pt.y1, n = Math.max(dx * dx + dy * dy, 1e-6);
      w = 1 - sm(((xn * aspect - pt.x1 * aspect) * dx + (yn - pt.y1) * dy) / n); break;
    }
    case "radial": {
      const ex = (xn - pt.cx) / Math.max(pt.rx, 1e-3), ey = (yn - pt.cy) / Math.max(pt.ry, 1e-3);
      const f = Math.max(pt.feather / 100, 0.01);
      w = 1 - sm((Math.sqrt(ex * ex + ey * ey) - (1 - f)) / f); break;
    }
    case "range": {
      let L = 0.299 * r + 0.587 * g + 0.114 * b; L = (L < 0 ? 0 : L > 1 ? 1 : L) * 100;
      const sf = Math.max(pt.soft, 1);
      w = sm((L - (pt.lo - sf)) / sf) * sm(((pt.hi + sf) - L) / sf); break;
    }
    default: {  // color
      const a = r - (g + b) / 2, bb = 0.8660254 * (g - b);
      let d = (Math.atan2(bb, a) * 180 / Math.PI - pt.hue + 180) % 360; if (d < 0) d += 360; d -= 180;
      w = sm(1 - Math.abs(d) / Math.max(pt.width, 1)) * Math.min(Math.sqrt(a * a + bb * bb) / 0.08, 1);   // sqrt: same value as hypot, much faster
    }
  }
  return pt.invert ? 1 - w : w;
}
export function maskWeight(mk, r, g, b, i, xn, yn, src, aspect) {
  let w = null;
  for (const pt of mk.parts) {
    const c = partWeight(pt, r, g, b, i, xn, yn, src, aspect), op = pt.op || "add";
    if (w === null) w = c;
    else if (op === "add") w = Math.max(w, c);
    else if (op === "subtract") w = w * (1 - c);
    else w = w * c;
  }
  return w || 0;
}
export function adjConsts(adj) {
  const g = k => (adj[k] || 0) / 100, k = Math.pow(2, g("exposure") * 1.5 / 2.2), w = g("warmth");
  return { kr: (1 + 0.12 * w) * k, kg: (1 - 0.08 * g("tint")) * k, kb: (1 - 0.12 * w) * k,
           sh: g("shadows"), hi: g("highlights"), con: g("contrast"), sat: g("saturation"),
           smooth: g("smooth"), whiten: g("whiten") };
}
// Same hash as grain_noise() in server.py: fixed noise in -0.5..0.5.
export function grainNoise(x, y) {
  let n = (Math.imul(x, 374761393) + Math.imul(y, 668265263)) | 0;
  n = Math.imul(n ^ (n >>> 13), 1274126177);
  n = n ^ (n >>> 16);
  return (n & 0xffff) / 65535 - 0.5;
}
export const sm = t => { t = t < 0 ? 0 : t > 1 ? 1 : t; return t * t * (3 - 2 * t); };
// Where a vignette centres, same as look_center() in server.py.
export function lookCenter(m, w, h) {
  let tot = 0, sx = 0, sy = 0;
  for (let i = 0; i < m.length; i++) { const v = m[i]; if (v) { tot += v; sx += v * (i % w + 0.5); sy += v * (Math.floor(i / w) + 0.5); } }
  if (tot < 0.01 * m.length) return [0.5, 0.5];
  return [0.5 + 0.6 * (sx / tot / w - 0.5), 0.5 + 0.6 * (sy / tot / h - 0.5)];
}

// Per-pixel values that only depend on the photo's size and the vignette's
// centre, kept between redraws (the same numbers, just not recomputed).
let vigCache = { key: "" }, grainCache = { key: "" };
const GC40 = Math.cos(40 * Math.PI / 180), GS40 = Math.sin(40 * Math.PI / 180), GC150 = Math.cos(150 * Math.PI / 180), GS150 = Math.sin(150 * Math.PI / 180);
function vignetteMap(W, H, vcx, vcy, vhw, vhh) {
  const key = [W, H, vcx, vcy, vhw, vhh].join();
  if (vigCache.key !== key) {
    const m = new Float64Array(W * H);
    for (let i = 0; i < W * H; i++) {
      const px = i % W, py = (i - px) / W;
      const dx = ((px + 0.5) / W - vcx) / vhw, dy = ((py + 0.5) / H - vcy) / vhh;
      m[i] = sm((Math.sqrt(dx * dx + dy * dy) / 1.4142 - 0.35) / 0.75);
    }
    vigCache = { key, m };
  }
  return vigCache.m;
}
function grainMap(W, H) {
  const key = W + "x" + H;
  if (grainCache.key !== key) {
    const m = new Float64Array(W * H);
    for (let i = 0; i < W * H; i++) { const px = i % W; m[i] = grainNoise(px, (i - px) / W); }
    grainCache = { key, m };
  }
  return grainCache.m;
}

// y0..y1: only those rows (the editor's background threads each draw a band);
// out then holds just those rows. Without them, the whole photo.
export function renderPixels(src, mask, s, out, center, sources, ovl, y0 = 0, y1 = src.height) {
  const p = params(s), d = src.data, o = out.data;
  const from = y0 * src.width, n = y1 * src.width, base = o.length === d.length ? 0 : from * 4;
  const useMask = mask && AI_KEYS.some(k => s[k]);
  const tintG = 1 - 0.08 * p.tint;
  // Look constants (see look_pass() in server.py).
  const W = src.width, H = src.height, S = p.S;
  const fx0 = (s.crop_l || 0) / 1e4, fy0 = (s.crop_t || 0) / 1e4, fx1 = 1 - (s.crop_r || 0) / 1e4, fy1 = 1 - (s.crop_b || 0) / 1e4;
  const c0 = center || [0.5, 0.5];
  const vcx = Math.min(Math.max(c0[0], fx0), fx1), vcy = Math.min(Math.max(c0[1], fy0), fy1);
  const vhw = (fx1 - fx0) / 2, vhh = (fy1 - fy0) / 2;
  const greens = p.gh || p.gs || p.gl, th0 = Math.PI / 6 * p.gh, SQ3 = 1 / Math.sqrt(3);
  const shc = [0, -2.0943951, 2.0943951].map(o => Math.cos(p.shh * Math.PI / 180 + o));
  const hic = [0, -2.0943951, 2.0943951].map(o => Math.cos(p.hih * Math.PI / 180 + o));
  const masks = p.masks.map(mk => ({ mk, a: adjConsts(mk.adj) })), msrc = sources || {}, aspect = W / H;
  const vig = p.look && p.vg ? vignetteMap(W, H, vcx, vcy, vhw, vhh) : null, vk = p.vg * S * 0.55;
  const grain = p.look && p.gr ? grainMap(W, H) : null;
  for (let i = from; i < n; i++) {
    const j = i * 4;
    const m = useMask ? mask[i] : 0, bg = 1 - m;
    const ev = p.ev + m * p.pev + bg * p.bev;
    const w = p.warm + m * p.pwarm + bg * p.bwarm;
    const k = Math.pow(2, ev / 2.2);
    let r = d[j] / 255 * (1 + 0.12 * w) * k;
    let g = d[j + 1] / 255 * tintG * k;
    let b = d[j + 2] / 255 * (1 - 0.12 * w) * k;

    const y = Math.max(0.299 * r + 0.587 * g + 0.114 * b, 1e-4);
    const yc = Math.min(y, 1);
    const ht = Math.min(Math.max((yc - 0.45) / 0.55, 0), 1);
    const hw = ht * ht * (3 - 2 * ht) * (1.15 - yc);
    let y2 = yc + p.sh * 0.8 * yc * (1 - yc) * (1 - yc) + p.hi * 0.5 * hw;
    y2 = y2 < 0 ? 0 : y2 > 1 ? 1 : y2;
    let y3 = y2 + p.con * 0.35 * (y2 * y2 * (3 - 2 * y2) - y2);
    // Blacks, same as render() in server.py.
    if (p.blk < 0) { const bp = -0.15 * p.blk; y3 = (y3 - bp) / (1 - bp); y3 = y3 < 0 ? 0 : y3 > 1 ? 1 : y3; }
    else if (p.blk > 0) { const lf = 0.10 * p.blk; y3 = lf + y3 * (1 - lf); }
    const ratio = y3 / y;
    r *= ratio; g *= ratio; b *= ratio;

    const lum = 0.299 * r + 0.587 * g + 0.114 * b;
    const mx = Math.max(r, g, b), mn = Math.min(r, g, b);
    let sat = (mx - mn) / Math.max(mx, 1e-4);
    sat = sat < 0 ? 0 : sat > 1 ? 1 : sat;
    const f = 1 + p.sat + bg * p.bsat + p.vib * (1 - sat);
    r = lum + (r - lum) * f; g = lum + (g - lum) * f; b = lum + (b - lum) * f;

    let ow = 0;
    if (masks.length || ovl) {
      const mx0 = i % W, xn = (mx0 + 0.5) / W, yn = ((i - mx0) / W + 0.5) / H;
      if (ovl) ow = maskWeight(ovl, r, g, b, i, xn, yn, msrc, aspect);
      for (const { mk, a } of masks) {
        const w = maskWeight(mk, r, g, b, i, xn, yn, msrc, aspect);
        if (!w) continue;
        // Smooth skin, same as smooth_skin() in server.py.
        let br = r, bgn = g, bbl = b;
        if (a.smooth && msrc.detail) {
          const sl = Math.max((0.299 * d[j] + 0.587 * d[j + 1] + 0.114 * d[j + 2]) / 255, 0.02);
          let gn = (0.299 * r + 0.587 * g + 0.114 * b) / sl; gn = gn < 0 ? 0 : gn > 4 ? 4 : gn;
          const k3 = a.smooth * gn, dt = msrc.detail;
          br -= dt[i * 3] * k3; bgn -= dt[i * 3 + 1] * k3; bbl -= dt[i * 3 + 2] * k3;
        }
        let lr = br * a.kr, lg = bgn * a.kg, lb = bbl * a.kb;
        const yy = Math.max(0.299 * lr + 0.587 * lg + 0.114 * lb, 1e-4), yc2 = Math.min(yy, 1);
        const ht2 = Math.min(Math.max((yc2 - 0.45) / 0.55, 0), 1);
        const hw2 = ht2 * ht2 * (3 - 2 * ht2) * (1.15 - yc2);
        let z2 = yc2 + a.sh * 0.8 * yc2 * (1 - yc2) * (1 - yc2) + a.hi * 0.5 * hw2;
        z2 = z2 < 0 ? 0 : z2 > 1 ? 1 : z2;
        const z3 = z2 + a.con * 0.35 * (z2 * z2 * (3 - 2 * z2) - z2), q = z3 / yy;
        lr *= q; lg *= q; lb *= q;
        if (a.sat) { const lm = 0.299 * lr + 0.587 * lg + 0.114 * lb; lr = lm + (lr - lm) * (1 + a.sat); lg = lm + (lg - lm) * (1 + a.sat); lb = lm + (lb - lm) * (1 + a.sat); }
        if (a.whiten) {
          const lm = 0.299 * lr + 0.587 * lg + 0.114 * lb, f2 = 1 - 0.6 * a.whiten;
          lr = lm + (lr - lm) * f2; lg = lm + (lg - lm) * f2; lb = lm + (lb - lm) * f2;
          const y0 = Math.max(lm, 1e-4), yc3 = lm < 0 ? 0 : lm > 1 ? 1 : lm, q2 = (y0 + 0.3 * a.whiten * yc3 * (1 - yc3)) / y0;
          lr *= q2; lg *= q2; lb *= q2;
        }
        r += (lr - r) * w; g += (lg - g) * w; b += (lb - b) * w;
      }
    }

    if (p.look) {
      const kp = 1 - 0.6 * (mask ? mask[i] : 0);
      const yl = Math.max(0.299 * r + 0.587 * g + 0.114 * b, 1e-4);
      let t = yl > 1 ? 1 : yl;
      if (p.lb) t = Math.pow(t, 1 - 0.35 * p.lb * S);
      if (p.lc) t = t + p.lc * S * 0.5 * (sm(t) - t);
      if (p.lf > 0) { const fd = 0.16 * p.lf * S; t = fd + t * (1 - fd); }
      else if (p.lf < 0) { const bp = -0.08 * p.lf * S; t = (t - bp) / (1 - bp); t = t < 0 ? 0 : t > 1 ? 1 : t; }
      const rt = t / yl; r *= rt; g *= rt; b *= rt;
      if (p.ls) {
        const lm = 0.299 * r + 0.587 * g + 0.114 * b, fs = 1 + p.ls * S * 0.6 * kp;
        r = lm + (r - lm) * fs; g = lm + (g - lm) * fs; b = lm + (b - lm) * fs;
      }
      const ga = r - (g + b) / 2, gbb = 0.8660254 * (g - b);
      // Only hues within 55° of 95° (green) move. Two cross products rule the rest
      // out before the costly angle maths (the edges would weigh 0 anyway).
      if (greens && (ga || gbb) && GC40 * gbb - GS40 * ga >= -1e-12 && GS150 * ga - GC150 * gbb >= -1e-12) {
        const a = ga, bb = gbb;
        const hue = Math.atan2(bb, a) * 180 / Math.PI;
        let dh = (hue - 95 + 180) % 360; if (dh < 0) dh += 360; dh -= 180;
        const ch = Math.min(Math.sqrt(a * a + bb * bb) / 0.12, 1);
        const w = sm(1 - Math.abs(dh) / 55) * ch * kp * S;
        if (w) {
          const th = th0 * w, c = Math.cos(th), sn = Math.sin(th), mean = (r + g + b) / 3;
          const r2 = r * c + SQ3 * (b - g) * sn + mean * (1 - c);
          const g2 = g * c + SQ3 * (r - b) * sn + mean * (1 - c);
          const b2 = b * c + SQ3 * (g - r) * sn + mean * (1 - c);
          const lm = 0.299 * r2 + 0.587 * g2 + 0.114 * b2, fs = 1 + p.gs * w, fl = 1 + 0.35 * p.gl * w;
          r = (lm + (r2 - lm) * fs) * fl; g = (lm + (g2 - lm) * fs) * fl; b = (lm + (b2 - lm) * fs) * fl;
        }
      }
      if (p.sha) { const k2 = 0.18 * p.sha * S * (1 - t) * (1 - t) * kp; r += shc[0] * k2; g += shc[1] * k2; b += shc[2] * k2; }
      if (p.hia) { const k2 = 0.18 * p.hia * S * t * t * kp; r += hic[0] * k2; g += hic[1] * k2; b += hic[2] * k2; }
      if (vig) { const v = 1 + vk * vig[i]; r *= v; g *= v; b *= v; }
      if (grain) {
        const gn = grain[i] * 0.09 * p.gr * S * (0.4 + 2.4 * t * (1 - t));
        r += gn; g += gn; b += gn;
      }
    }

    // Selected mask shown in red (Masks tab "Show"); never exported.
    if (ow) { const k = 0.55 * ow; r = r * (1 - k) + 0.95 * k; g = g * (1 - k) + 0.2 * k; b = b * (1 - k) + 0.15 * k; }
    // Uint8ClampedArray rounds and clamps on its own.
    o[j - base] = r * 255; o[j - base + 1] = g * 255; o[j - base + 2] = b * 255;
    o[j - base + 3] = 255;
  }
}

// Crop/straighten geometry, same as apply_geometry() in server.py.
export const geo = s => ({ deg: (s.angle || 0) / 10, l: (s.crop_l || 0) / 1e4, t: (s.crop_t || 0) / 1e4,
                    r: (s.crop_r || 0) / 1e4, b: (s.crop_b || 0) / 1e4 });
export function fillScale(W, H, deg) {
  const a = Math.abs(deg * Math.PI / 180), c = Math.cos(a), s = Math.sin(a);
  return Math.max((W * c + H * s) / W, (W * s + H * c) / H);
}

// Lens blur, same as lens_blur() in server.py. The depth and blurred levels
// come from segments.lens(); the slider only picks between them, so it's quick.
export const LENS_SIGMAS = [0, 1.5, 3, 6, 12];
let lensCache = { c: null, amt: -1, img: null };
export function lensImage(c, amt) {
  if (lensCache.c === c && lensCache.amt === amt) return lensCache.img;
  const img = lensCache.c === c ? lensCache.img : new ImageData(c.w, c.h);
  lensRows(c, amt, img, 0, c.h);
  lensCache = { c, amt, img };
  return img;
}
// Rows y0..y1 of the lens-blurred photo into img (full size).
export function lensRows(c, amt, img, y0, y1) {
  // keep: who stays sharp (every person found), from segments.lens().
  const { keep, depth, levels } = c.sources.lens, d = c.src.data, o = img.data;
  const smax = amt * LENS_SIGMAS[LENS_SIGMAS.length - 1];
  for (let i = y0 * c.w; i < y1 * c.w; i++) {
    const j = i * 4, s = smax * depth[j] / 255, m = keep[j] / 255;
    const r0 = d[j] / 255, g0 = d[j + 1] / 255, b0 = d[j + 2] / 255;
    let r = r0, g = g0, b = b0;
    for (let k = 0; k < levels.length; k++) {
      let t = (s - LENS_SIGMAS[k]) / (LENS_SIGMAS[k + 1] - LENS_SIGMAS[k]);
      if (t <= 0) break;
      if (t > 1) t = 1;
      const L = levels[k];
      r += (L[j] / 255 - r) * t; g += (L[j + 1] / 255 - g) * t; b += (L[j + 2] / 255 - b) * t;
    }
    o[j] = (r + (r0 - r) * m) * 255; o[j + 1] = (g + (g0 - g) * m) * 255; o[j + 2] = (b + (b0 - b) * m) * 255; o[j + 3] = 255;
  }
}
