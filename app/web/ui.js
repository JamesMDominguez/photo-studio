// Reusable UI primitives: DOM/API helpers, snackbar, M3 Expressive shapes,
// springs, view transitions, morphing loaders, custom sliders, and dialogs.

export const $ = id => document.getElementById(id);
export const enc = encodeURIComponent;
export const esc = t => String(t).replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
export const plural = (n, w) => `${n} ${w}${n === 1 ? "" : "s"}`;
export const isoDay = d => d.toLocaleDateString("en-CA");
export const plusDays = (iso, n) => { const d = new Date(iso + "T00:00:00"); d.setDate(d.getDate() + n); return isoDay(d); };

export const store = {
  get(k, d) { try { return localStorage.getItem(k) ?? d; } catch { return d; } },
  set(k, v) { try { localStorage.setItem(k, v); } catch {} },
};

export async function api(path, body) {
  const r = await fetch(path, body ? { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) } : {});
  if (!r.ok) throw new Error(`${path}: ${r.status}`);
  return r.json();
}

export function loadImage(url) {
  return new Promise((res, rej) => { const im = new Image(); im.onload = () => res(im); im.onerror = rej; im.src = url; });
}

// Snackbar (M3): a short message at the bottom. With an action (Undo) it stays
// up longer, and while the pointer is on it.
export function toast(msg, action) {
  const t = $("toast");
  const text = document.createElement("span"); text.textContent = msg;
  t.replaceChildren(text);
  if (action) {
    const b = document.createElement("button"); b.type = "button"; b.className = "snack-action";
    b.textContent = action.label || "Undo";
    b.onclick = () => { clearTimeout(toast.t); t.classList.remove("show"); action.run(); };
    t.appendChild(b);
  }
  t.classList.toggle("has-action", !!action);
  t.classList.add("show");
  toast.wait = action?.stay ? 0 : action ? 6000 : 2200;   // stay: until its button is used
  clearTimeout(toast.t); if (toast.wait) toast.t = setTimeout(() => t.classList.remove("show"), toast.wait);
}
$("toast").onmouseenter = () => clearTimeout(toast.t);
$("toast").onmouseleave = () => { if (toast.wait !== 0) toast.t = setTimeout(() => $("toast").classList.remove("show"), toast.wait || 2200); };

// Shapes (M3 Expressive) as a radius that changes with the angle, so any two
// can morph: points around a centre, joined by smooth curves.
export const SHAPE = (() => {
  const lobes = (n, a, turn = 0) => t => 1 + a * Math.cos(n * t + turn);
  const squircle = (a, b, e) => t => (Math.abs(Math.cos(t) / a) ** e + Math.abs(Math.sin(t) / b) ** e) ** (-1 / e);
  const polygon = (n, round) => t => { const s = 2 * Math.PI / n, u = ((t % s) + s) % s - s / 2; return (1 - round) * Math.cos(Math.PI / n) / Math.cos(u) + round; };
  return {
    softBurst: lobes(10, .09), cookie9: lobes(9, .07), pentagon: polygon(5, .45), pill: squircle(1, .58, 3),
    sunny: lobes(8, .055), cookie4: lobes(4, .11), oval: squircle(1, .78, 2),
    circle: () => 1, arch: t => Math.sin(t) > 0 ? squircle(1, 1, 5)(t) : 1, softSquare: squircle(1, 1, 4.5),
    clover: lobes(4, .16, Math.PI / 4), scallops: lobes(9, .06), sunburst: lobes(8, .085),
  };
})();
export function shapePoints(r, n) {   // n points, the farthest at distance 1
  const raw = Array.from({ length: n }, (_, i) => { const t = i / n * 2 * Math.PI - Math.PI / 2; return [Math.cos(t) * r(t), Math.sin(t) * r(t)]; });
  const max = Math.max(...raw.map(([x, y]) => Math.hypot(x, y)));
  return raw.map(([x, y]) => [x / max, y / max]);
}
export function shapePath(pts, R, cx = 0, cy = 0) {
  const n = pts.length, P = pts.map(([x, y]) => [cx + x * R, cy + y * R]);
  const f = ([x, y]) => `${x.toFixed(2)} ${y.toFixed(2)}`, mid = (a, b) => [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2];
  let d = `M${f(mid(P[n - 1], P[0]))}`;
  for (let i = 0; i < n; i++) d += `Q${f(P[i])} ${f(mid(P[i], P[(i + 1) % n]))}`;
  return d + "Z";
}

// Springs for things that follow your hand (M3 Expressive): unlike the CSS
// curves they start from the current speed, so a flick keeps its momentum.
// velocity is in units per second; returns a function that stops it.
export const SPRING = { fast: { stiffness: 800, damping: .6 }, default: { stiffness: 380, damping: .8 }, still: { stiffness: 800, damping: 1 } };
export const reduceMotion = () => matchMedia("(prefers-reduced-motion: reduce)").matches;
export function spring({ from, to, velocity = 0, stiffness = 380, damping = .8, precision = .5, onUpdate, onDone }) {
  if (reduceMotion()) { onUpdate(to); onDone?.(); return () => {}; }
  let x = from - to, v = velocity, last = performance.now(), id;
  const c = 2 * damping * Math.sqrt(stiffness);
  const step = now => {
    const dt = Math.min(.05, (now - last) / 1000) / 4; last = now;
    for (let k = 0; k < 4; k++) { v += (-stiffness * x - c * v) * dt; x += v * dt; }
    if (Math.abs(x) < precision && Math.abs(v) < precision * 10) { onUpdate(to); onDone?.(); return; }
    onUpdate(to + x);
    id = requestAnimationFrame(step);
  };
  id = requestAnimationFrame(step);
  return () => cancelAnimationFrame(id);
}

// Faces (M3 Expressive shapes): one shape per role, so a family reads at a
// glance; changing the role morphs the face into its new shape.
const FACE_SHAPE = { parent: "arch", child: "sunburst", grandparent: "clover", other: "scallops", ignore: "softSquare" };
const facePoints = role => shapePoints(SHAPE[FACE_SHAPE[role] || "circle"], 48);
let faceCount = 0;
export function faceEl(src, role, pid) {
  const el = document.createElement("span"), id = `face-clip-${++faceCount}`;
  el.className = "face"; el.dataset.role = role || ""; el.dataset.pid = pid;
  el.pts = facePoints(role);
  el.innerHTML = `<svg viewBox="0 0 100 100" aria-hidden="true"><clipPath id="${id}"><path d="${shapePath(el.pts, 50, 50, 50)}"/></clipPath>` +
    `<image width="100" height="100" preserveAspectRatio="xMidYMid slice" clip-path="url(#${id})"/></svg>`;
  el.querySelector("image").setAttribute("href", src);
  return el;
}
export function morphFace(el, role) {
  role = role || "";
  if (el.dataset.role === role) return;
  el.dataset.role = role;
  const from = el.pts, to = facePoints(role), path = el.querySelector("path");
  el.stop?.();
  el.stop = spring({ from: 0, to: 1, ...SPRING.fast, precision: .002, onUpdate: k => {
    el.pts = from.map((p, i) => [p[0] + (to[i][0] - p[0]) * k, p[1] + (to[i][1] - p[1]) * k]);
    path.setAttribute("d", shapePath(el.pts, 50, 50, 50));
  }, onDone: () => { el.pts = to; } });
}

// Hero transition (M3 Expressive): what you clicked grows into what replaces it
// (and back), with the browser's view transitions. find() gives the element on
// the new screen. Without view transitions, or with Reduce motion, it just changes.
export function hero(from, change, find) {
  return heroes(from ? [from] : [], change, () => [find?.()]);
}
// The same for several at once: froms[i] grows into find()[i] (a contact sheet
// unfolding into the photos it stands for). Ones with no partner just fade.
export async function heroes(froms, change, find) {
  froms = froms.filter(el => el?.isConnected);
  if (!document.startViewTransition || reduceMotion() || !froms.length) return change();
  let tos = [];
  const tag = (el, i) => { el.style.viewTransitionName = `hero-${i}`; el.style.viewTransitionClass = "hero"; };
  const untag = el => { if (el) el.style.viewTransitionName = el.style.viewTransitionClass = ""; };
  froms.forEach(tag);
  const vt = document.startViewTransition(async () => {
    froms.forEach(untag);
    await change();
    tos = (find?.() || []).slice(0, froms.length);
    tos.forEach((el, i) => el && tag(el, i));
  });
  try { await vt.finished; } catch {} finally { tos.forEach(untag); }
}

// Loading indicator (M3 Expressive): a shape that keeps changing (soft burst,
// cookie, pentagon, pill, sunny, four-leaf, oval) while it turns, for waits
// with no "N of M"; SVG morphs from one to the next.
const LOADER_PATHS = ["softBurst", "cookie9", "pentagon", "pill", "sunny", "cookie4", "oval"].map(k => shapePath(shapePoints(SHAPE[k], 40), 19));
export function loader(cls = "", label = "Loading") {
  const n = LOADER_PATHS.length;
  const morph = reduceMotion() ? "" : `<animate attributeName="d" dur="${(n * 0.65).toFixed(2)}s" repeatCount="indefinite" calcMode="spline"
    keyTimes="${Array.from({ length: n + 1 }, (_, i) => (i / n).toFixed(4)).join(";")}" keySplines="${Array(n).fill("0.3 0 0 1").join(";")}"
    values="${[...LOADER_PATHS, LOADER_PATHS[0]].join(";")}"/>`;
  return `<span class="loader ${cls}" role="progressbar" aria-label="${label}"><svg viewBox="-24 -24 48 48" aria-hidden="true"><path d="${LOADER_PATHS[0]}">${morph}</path></svg></span>`;
}
for (const el of document.querySelectorAll(".loader:empty")) el.outerHTML = loader(el.className.replace("loader", "").trim(), el.getAttribute("aria-label") || "Loading");

// Sliders (M3 Expressive): a thick track split around a slim upright handle,
// filled from the middle (sliders that go both ways) or from the start (one
// way), with dots at the unfilled ends. The real <input type=range> sits on
// top, invisible, so dragging, keys and the existing handlers work as before;
// these spans only draw it. Every slider in a .row gets one when it appears,
// and is redrawn whenever its value changes, however it was changed.
const XS_GAP = 6;   // px between the handle and each side of the track
const SLIDER_ICONS = {
  sun: '<circle cx="12" cy="12" r="3.5"/><path d="M12 3v2M12 19v2M3 12h2M19 12h2M5.6 5.6 7 7M17 17l1.4 1.4M5.6 18.4 7 17M17 7l1.4-1.4"/>',
  contrast: '<circle cx="12" cy="12" r="8"/><path d="M12 4a8 8 0 0 1 0 16z" fill="currentColor"/>',
  highlights: '<circle cx="12" cy="12" r="8"/><path d="M7.2 7.6h9.6M5.2 10.6h13.6"/>',
  shadows: '<circle cx="12" cy="12" r="8"/><path d="M5.2 13.4h13.6M7.2 16.4h9.6"/>',
  blacks: '<circle cx="12" cy="12" r="7.5" fill="currentColor"/>',
  fade: '<circle cx="12" cy="12" r="8" stroke-dasharray="2.6 2.4"/>',
  warmth: '<path d="M10 14.5V5.5a2 2 0 0 1 4 0v9a3.6 3.6 0 1 1-4 0z"/><path d="M12 9.5v6.5"/>',
  tint: '<path d="M12 3.5s6 6.6 6 11a6 6 0 0 1-12 0c0-4.4 6-11 6-11z"/>',
  saturation: '<path d="M12 3.5s6 6.6 6 11a6 6 0 0 1-12 0c0-4.4 6-11 6-11z"/><path d="M12 3.5s6 6.6 6 11a6 6 0 0 1-6 6z" fill="currentColor"/>',
  sparkle: '<path d="M12 3.5l1.9 5.1L19 10.5l-5.1 1.9L12 17.5l-1.9-5.1L5 10.5l5.1-1.9z"/>',
  aperture: '<circle cx="12" cy="12" r="8"/><path d="M12 4l3.2 7M20 12l-7.6.6M14.6 19.6l-4.4-6M4.4 14.6l6-4.4M8 5.1l1.6 7.4"/>',
  leaf: '<path d="M5 19c0-8.2 6-13.2 14-14 0 8.2-5 14-13 14z"/><path d="M5 19l7.5-7.5"/>',
  palette: '<path d="M12 4a8 8 0 1 0 0 16c1.1 0 1.6-.8 1.6-1.6 0-1.1-1-1.4-1-2.4 0-.9.7-1.5 1.6-1.5H16a4 4 0 0 0 4-4C20 6.9 16.4 4 12 4z"/><circle cx="8" cy="11" r="1" fill="currentColor"/><circle cx="10.6" cy="7.8" r="1" fill="currentColor"/><circle cx="14.6" cy="7.8" r="1" fill="currentColor"/>',
  vignette: '<rect x="4" y="5" width="16" height="14" rx="3"/><ellipse cx="12" cy="12" rx="5" ry="3.8"/>',
  grain: '<g fill="currentColor" stroke="none"><circle cx="7" cy="7" r="1.3"/><circle cx="12" cy="7" r="1.3"/><circle cx="17" cy="7" r="1.3"/><circle cx="9.5" cy="12" r="1.3"/><circle cx="14.5" cy="12" r="1.3"/><circle cx="7" cy="17" r="1.3"/><circle cx="12" cy="17" r="1.3"/><circle cx="17" cy="17" r="1.3"/></g>',
  rotate: '<path d="M18.5 12a6.5 6.5 0 1 1-1.9-4.6"/><path d="M18.6 4.2v4h-4"/>',
  face: '<circle cx="12" cy="12" r="8"/><path d="M9.2 10h.01M14.8 10h.01M9 14.6c1.7 1.3 4.3 1.3 6 0"/>',
};
const SLIDER_ICON = {
  exposure: "sun", p_exposure: "sun", b_exposure: "sun", l_bright: "sun",
  contrast: "contrast", l_contrast: "contrast", highlights: "highlights", shadows: "shadows", blacks: "blacks", l_fade: "fade",
  warmth: "warmth", p_warmth: "warmth", b_warmth: "warmth", tint: "tint", vibrance: "sparkle",
  saturation: "saturation", b_saturation: "saturation", l_sat: "saturation", blur: "aperture", look_less: "sparkle",
  g_hue: "leaf", g_sat: "leaf", g_lum: "leaf", sh_hue: "palette", sh_amt: "palette", hi_hue: "palette", hi_amt: "palette",
  vignette: "vignette", grain: "grain", angle: "rotate", smooth: "face", whiten: "sparkle",
};
export function sliderButton(row, key, reset) { row.dataset.icon = SLIDER_ICON[key] || "sparkle"; row.dataset.reset = reset; }
export function paintSlider(input) {
  const xs = input.parentElement;
  if (!xs?.classList.contains("xs")) return;
  const min = +input.min, max = +input.max, v = (+input.value - min) / (max - min);
  const z = min < 0 && max > 0 ? -min / (max - min) : 0;   // where the fill starts
  // The handle's centre, matching where the browser puts its own (4px) thumb.
  const at = f => `calc(${f} * (100% - 4px) + 2px)`;
  xs.style.setProperty("--at", at(v));
  if (xs.classList.contains("hue") && xs.offsetWidth) xs.style.setProperty("--xs-w", xs.offsetWidth + "px");   // the rainbow spans the whole track
  const fill = xs.querySelector(".xs-fill"), lo = Math.min(v, z), hi = Math.max(v, z);
  fill.hidden = Math.abs(v - z) < 1e-9 || input.classList.contains("hue");
  if (!fill.hidden) {
    const loGap = v < z ? XS_GAP : 0, hiGap = v > z ? XS_GAP : 0;
    const fromStart = z === 0;   // one-way: the fill starts at the track's edge
    fill.style.left = fromStart ? "0px" : `calc(${at(lo)} + ${loGap}px)`;
    fill.style.right = `calc(100% - ${at(hi)} + ${hiGap}px)`;
    fill.classList.toggle("from-start", fromStart);
  }
  xs.classList.toggle("start-on", z === 0 && v > 0);
  const row = xs.parentElement;
  if (row?.dataset.reset !== undefined) row.classList.toggle("changed", +input.value !== +row.dataset.reset);
  xs.classList.toggle("end-on", v >= 1);
}
export function makeSlider(input) {
  if (input.parentElement?.classList.contains("xs") || input.id === "zoom") return;
  const xs = document.createElement("span");
  xs.className = "xs" + (input.classList.contains("hue") ? " hue" : "");
  input.replaceWith(xs);
  xs.innerHTML = `<span class="xs-l"></span><span class="xs-r"></span><span class="xs-fill"></span><span class="xs-h"></span>`;
  xs.prepend(input);
  const row = xs.parentElement;
  if (row?.dataset.icon && !row.querySelector(".xs-icon")) {
    const b = document.createElement("button");
    b.type = "button"; b.className = "xs-icon";
    const name = row.querySelector("label")?.textContent || "this";
    b.title = `Reset ${name.replace(/ \(.*\)$/, "")}`;
    b.setAttribute("aria-label", b.title);
    b.innerHTML = `<svg class="i" viewBox="0 0 24 24" aria-hidden="true">${SLIDER_ICONS[row.dataset.icon] || SLIDER_ICONS.sparkle}</svg>`;
    // Back to where it starts, through the slider's own handler (so it saves and Undo works).
    b.onclick = () => { if (+input.value === +row.dataset.reset) return; input.value = row.dataset.reset; input.dispatchEvent(new Event("input", { bubbles: true })); };
    row.prepend(b);
    row.classList.add("has-icon");
  }
  paintSlider(input);
}
// Redraw on any change of value: the user's (input) or the code's (setting .value).
document.addEventListener("input", e => { if (e.target.type === "range") paintSlider(e.target); }, true);
{
  const desc = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value");
  Object.defineProperty(HTMLInputElement.prototype, "value", {
    ...desc,
    set(v) { desc.set.call(this, v); if (this.type === "range") paintSlider(this); },
  });
}
new MutationObserver(() => { for (const i of document.querySelectorAll('.row input[type="range"]')) makeSlider(i); })
  .observe(document.body, { childList: true, subtree: true });
for (const i of document.querySelectorAll('.row input[type="range"]')) makeSlider(i);

// Progress, updated in place: text, then a wavy bar when how far is known
// (frac 0..1), or the loading indicator when it isn't.
// A <select> shown as the app's own menu (the system dropdown looked out of place).
// The select stays, hidden, as the value: code that reads .value, sets it, refills
// its options or listens for "change" keeps working.
export function menuSelect(sel) {
  const b = document.createElement("button");
  b.type = "button"; b.className = "role-btn pick-btn"; b.setAttribute("aria-haspopup", "menu");
  b.setAttribute("aria-label", sel.getAttribute("aria-label") || "");
  const show = () => {
    const o = sel.options[sel.selectedIndex];
    b.dataset.role = sel.value;
    b.innerHTML = `<span></span><span class="caret">▾</span>`;
    b.firstChild.textContent = o ? o.textContent : "";
    b.disabled = sel.disabled;
  };
  const desc = Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, "value");
  Object.defineProperty(sel, "value", { get() { return desc.get.call(this); }, set(v) { desc.set.call(this, v); show(); } });
  new MutationObserver(show).observe(sel, { childList: true, subtree: true, attributes: true, attributeFilter: ["disabled"] });
  sel.addEventListener("change", show);
  b.onclick = e => {
    e.stopPropagation();
    const old = document.querySelector(".menu"); if (old) { old.remove(); if (old.owner === b) return; }
    const m = document.createElement("div"); m.className = "menu"; m.setAttribute("role", "menu"); m.owner = b;
    const r = b.getBoundingClientRect();
    m.style.left = `${r.left + scrollX}px`; m.style.top = `${r.bottom + scrollY + 6}px`; m.style.minWidth = `${Math.max(200, r.width)}px`;
    for (const o of sel.options) {
      if (o.value === "" || o.disabled) continue;   // "Add an area…"-style prompts are the button's label, not a choice
      const it = document.createElement("button"); it.setAttribute("role", "menuitemradio"); it.setAttribute("aria-checked", o.value === sel.value);
      it.textContent = o.textContent;
      it.onclick = () => { m.remove(); if (o.value !== sel.value) { desc.set.call(sel, o.value); sel.dispatchEvent(new Event("change")); } show(); };
      m.appendChild(it);
    }
    document.body.appendChild(m);
  };
  sel.hidden = true;
  sel.after(b);
  show();
  return b;
}

export function showProgress(el, text, frac) {
  let t = el.querySelector(":scope > .ptext");
  if (!t) { el.innerHTML = `<span class="ptext"></span>`; t = el.firstChild; }
  t.textContent = text;
  const bar = el.querySelector(":scope > .track"), spin = el.querySelector(":scope > .loader");
  if (frac != null) {
    spin?.remove();
    if (!bar) el.insertAdjacentHTML("beforeend", `<div class="track"><i></i></div>`);
    el.querySelector(":scope > .track > i").style.width = `${Math.round(Math.min(1, frac) * 100)}%`;
  } else {
    bar?.remove();
    if (!spin) t.insertAdjacentHTML("beforebegin", loader("small"));
  }
}

// modal({title, text, fields, ok, cancel, danger, onInput, submit}) → the
// fields' values, or null if cancelled. submit(values) may return an error
// message to show (the window stays open) or nothing to close it.
export function modal({ title, text = "", fields = [], ok = "OK", cancel = "Cancel", danger = false, onInput, submit, extra }) {
  return new Promise(resolve => {
    const d = document.createElement("dialog");
    d.className = "modal";
    d.innerHTML = `<form method="dialog"><h2></h2><p></p><div class="fields"></div><div class="extra"></div><div class="err" role="alert"></div><div class="buttons"></div></form>`;
    d.querySelector("h2").textContent = title;
    d.querySelector("p").textContent = text;
    if (!text) d.querySelector("p").remove();
    const host = d.querySelector(".fields");
    const inputs = {};
    const addField = (f, into) => {
      const lab = document.createElement("label"); lab.className = "field";
      lab.innerHTML = `<span></span><input>`;
      lab.querySelector("span").textContent = f.label;
      const inp = lab.querySelector("input");
      inp.type = f.type || "text"; inp.name = f.name; inp.value = f.value || ""; inp.placeholder = f.placeholder || "";
      if (f.required) inp.required = true;
      if (f.hint) { const h = document.createElement("div"); h.className = "hint"; h.textContent = f.hint; lab.appendChild(h); }
      inputs[f.name] = inp; into.appendChild(lab);
    };
    for (const f of fields) {
      if (Array.isArray(f)) { const row = document.createElement("div"); row.className = "row2"; f.forEach(x => addField(x, row)); host.appendChild(row); }
      else addField(f, host);
    }
    if (extra) d.querySelector(".extra").appendChild(extra);
    const btns = d.querySelector(".buttons"), err = d.querySelector(".err");
    if (!fields.length) err.remove();
    if (cancel) {
      const c = document.createElement("button"); c.type = "button"; c.className = "btn"; c.textContent = cancel;
      c.onclick = () => d.close("cancel"); btns.appendChild(c);
    }
    const okBtn = document.createElement("button"); okBtn.type = "submit"; okBtn.className = `btn ${danger ? "danger" : "primary"}`; okBtn.textContent = ok;
    btns.appendChild(okBtn);
    const values = () => Object.fromEntries(Object.entries(inputs).map(([k, i]) => [k, i.value.trim()]));
    // Keys typed here are for the form, not the editor's shortcuts.
    d.addEventListener("keydown", e => e.stopPropagation());
    if (onInput) d.addEventListener("input", e => onInput(inputs, e.target, d));
    let done = false;
    d.querySelector("form").addEventListener("submit", async e => {
      e.preventDefault();
      if (submit) {
        okBtn.disabled = true;
        const msg = await submit(values()).catch(() => "Couldn't reach Photo Studio");
        okBtn.disabled = false;
        if (msg) { if (err.isConnected) err.textContent = msg; else toast(msg); return; }
      }
      done = true; d.close("ok");
    });
    d.addEventListener("close", () => { resolve(done ? values() : null); d.remove(); });
    document.body.appendChild(d);
    if (onInput) onInput(inputs, null, d);
    d.showModal();
    (Object.values(inputs)[0] || okBtn).focus();
  });
}
export const tell = (title, text) => modal({ title, text, cancel: null });
export const askYesNo = (title, text, ok, danger) => modal({ title, text, ok, danger }).then(v => v !== null);
