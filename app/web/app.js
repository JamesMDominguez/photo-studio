// Photo Studio editor: pages, editing, masks, people, home.
import { LOOK_KEYS, AI_KEYS, faceSource, SCENE_PARTS, params, partWeight, maskWeight, adjConsts, grainNoise, sm, lookCenter, renderPixels, geo, fillScale, LENS_SIGMAS, lensImage } from "./render.js";
import { $, enc, esc, plural, isoDay, plusDays, store, api, loadImage, toast, SPRING, spring, faceEl, morphFace, hero, heroes, reduceMotion, loader, sliderButton, showProgress, modal, tell, askYesNo, menuSelect } from "./ui.js";

// Slider layout. "ai" sliders only touch people or background.
const SECTIONS = [
  { title: "Light", items: [
    ["exposure", "Exposure"], ["contrast", "Contrast"],
    ["highlights", "Highlights"], ["shadows", "Shadows"], ["blacks", "Blacks (cuts haze ↔ fades)"] ] },
  { title: "Color", items: [
    ["warmth", "Warmth"], ["tint", "Tint (green ↔ magenta)"],
    ["vibrance", "Vibrance"], ["saturation", "Saturation"] ] },
  { title: "People", ai: true, items: [
    ["p_exposure", "Brightness"], ["p_warmth", "Warmth"] ] },
  { title: "Background", ai: true, items: [
    ["b_exposure", "Brightness"], ["b_warmth", "Warmth"], ["b_saturation", "Saturation"], ["blur", "Lens blur", 0, 100] ] },
  // Look: on top of the sliders above; colour changes go easier on people.
  // [key, label, min, max, shown as 100 − value]
  { title: "Look", items: [
    ["look_less", "Strength", 0, 100, true],
    ["l_bright", "Brightness"], ["l_contrast", "Contrast"], ["l_fade", "Fade (deep ↔ matte)"], ["l_sat", "Color richness"],
    ["g_hue", "Greens: yellow ↔ blue-green"], ["g_sat", "Greens: saturation"], ["g_lum", "Greens: brightness"],
    ["sh_hue", "Shadow tint color", 0, 360], ["sh_amt", "Shadow tint amount", 0, 100],
    ["hi_hue", "Highlight tint color", 0, 360], ["hi_amt", "Highlight tint amount", 0, 100],
    ["vignette", "Vignette (darker ↔ lighter)"], ["grain", "Grain", 0, 100] ] },
];
const KEYS = SECTIONS.flatMap(s => s.items.map(i => i[0]));
// Crop/straighten, same meaning as GEO_KEYS in server.py.
const GEO_KEYS = ["angle", "crop_l", "crop_t", "crop_r", "crop_b"];
const ALL_KEYS = [...KEYS, ...GEO_KEYS, "look"];
// What belongs to one photo and stays put through Reset, Auto, Paste and
// Apply to scene: its crop/straighten and its masks.
const geoOf = s => ({ ...Object.fromEntries(GEO_KEYS.filter(k => s[k]).map(k => [k, s[k]])), ...(s.masks?.length ? { masks: s.masks } : {}) });
const hasEdits = s => ALL_KEYS.some(k => s[k]) || !!(s.masks && s.masks.length);
const withoutGeo = s => Object.fromEntries(Object.entries(s).filter(([k]) => !GEO_KEYS.includes(k)));

const canvas = $("canvas"), ctx = canvas.getContext("2d", { willReadFrequently: true });

let photos = [], edits = {}, list = [], idx = 0;
let masksReady = false;   // the Masks section below has set up its state
let cur = null;         // { name, w, h, src: ImageData, mask: Float32Array|null }
let settings = {};
let clipboard = null;
let showBefore = false, showMask = false, cropMode = false;
let loadToken = 0;

async function ensureLens() {
  const c = cur;
  if (!c || !settings.blur || "lens" in c.sources) return;
  c.sources.lens = null;   // loading
  try {
    const ims = await Promise.all(["lens:keep", "lens:depth", "lens:1", "lens:2", "lens:3", "lens:4"]
      .map(n => loadImage(`/segment/${enc(n)}/${enc(c.name)}`)));
    // The automatic check's limit: the most blur that leaves everyone sharp.
    const info = await fetch(`/segment/${enc("lens:info")}/${enc(c.name)}`).then(r => r.json());
    if (c !== cur) return;
    const px = ims.map(im => {
      const cv = document.createElement("canvas"); cv.width = c.w; cv.height = c.h;
      const cx = cv.getContext("2d", { willReadFrequently: true });
      cx.drawImage(im, 0, 0, c.w, c.h);
      return cx.getImageData(0, 0, c.w, c.h).data;
    });
    c.sources.lens = { keep: px[0], depth: px[1], levels: px.slice(2), cap: info.cap ?? 100 };
    const p = photos.find(q => q.n === c.name); if (p) p.blurcap = info.cap;
  } catch {
    c.sources.lens = false;
    toast("Couldn't blur this photo");
  }
  draw();
}
// Under the Lens blur slider: say when this photo's blur is limited, and
// offer the fine-edges download (only ever on a click).
function blurNote(lens) {
  const row = document.querySelector('[data-key="blur"]');
  if (!row) return;
  fineNote(row);
  let n = row.querySelector(".blur-note");
  const limited = lens && settings.blur > lens.cap;
  if (!limited) { if (n) n.remove(); return; }
  if (!n) { n = document.createElement("div"); n.className = "note blur-note"; row.appendChild(n); }
  n.textContent = lens.cap ? `Limited to ${lens.cap} on this photo, to keep everyone sharp` : "Off on this photo: it would blur someone";
}
let fine = null;   // extras.status().fine, once asked
async function fineNote(row) {
  if (!fine) { fine = { installed: true }; try { fine = (await api("/api/extras")).fine; } catch {} }
  let n = row.querySelector(".fine-note");
  const busy = fine.state === "downloading" || fine.state === "installing";
  const show = settings.blur && fine.can_install && (!fine.installed || busy || fine.state === "done");
  if (!show) { if (n) n.remove(); return; }
  if (!n) { n = document.createElement("div"); n.className = "note fine-note"; row.appendChild(n); }
  if (busy) showProgress(n, `${fine.message} ${Math.round(fine.progress * 100)}%`, fine.progress);
  else if (fine.state === "done") n.textContent = "Fine edges are on";
  else {
    n.innerHTML = `${fine.state === "error" ? esc(fine.message) + ". " : "Finer edges around hair: "}<a href="#" class="fine-get">${fine.state === "error" ? "Try again" : "Download"}</a> (about ${fine.download_mb} MB)`;
    n.querySelector(".fine-get").onclick = async e => {
      e.preventDefault();
      try { await api("/api/extras/install", {}); } catch { return toast("Couldn't start the download"); }
      watchFine(row);
    };
  }
}
async function watchFine(row) {
  try { fine = (await api("/api/extras")).fine; } catch { return; }
  fineNote(row);
  if (fine.state === "downloading" || fine.state === "installing") return setTimeout(() => watchFine(row), 1000);
  if (fine.state !== "done") return;
  if (cur) { delete cur.sources.lens; lastColorKey = ""; draw(); }
  setTimeout(() => { fine.state = "idle"; fineNote(row); }, 4000);
}
const work = document.createElement("canvas"), wctx = work.getContext("2d", { willReadFrequently: true });
let outImage = null, pending = false, lastColorKey = "";

// While a slider is dragged the preview is drawn smaller and scaled up, so it
// keeps up with the hand; letting go draws it at full quality. How much
// smaller depends on how slow a full redraw was: about 20 ms a draft, at most
// a third of the size each way.
let sliderDrag = false, lastFullMs = 50;
const draftFactor = () => Math.min(3, Math.max(2, Math.round(Math.sqrt(lastFullMs / 20))));
document.addEventListener("pointerdown", e => { if (e.target.matches?.('input[type="range"]:not(#zoom)')) sliderDrag = true; }, true);
function endSliderDrag() { if (!sliderDrag) return; sliderDrag = false; draw(); }
document.addEventListener("pointerup", endSliderDrag, true);
document.addEventListener("pointercancel", endSliderDrag, true);
document.addEventListener("change", e => { if (e.target.matches?.('input[type="range"]')) endSliderDrag(); }, true);
// The open photo and everything drawn from it (people outline, mask areas,
// skin detail, lens blur layers), every f-th pixel each way. Kept until
// something new arrives for the photo.
const draftCanvas = document.createElement("canvas");
function draftOf(c, f) {
  const key = f + "|" + !!c.mask + "|" + Object.entries(c.sources).map(([k, v]) => k + (v ? 1 : 0)).join();
  if (c.draft?.key === key) return c.draft;
  const w = Math.ceil(c.w / f), h = Math.ceil(c.h / f), n = w * h, o = Math.floor(f / 2);
  const at = Array.from({ length: n }, (_, i) => { const x = i % w, y = (i - x) / w; return Math.min(c.h - 1, y * f + o) * c.w + Math.min(c.w - 1, x * f + o); });
  const pick = (a, ch) => { if (!a) return a; const b = new a.constructor(n * ch); for (let i = 0; i < n; i++) for (let k = 0; k < ch; k++) b[i * ch + k] = a[at[i] * ch + k]; return b; };
  const src = new ImageData(w, h); src.data.set(pick(c.src.data, 4));
  const sources = {};
  for (const [k, v] of Object.entries(c.sources)) {
    if (k === "lens") sources.lens = v && { keep: pick(v.keep, 4), depth: pick(v.depth, 4), levels: v.levels.map(l => pick(l, 4)), cap: v.cap };
    else sources[k] = v && pick(v, v.length === c.w * c.h * 3 ? 3 : 1);
  }
  c.draft = { key, w, h, src, mask: pick(c.mask, 1), sources, center: c.center, out: new ImageData(w, h) };
  return c.draft;
}
// Background drawing (render-worker.js): each redraw is cut into bands of rows
// shared by up to four threads, with the same render.js, so the page and its
// sliders never wait for the colour work. Only the newest settings are drawn:
// a redraw asked for while one is under way waits, then uses the latest. If
// the threads can't start, draw() does the work here as before.
const bg = { workers: [], ready: 0, failed: false, job: null, next: null, n: 0 };
try {
  const count = Math.max(1, Math.min(4, (navigator.hardwareConcurrency || 4) - 2));
  for (let k = 0; k < count; k++) {
    const w = new Worker(new URL("./render-worker.js", import.meta.url), { type: "module" });
    w.sent = {};
    w.onmessage = e => bgMessage(w, e.data);
    w.onerror = () => { bg.failed = true; };
    bg.workers.push(w);
  }
} catch { bg.failed = true; }
const bgReady = () => !bg.failed && bg.workers.length && bg.ready === bg.workers.length;
function bgPhoto(w, j) {
  if (w.sent[j.slot] === j.id) return;
  const c = j.c;
  w.postMessage({ type: "photo", slot: j.slot, id: j.id, photo: { w: c.w, h: c.h, src: c.src.data, mask: c.mask || null, sources: c.sources } });
  w.sent[j.slot] = j.id;
  if (j.slot === "full") w.sent.draft = null;
}
function bgBand(w) {
  const j = bg.job, band = j?.queue.shift();
  if (!band) return;
  bgPhoto(w, j);
  w.postMessage({ type: "render", slot: j.slot, id: j.id, job: j.n, settings: j.settings, ovl: j.ovl, center: j.center, amt: j.amt, y0: band[0], y1: band[1] });
}
function bgRender(j) {
  if (bg.job) { bg.next = j; return; }
  const step = Math.ceil(j.c.h / (bg.workers.length * 3));
  j.queue = [];
  for (let y = 0; y < j.c.h; y += step) j.queue.push([y, Math.min(j.c.h, y + step)]);
  j.left = j.queue.length; j.n = ++bg.n; j.t0 = performance.now();
  bg.job = j;
  for (const w of bg.workers) bgBand(w);
}
function bgMessage(w, m) {
  if (m.type === "ready") { bg.ready++; return; }
  const j = bg.job;
  if (!j || m.job !== j.n) return;
  if (m.missing) { w.sent = {}; j.queue.unshift([m.y0, m.y1]); bgBand(w); return; }
  j.out.data.set(m.px, m.y0 * j.c.w * 4);
  bgBand(w);
  if (--j.left) return;
  bg.job = null;
  j.done(performance.now() - j.t0);
  if (bg.next) { const n = bg.next; bg.next = null; bgRender(n); }
}

function draw() {
  if (pending) return;
  pending = true;
  requestAnimationFrame(drawNow);
}
// draw() without waiting for the next frame (a page transition holds frames
// back until it has a picture of the new page).
function drawNow() {
  pending = false;
  if (!cur) return;
  if (showBefore) { wctx.putImageData(cur.src, 0, 0); lastColorKey = ""; paint(true); return; }
  const shown = settings;
  // Only redo the colour work when a colour setting changed (not when cropping).
  const ovl = overlayMask();
  const f = sliderDrag ? draftFactor() : 1;
  const key = f + JSON.stringify(withoutGeo(shown)) + showMask + !!cur.mask + JSON.stringify(ovl) + Object.keys(cur.sources || {}).filter(k => cur.sources[k]).join();
  if (key !== lastColorKey) {
    const t0 = performance.now(), photo = cur;
    if (settings.blur) ensureLens();
    const c = f > 1 ? draftOf(cur, f) : cur, out = f > 1 ? c.out : outImage;
    // Capped at the photo's limit, same as export_one() in server.py.
    const lens = c.sources.lens, amt = settings.blur && lens && c.mask ? Math.min(settings.blur, lens.cap) / 100 : 0;
    blurNote(cur.sources.lens);
    const finish = ms => {
      if (cur !== photo) return;
      if (showMask && c.mask) {
        const o = out.data;
        for (let i = 0; i < c.mask.length; i++) {
          const m = c.mask[i] * 0.55, j = i * 4;
          o[j] = o[j] * (1 - m) + 230 * m; o[j + 1] *= (1 - m); o[j + 2] *= (1 - m);
        }
      }
      if (f > 1) {   // the draft, scaled up to fill the preview
        if (draftCanvas.width !== c.w || draftCanvas.height !== c.h) { draftCanvas.width = c.w; draftCanvas.height = c.h; }
        draftCanvas.getContext("2d").putImageData(out, 0, 0);
        wctx.imageSmoothingEnabled = true; wctx.imageSmoothingQuality = "medium";
        wctx.drawImage(draftCanvas, 0, 0, cur.w, cur.h);
      } else {
        wctx.putImageData(outImage, 0, 0);
        lastFullMs = ms;
      }
      paint(false);
    };
    if (bgReady()) {
      const id = f > 1 ? `${cur.name}|${c.key}` : `${cur.name}|${!!cur.mask}|${Object.entries(cur.sources).map(([k, v]) => k + (v ? 1 : 0)).join()}`;
      bgRender({ c, slot: f > 1 ? "draft" : "full", id, settings: shown, ovl, center: cur.center, amt, out, done: finish });
    } else {
      renderPixels(amt ? lensImage(c, amt) : c.src, c.mask, shown, out, cur.center, { ...c.sources, people: c.mask }, ovl);
      finish(performance.now() - t0);
    }
    lastColorKey = key;
  }
  paint(false);
}

function paint(before) {
  const w = cur.w, h = cur.h, g = geo(settings);
  const full = cropMode || before;
  const cw = full ? w : Math.max(1, Math.round(w * (1 - g.l - g.r)));
  const ch = full ? h : Math.max(1, Math.round(h * (1 - g.t - g.b)));
  if (canvas.width !== cw) canvas.width = cw;
  if (canvas.height !== ch) canvas.height = ch;
  ctx.setTransform(1, 0, 0, 1, 0, 0);
  ctx.clearRect(0, 0, cw, ch);
  ctx.imageSmoothingQuality = "high";
  if (!full) ctx.translate(-g.l * w, -g.t * h);
  if (g.deg && !before) {
    const k = fillScale(w, h, g.deg);
    ctx.translate(w / 2, h / 2); ctx.rotate(g.deg * Math.PI / 180); ctx.scale(k, k); ctx.translate(-w / 2, -h / 2);
  }
  ctx.drawImage(work, 0, 0);
  ctx.setTransform(1, 0, 0, 1, 0, 0);
  if (cropMode && !before) drawCropBox(g);
  if (!before) drawMaskGuides(g, full);
  if (zoom > 1) applyZoom();
}

function drawCropBox(g) {
  const w = cur.w, h = cur.h;
  const x = g.l * w, y = g.t * h, rw = w * (1 - g.l - g.r), rh = h * (1 - g.t - g.b);
  ctx.fillStyle = "rgba(0,0,0,0.55)";
  ctx.beginPath(); ctx.rect(0, 0, w, h); ctx.rect(x, y, rw, rh); ctx.fill("evenodd");
  ctx.strokeStyle = "rgba(255,255,255,0.45)"; ctx.lineWidth = Math.max(1, w / 1200);
  ctx.beginPath();
  for (const f of [1 / 3, 2 / 3]) { ctx.moveTo(x + rw * f, y); ctx.lineTo(x + rw * f, y + rh); ctx.moveTo(x, y + rh * f); ctx.lineTo(x + rw, y + rh * f); }
  ctx.stroke();
  ctx.strokeStyle = "#fff"; ctx.lineWidth = Math.max(2, w / 500); ctx.strokeRect(x, y, rw, rh);
  const hs = Math.max(10, w / 55);
  ctx.fillStyle = "#fff";
  for (const [cx, cy] of [[x, y], [x + rw, y], [x, y + rh], [x + rw, y + rh]]) ctx.fillRect(cx - hs / 2, cy - hs / 2, hs, hs);
}
window.__editor = { renderPixels, params, geo, fillScale };  // used by the self-check

// ---------------------------------------------------------------- photos
async function loadMask(name, w, h, token) {
  setAI("finding");
  try {
    const im = await loadImage(`/mask/${enc(name)}`);
    if (token !== loadToken) return;
    const c = document.createElement("canvas"); c.width = w; c.height = h;
    const cx = c.getContext("2d"); cx.drawImage(im, 0, 0, w, h);
    const d = cx.getImageData(0, 0, w, h).data;
    const m = new Float32Array(w * h);
    for (let i = 0; i < m.length; i++) {
      // Same firming-up as refine_mask() in server.py.
      const t = Math.min(Math.max((d[i * 4] / 255 - 0.3) / 0.4, 0), 1);
      m[i] = t * t * (3 - 2 * t);
    }
    cur.mask = m; cur.center = lookCenter(m, w, h); lastColorKey = "";
    let any = 0; for (let i = 0; i < m.length; i += 7) any += m[i];
    setAI(any > 0 ? "ready" : "none");
    draw();
  } catch {
    if (token === loadToken) setAI("error");
  }
}

async function open(i) {
  if (!list.length) return;
  idx = (i + list.length) % list.length;
  const p = list[idx], token = ++loadToken;
  store.set("photo", p.n);
  settings = JSON.parse(JSON.stringify(edits[p.n] || {}));
  selMask = settings.masks?.length ? 0 : -1; selPart = 0; stopDrawing();
  loadMaskInfo(p);
  syncSliders();
  resetHistory(); setSaved("ok");
  updateStrip();
  $("name").textContent = p.n.replace(/\.JPG$/i, "");
  const sceneCount = photos.filter(q => q.scene === p.scene).length;
  $("scene-info").textContent = `Scene ${p.scene} · ${plural(sceneCount, "photo")}${p.flag ? " · check eyes" : ""}`;
  $("group").value = p.group || "";
  renderWho();
  showBest(p);
  $("apply-scene").querySelector("span").textContent = `Apply to all ${sceneCount} in this scene`;
  clearTimeout(open.wait);
  open.wait = setTimeout(() => { if (token === loadToken) $("photo-loader").hidden = false; }, 250);
  try {
    const im = await loadImage(`/preview/${enc(p.n)}`).finally(() => { if (token === loadToken) { clearTimeout(open.wait); $("photo-loader").hidden = true; } });
    if (token !== loadToken) return;
    work.width = im.naturalWidth; work.height = im.naturalHeight;
    wctx.drawImage(im, 0, 0);
    cur = { name: p.n, w: work.width, h: work.height, src: wctx.getImageData(0, 0, work.width, work.height), mask: null, sources: {} };
    ensureSources();
    outImage = wctx.createImageData(work.width, work.height);
    lastColorKey = "";
    draw();
    loadMask(p.n, cur.w, cur.h, token);
    // Get the next photo's preview and outline ready in the background.
    const nx = list[(idx + 1) % list.length];
    if (nx) setTimeout(() => { if (token === loadToken) fetch(`/mask/${enc(nx.n)}`).catch(() => {}); }, 400);
  } catch {
    toast("Couldn't load that photo");
  }
}

function setAI(state) {
  const on = state === "ready";
  for (const k of AI_KEYS) {
    const row = document.querySelector(`[data-key="${k}"]`);
    row.classList.toggle("off", !on);
    row.querySelector("input").disabled = !on;
  }
  $("ai-note").textContent = {
    finding: "Finding people with on-device AI…",
    ready: "",
    none: "No people found in this photo.",
    error: "Couldn't find people in this photo.",
  }[state] || "";
  $("show-mask").disabled = !on;
}

// ---------------------------------------------------------------- UI
const SECTION_TAB = { Light: "adjust-secs", Color: "adjust-secs", People: "adjust-secs", Background: "adjust-secs", Look: "adjust-secs" };
function buildSliders() {
  for (const sec of SECTIONS) {
    // The Look sliders fold away when not in use.
    const host = document.createElement(sec.title === "Look" ? "details" : "div");
    host.className = "sec";
    if (sec.title === "Look") host.id = "look-secs";
    $(SECTION_TAB[sec.title]).appendChild(host);
    const h = document.createElement(sec.title === "Look" ? "summary" : "div");
    h.className = "sec-title";
    h.textContent = sec.title === "Look" ? "Fine-tune look" : sec.title;
    if (sec.ai) { const a = document.createElement("span"); a.className = "ai"; a.textContent = "AI"; h.appendChild(a); }
    host.appendChild(h);
    if (sec.title === "People") {
      const note = document.createElement("p"); note.className = "note"; note.id = "ai-note"; host.appendChild(note);
      const lab = document.createElement("label"); lab.className = "switch-row";
      lab.innerHTML = `<span>Show people outline (M)</span><input type="checkbox" class="switch" id="show-mask">`;
      host.appendChild(lab);
    }
    for (const [key, label, min = -100, max = 100, inv = false] of sec.items) {
      const row = document.createElement("div");
      row.className = "row"; row.dataset.key = key;
      if (inv) row.dataset.inv = 1;
      const id = `s-${key}`;
      row.innerHTML = `<label for="${id}"></label><output for="${id}">0</output><input id="${id}" type="range" min="${min}" max="${max}" step="1" value="0">`;
      sliderButton(row, key, inv ? 100 : 0);
      row.querySelector("label").textContent = label;
      const input = row.querySelector("input"), out = row.querySelector("output");
      if (max === 360) input.classList.add("hue");
      // "inv" sliders show 100 − the saved value (Strength 100 = saved 0).
      input.addEventListener("input", () => {
        settings[key] = inv ? 100 - Number(input.value) : Number(input.value); out.textContent = input.value;
        draw(); saveSoon();
      });
      input.addEventListener("dblclick", () => {
        input.value = inv ? 100 : 0; settings[key] = 0; out.textContent = input.value; draw(); saveSoon();
      });
      input.title = "Double-click to reset";
      host.appendChild(row);
    }
  }
  $("show-mask").addEventListener("change", e => { showMask = e.target.checked; draw(); });
}

function syncSliders() {
  for (const k of KEYS) {
    const row = document.querySelector(`[data-key="${k}"]`);
    const v = row.dataset.inv ? 100 - (settings[k] || 0) : settings[k] || 0;
    row.querySelector("input").value = v;
    row.querySelector("output").textContent = v;
  }
  renderMaskUI();
  $("s-angle").value = settings.angle || 0;
  document.querySelector('[data-key="angle"] output').textContent = `${((settings.angle || 0) / 10).toFixed(1)}°`;
}

let saveTimer = null;
function saveSoon(fromHistory) {
  lastLocalEdit = Date.now();
  const name = list[idx].n, snapshot = { ...settings };
  const has = hasEdits(snapshot), had = name in edits;
  if (has) edits[name] = snapshot; else delete edits[name];
  if (has !== had) renderPills();   // the Edited count
  if (!fromHistory) recordHistory();
  updateStrip();
  setSaved("pending");
  clearTimeout(saveTimer);
  saveTimer = setTimeout(() => api("/api/edits", { items: { [name]: has ? snapshot : null } })
    .then(() => setSaved("ok"))
    .catch(() => { setSaved(""); toast("Couldn't save — is Photo Studio still running?"); }), 400);
}

// Undo / redo for the open photo. Quick slider moves are grouped into one step.
let undoStack = [], redoStack = [], committed = "{}", groupStart = null, groupTimer = null;
function resetHistory() { undoStack = []; redoStack = []; committed = JSON.stringify(settings); groupStart = null; clearTimeout(groupTimer); updateHistoryBtns(); }
function commitGroup() {
  clearTimeout(groupTimer);
  if (groupStart !== null) {
    const now = JSON.stringify(settings);
    if (now !== groupStart) { undoStack.push(groupStart); redoStack = []; }
    committed = now; groupStart = null;
  }
  updateHistoryBtns();
}
function recordHistory() {
  if (groupStart === null) groupStart = committed;
  clearTimeout(groupTimer);
  groupTimer = setTimeout(commitGroup, 700);
  updateHistoryBtns(true);
}
function stepHistory(from, to) {
  commitGroup();
  if (!from.length) return;
  to.push(JSON.stringify(settings));
  settings = JSON.parse(from.pop());
  committed = JSON.stringify(settings);
  syncSliders(); draw(); saveSoon(true); updateHistoryBtns();
}
// Undo for a snackbar after a whole-photo change (Reset, Paste, Auto, a look):
// one step back, if that photo is still the open one.
function undoEdit() {
  const n = list[idx]?.n;
  return { run: () => { if (list[idx]?.n === n) stepHistory(undoStack, redoStack); } };
}
function updateHistoryBtns(pending) {
  $("undo").disabled = !(undoStack.length || pending);
  $("redo").disabled = !redoStack.length;
}
function setSaved(state) {
  const b = $("saved");
  b.className = "icon-btn" + (state ? " " + state : "");
  b.title = state === "pending" ? "Saving…" : state === "ok" ? "All changes saved" : "Not saved";
}

const groupNames = () => [...new Set(photos.map(p => p.group).filter(Boolean))].sort();
function filters() {
  // Set-aside photos only show in their own tab.
  const shown = f => ({ ...f, test: p => !p.aside && f.test(p) });
  return [
    ...[
    { id: "best", name: "Best Of", test: p => p.best },
    { id: "sig", name: "✦ Signature", test: p => !!p.sig },
    { id: "all", name: "All photos", test: () => true },
    { id: "edited", name: "Edited", test: p => !!edits[p.n] },
    { id: "flag", name: "Check eyes", test: p => !!p.flag },
    { id: "blurcap", name: "Blur limited", test: p => p.blurcap != null && (edits[p.n]?.blur || 0) > p.blurcap },
    { id: "nogroup", name: "No group yet", test: p => !p.group },
    ...groupNames().map(g => ({ id: "g:" + g, name: `Group: ${g}`, test: p => p.group === g })),
    ].map(shown),
    { id: "aside", name: "Set aside", test: p => !!p.aside },
  ];
}
function buildFilterOptions() {
  const sel = $("filter"), keep = sel.value || store.get("filter", "best");
  sel.innerHTML = "";
  for (const f of filters()) { const o = document.createElement("option"); o.value = f.id; o.textContent = f.name; sel.appendChild(o); }
  sel.value = keep; if (!sel.value) sel.value = "best";
  renderPills();
  const dl = $("group-list"); dl.innerHTML = "";
  const presets = ["Whole family", "Family of four", "Couple", "Parents & kids", "Grandparents", "Kids & candids"];
  for (const g of [...new Set([...presets, ...groupNames()])]) { const o = document.createElement("option"); o.value = g; dl.appendChild(o); }
}

function applyFilter(keepName) {
  const f = filters().find(x => x.id === $("filter").value) || filters()[0];
  const q = $("search").value.trim().toLowerCase();
  list = photos.filter(p => f.test(p) && (!q || p.n.toLowerCase().includes(q) || (p.group || "").toLowerCase().includes(q)));
  renderPills();
  $("count").textContent = `${list.length} photos`;
  renderStrip();
  if (!list.length) { cur = null; ctx.clearRect(0, 0, canvas.width, canvas.height); $("name").textContent = "No photos here yet"; return; }
  const i = list.findIndex(p => p.n === keepName);
  return open(i >= 0 ? i : 0);
}

function renderStrip() {
  const s = $("strip"); s.innerHTML = "";
  list.forEach((p, i) => {
    const b = document.createElement("button");
    b.setAttribute("aria-label", p.n);
    b.innerHTML = `<img loading="lazy" alt="" src="/thumb/${enc(p.n)}">`;
    b.onclick = () => open(i);
    s.appendChild(b);
  });
}
function updateStrip() {
  const kids = $("strip").children;
  for (let i = 0; i < kids.length; i++) {
    const b = kids[i], p = list[i];
    b.setAttribute("aria-current", i === idx);
    let dot = b.querySelector(".dot");
    if (edits[p.n] && !dot) { dot = document.createElement("span"); dot.className = "dot"; b.appendChild(dot); }
    if (!edits[p.n] && dot) dot.remove();
    const ft = b.querySelector(".flag-tag");
    if (p.flag && !ft) { const t = document.createElement("span"); t.className = "flag-tag"; t.textContent = "Eyes?"; b.appendChild(t); }
    if (!p.flag && ft) ft.remove();
    const tag = b.querySelector(".best-tag");
    if (p.best && !tag) {
      const t = document.createElement("span"); t.className = "best-tag"; t.textContent = "★ Best Of"; b.appendChild(t);
    }
    if (!p.best && tag) tag.remove();
    const sg = b.querySelector(".sig-tag");
    if (p.sig && !sg) { const t = document.createElement("span"); t.className = "sig-tag"; t.textContent = "✦"; b.appendChild(t); }
    if (!p.sig && sg) sg.remove();
    const at = b.querySelector(".aside-tag");
    if (p.aside && !at) { const t = document.createElement("span"); t.className = "aside-tag"; t.textContent = "Set aside"; b.appendChild(t); }
    if (!p.aside && at) at.remove();
  }
  kids[idx]?.scrollIntoView({ block: "nearest", inline: "center" });
}

// ---------------------------------------------------------------- actions
function setAll(next) { settings = { ...next }; syncSliders(); draw(); saveSoon(); }

// Reset, paste, Auto and Apply to scene all leave each photo's own crop alone.
$("reset").onclick = () => { setAll(geoOf(settings)); toast("Settings reset", undoEdit()); };
$("copy").onclick = () => { const c = withoutGeo(settings); delete c.masks; clipboard = c; $("paste").disabled = false; toast("Settings copied (not the crop or masks)"); };
$("paste").onclick = () => { if (clipboard) { setAll({ ...clipboard, ...geoOf(settings) }); toast("Settings pasted", undoEdit()); } };
$("apply-scene").onclick = async () => {
  const p = list[idx], scene = photos.filter(q => q.scene === p.scene);
  const items = {};
  const look = withoutGeo(settings);
  delete look.masks;
  for (const q of scene) {
    const next = { ...look, ...geoOf(q.n === p.n ? settings : (edits[q.n] || {})) };
    const has = hasEdits(next);
    items[q.n] = has ? next : null;
    if (has) edits[q.n] = next; else delete edits[q.n];
  }
  try { await api("/api/edits", { items }); toast(`Applied to ${scene.length} photos in this scene`); }
  catch { toast("Couldn't save — is the editor still running?"); }
  updateStrip();
};

// Colour match: the rest of the scene gets this photo's look, with exposure and
// colour fitted to each photo's light (colourmatch.py). Hand-edited photos stay.
$("match-scene").onclick = async () => {
  const p = list[idx], b = $("match-scene");
  if (!p) return;
  b.disabled = true;
  try {
    const r = await api("/api/match", { ref: p.n });
    edits = await api("/api/edits");
    updateStrip();
    const left = r.scene - r.matched.length;
    toast(r.matched.length
      ? `Matched ${plural(r.matched.length, "photo")} to this one${r.hand ? ` · ${r.hand} you edited by hand left alone` : ""}${left > r.hand ? ` · ${left - r.hand} with nobody in common skipped` : ""}`
      : r.hand ? "Nothing to match: you've edited the rest of this scene by hand" : "Nothing to match: no one in common with this photo",
      r.matched.length ? { run: async () => { await api("/api/match/undo", { before: r.before }).catch(() => {}); edits = await api("/api/edits"); updateStrip(); toast("Match undone"); } } : undefined);
  } catch { toast("Couldn't match the scene"); }
  b.disabled = false;
};

$("auto").onclick = () => {
  if (!cur) return;
  const d = cur.src.data, n = d.length / 4, m = cur.mask;
  let sum = 0, r = 0, b = 0, dark = 0, bright = 0, pe = 0, pn = 0, be = 0, bn = 0;
  for (let i = 0; i < n; i += 3) {
    const j = i * 4, y = (0.299 * d[j] + 0.587 * d[j + 1] + 0.114 * d[j + 2]) / 255;
    sum += y; r += d[j]; b += d[j + 2];
    if (y < 0.12) dark++; if (y > 0.97) bright++;
    if (m) { if (m[i] > 0.6) { pe += y; pn++; } else if (m[i] < 0.2) { be += y; bn++; } }
  }
  const cnt = Math.ceil(n / 3), mean = sum / cnt;
  const clamp = (v, lo, hi) => Math.round(Math.min(hi, Math.max(lo, v)));
  const ev = 2.2 * Math.log2(0.5 / Math.max(mean, 0.05));
  const cool = (b - r) / Math.max((b + r) / 2, 1);
  const next = {
    // Bright, sunny photos are usually fine; only darken them a little.
    exposure: clamp(ev / 1.5 * 100, -12, 55),
    shadows: dark / cnt > 0.08 ? 30 : 15,
    highlights: bright / cnt > 0.02 ? -35 : -10,
    contrast: 10,
    warmth: clamp(cool * 300 + 8, 0, 35),
    vibrance: 18,
  };
  if (m && pn > 50 && bn > 50) {
    const gap = be / bn - pe / pn;   // people darker than background?
    if (gap > 0.04) next.p_exposure = clamp(gap * 250, 0, 45);
    next.p_warmth = 10;
  }
  setAll({ ...next, ...geoOf(settings) });
  toast("Auto settings applied — adjust to taste", undoEdit());
};

// Export
async function exportNames(names, label) {
  if (!names.length) { toast("Nothing to export yet"); return; }
  try { await api("/api/export", { names }); toast(`Exporting ${label}…`); pollExport(); }
  catch { toast("Couldn't start the export — is the editor still running?"); }
}
$("export-one").onclick = () => exportNames([list[idx].n], "this photo");
$("export-scene").onclick = () => {
  const p = list[idx]; exportNames(photos.filter(q => q.scene === p.scene && !q.aside).map(q => q.n), `scene ${p.scene}`);
};
$("export-edited").onclick = () => {
  const aside = new Set(photos.filter(p => p.aside).map(p => p.n)), names = Object.keys(edits).filter(n => !aside.has(n)).sort();
  exportNames(names, `${names.length} edited photos`);
};
$("export-best").onclick = () => { const b = photos.filter(p => p.best).map(p => p.n); exportNames(b, `${b.length} Best Of photos`); };

let polling = false;
async function pollExport() {
  if (polling) return;
  polling = true;
  const el = $("export-status");
  try {
    for (;;) {
      const s = await api("/api/export");
      const busy = s.queued > 0 || s.current;
      if (busy) el.textContent = `Exporting ${Math.min(s.done + 1, s.total)} of ${s.total}…`;
      else if (!s.total) { el.textContent = ""; break; }
      else {
        el.textContent = s.errors.length ? `Exported ${s.done - s.errors.length} of ${s.total} — ${s.errors.length} failed` : `Exported ${s.done} to Exports ✓`;
        // Refresh the Exported total and the clients' numbers.
        api("/api/clients").then(setClients).catch(() => {});
        break;
      }
      await new Promise(r => setTimeout(r, 1000));
    }
  } catch { el.textContent = "Lost contact with the editor"; }
  polling = false;
}


// ---------------------------------------------------------------- crop
function setCropMode(on) {
  cropMode = on;
  $("crop-mode").classList.toggle("on", on);
  $("crop-mode").querySelector("span").textContent = on ? "Done" : "Crop";
  canvas.classList.toggle("cropping", on);
  $("tool-crop").classList.toggle("on", on);
  if (on) showTab("crop");
  draw();
}
$("crop-mode").onclick = () => setCropMode(!cropMode);

function cropAspect() {
  // Width / height of the crop box, turned to match the photo; null = free.
  const v = $("crop-aspect").value;
  if (!cur || v === "free") return null;
  if (v === "orig") return cur.w / cur.h;
  const [a, b] = v.split(":").map(Number), r = a / b;
  return cur.w >= cur.h ? Math.max(r, 1 / r) : Math.min(r, 1 / r);
}
function getRect() {
  const g = geo(settings);
  return { x: g.l * cur.w, y: g.t * cur.h, w: cur.w * (1 - g.l - g.r), h: cur.h * (1 - g.t - g.b) };
}
function setRect(r) {
  const W = cur.w, H = cur.h;
  const q = v => Math.max(0, Math.round(v * 1e4));
  settings.crop_l = q(r.x / W); settings.crop_t = q(r.y / H);
  settings.crop_r = q((W - r.x - r.w) / W); settings.crop_b = q((H - r.y - r.h) / H);
  for (const k of ["crop_l", "crop_t", "crop_r", "crop_b"]) if (!settings[k]) delete settings[k];
  draw();
}
// Fit a box of the given shape around a centre point, inside the photo.
function fitRect(cx, cy, w, h) {
  const W = cur.w, H = cur.h;
  if (w > W) { h *= W / w; w = W; }
  if (h > H) { w *= H / h; h = H; }
  return { x: Math.min(Math.max(cx - w / 2, 0), W - w), y: Math.min(Math.max(cy - h / 2, 0), H - h), w, h };
}

$("crop-aspect").onchange = () => {
  if (!cur) return;
  const A = cropAspect(), r = getRect();
  if (A) setRect(fitRect(r.x + r.w / 2, r.y + r.h / 2, r.h * A, r.h));
  saveSoon();
  if (!cropMode) setCropMode(true);
};
$("crop-reset").onclick = () => {
  for (const k of GEO_KEYS) delete settings[k];
  syncSliders(); draw(); saveSoon(); toast("Crop reset");
};
$("crop-auto").onclick = async () => {
  if (!cur) return;
  const name = cur.name, aspect = $("crop-aspect").value === "free" ? "orig" : $("crop-aspect").value;
  try {
    const res = await api(`/api/autocrop/${enc(name)}?aspect=${enc(aspect)}`);
    if (!cur || cur.name !== name) return;
    if (res.error) { toast("No people found to frame"); return; }
    for (const k of ["crop_l", "crop_t", "crop_r", "crop_b"]) { if (res.crop[k]) settings[k] = res.crop[k]; else delete settings[k]; }
    draw(); saveSoon();
    toast(Object.values(res.crop).some(v => v) ? "Cropped to centre the people — drag to adjust" : "Already well framed");
  } catch { toast("Couldn't reach the editor"); }
};

const ang = $("s-angle");
ang.addEventListener("input", () => {
  settings.angle = Number(ang.value); if (!settings.angle) delete settings.angle;
  document.querySelector('[data-key="angle"] output').textContent = `${(ang.value / 10).toFixed(1)}°`;
  draw(); saveSoon();
});
ang.addEventListener("dblclick", () => { ang.value = 0; ang.dispatchEvent(new Event("input")); });

// Drag the crop box (move) or a corner (resize).
let drag = null;
function toImage(e) {
  const b = canvas.getBoundingClientRect();
  return { x: (e.clientX - b.left) * canvas.width / b.width, y: (e.clientY - b.top) * canvas.height / b.height, k: canvas.width / b.width };
}
canvas.addEventListener("pointerdown", e => {
  if (!cropMode || !cur) return;
  const p = toImage(e), r = getRect(), tol = 22 * p.k;
  const corners = { nw: [r.x, r.y], ne: [r.x + r.w, r.y], sw: [r.x, r.y + r.h], se: [r.x + r.w, r.y + r.h] };
  let mode = null;
  for (const [c, [cx, cy]] of Object.entries(corners)) if (Math.abs(p.x - cx) < tol && Math.abs(p.y - cy) < tol) mode = c;
  if (!mode && p.x > r.x && p.x < r.x + r.w && p.y > r.y && p.y < r.y + r.h) mode = "move";
  if (!mode) return;
  drag = { mode, p0: p, r0: r };
  canvas.setPointerCapture(e.pointerId);
  e.preventDefault();
});
canvas.addEventListener("pointermove", e => {
  if (!drag) return;
  const p = toImage(e), r0 = drag.r0, W = cur.w, H = cur.h;
  if (drag.mode === "move") {
    setRect({ ...r0, x: Math.min(Math.max(r0.x + p.x - drag.p0.x, 0), W - r0.w), y: Math.min(Math.max(r0.y + p.y - drag.p0.y, 0), H - r0.h) });
    return;
  }
  // Opposite corner stays put.
  const ax = drag.mode.includes("w") ? r0.x + r0.w : r0.x, ay = drag.mode.includes("n") ? r0.y + r0.h : r0.y;
  const px = Math.min(Math.max(p.x, 0), W), py = Math.min(Math.max(p.y, 0), H);
  let w = Math.max(Math.abs(px - ax), W * 0.08), h = Math.max(Math.abs(py - ay), H * 0.08);
  const A = cropAspect();
  if (A) { if (w / h > A) w = h * A; else h = w / A; }
  const sx = drag.mode.includes("w") ? -1 : 1, sy = drag.mode.includes("n") ? -1 : 1;
  // Keep the box inside the photo.
  const maxW = sx > 0 ? W - ax : ax, maxH = sy > 0 ? H - ay : ay;
  const f = Math.min(1, maxW / w, maxH / h); w *= f; h *= f;
  setRect({ x: sx > 0 ? ax : ax - w, y: sy > 0 ? ay : ay - h, w, h });
});
const endDrag = () => { if (drag) { drag = null; saveSoon(); } };
canvas.addEventListener("pointerup", endDrag);
canvas.addEventListener("pointercancel", endDrag);


// ---------------------------------------------------------------- Best Of
// Header icons drawn from code (the labels change with the photo).
const HEAD_ICON = {
  star: `<svg class="i" viewBox="0 0 24 24" aria-hidden="true"><path d="m12 3 2.7 5.6 6.1.9-4.4 4.3 1 6.1L12 17l-5.4 2.9 1-6.1-4.4-4.3 6.1-.9z"/></svg>`,
  starOn: `<svg class="i on" viewBox="0 0 24 24" aria-hidden="true"><path d="m12 3 2.7 5.6 6.1.9-4.4 4.3 1 6.1L12 17l-5.4 2.9 1-6.1-4.4-4.3 6.1-.9z"/></svg>`,
  caret: `<svg class="i caret" viewBox="0 0 24 24" aria-hidden="true"><path d="m7 10 5 5 5-5"/></svg>`,
  sparkle: `<svg class="i" viewBox="0 0 24 24" aria-hidden="true"><path d="M12 3l1.9 5.1L19 10l-5.1 1.9L12 17l-1.9-5.1L5 10l5.1-1.9zM19 15l.8 2.2L22 18l-2.2.8L19 21l-.8-2.2L16 18l2.2-.8z"/></svg>`,
};
function showBest(p) {
  $("best-tag").hidden = !p.best;
  placeBestTag();
  const b = $("best-btn");
  b.innerHTML = `${p.best ? HEAD_ICON.starOn : HEAD_ICON.star}${p.best ? "Remove from Best Of" : "Add to Best Of"}`;
  b.classList.toggle("on", p.best);
  $("best-status").innerHTML = `${p.best ? HEAD_ICON.starOn : HEAD_ICON.star}<span>${p.best ? "Best Of" : "Not picked"}</span>${HEAD_ICON.caret}`;
  loadReview();
}
async function setBest(p, want) {
  const res = await api("/api/best", { name: p.n, best: want });
  p.best = res.best;
  if (list[idx] === p) {
    showBest(p);
    if (p.best && !reduceMotion()) { const t = $("best-tag"); t.classList.remove("burst"); void t.offsetWidth; t.classList.add("burst"); }
  }
  updateStrip(); renderPills();   // the Best Of count
  return res;
}
$("best-btn").onclick = async () => {
  const p = list[idx]; if (!p) return;
  const b = $("best-btn"); b.disabled = true;
  try {
    const res = await setBest(p, !p.best);
    toast(p.best ? `Added to Best Of (${res.count} photos)`
                 : `Removed from Best Of (${res.count} photos)`,
          { run: () => setBest(p, !p.best).then(r => toast(`Undone (${r.count} in Best Of)`)).catch(() => toast("Couldn't undo that")) });
  } catch { toast("Couldn't change Best Of — is the editor still running?"); }
  b.disabled = false;
};




// ---------------------------------------------------------------- builder-style chrome
function showTab(id) {
  for (const b of document.querySelectorAll(".ptabs button")) b.setAttribute("aria-selected", b.dataset.tab === id);
  for (const t of document.querySelectorAll(".tabbody")) t.hidden = t.id !== `tab-${id}`;
  $("tool-adjust").classList.toggle("on", id === "adjust" || id === "people");
  $("tool-export").classList.toggle("on", id === "export");
  store.set("tab", id);
  if (id === "review") loadReview();
  if (id === "export") loadDeliver();
  if (id !== "masks" && masksReady) stopDrawing();
  if (cur) draw();
}
for (const b of document.querySelectorAll(".ptabs button")) b.onclick = () => showTab(b.dataset.tab);
showTab(store.get("tab", "adjust"));
$("tool-adjust").onclick = () => { if (cropMode) setCropMode(false); showTab("adjust"); };
$("tool-crop").onclick = () => setCropMode(!cropMode);
$("tool-export").onclick = () => showTab("export");
const tb = $("tool-before");
tb.addEventListener("pointerdown", e => { e.preventDefault(); before(true); });
for (const ev of ["pointerup", "pointerleave", "pointercancel"]) tb.addEventListener(ev, () => before(false));
// Back from the editor to the client's folder you came from.
$("back").onclick = () => {
  const f = store.get("folder", "");
  if (homeData.current && f.split("/")[0] !== homeData.current) store.set("folder", `${homeData.current}/Originals`);
  // The photo shrinks back into its tile (its moment's, or its own).
  const name = cur?.name;
  hero(name && $("canvas"), () => showPage("clients"), () => photoTile(name));
};
$("undo").onclick = () => stepHistory(undoStack, redoStack);
$("redo").onclick = () => stepHistory(redoStack, undoStack);
$("revert").onclick = () => { if (!cur) return; setAll(geoOf(settings)); toast("Adjustments reset", undoEdit()); };
$("saved").onclick = () => toast($("saved").title);

// Best Of status menu (like the form's Draft menu)
$("best-status").onclick = e => {
  e.stopPropagation();
  const old = document.querySelector(".menu"); if (old) { old.remove(); return; }
  const p = list[idx]; if (!p) return;
  const m = document.createElement("div"); m.className = "menu"; m.setAttribute("role", "menu");
  const r = $("best-status").getBoundingClientRect();
  m.style.left = `${r.left}px`; m.style.top = `${r.bottom + 6}px`;
  for (const [label, want] of [["★ In Best Of", true], ["☆ Not picked", false]]) {
    const b = document.createElement("button"); b.setAttribute("role", "menuitem");
    b.textContent = (p.best === want && !p.aside ? "✓ " : "   ") + label;
    b.onclick = () => { m.remove(); if (p.aside) { toast("Bring it back first (X)"); return; } if (p.best !== want) $("best-btn").click(); };
    m.appendChild(b);
  }
  const x = document.createElement("button"); x.setAttribute("role", "menuitem");
  x.textContent = p.aside ? "↩ Bring back   (X)" : "⊘ Set aside   (X)";
  x.onclick = () => { m.remove(); toggleAsideHere(); };
  m.appendChild(x);
  document.body.appendChild(m);
};
document.addEventListener("click", () => document.querySelector(".menu")?.remove());

// Zoom and focus mode
let zoom = 1;
function applyZoom() {
  const st = $("stage");
  if (zoom <= 1) {
    st.classList.remove("zoomed");
    canvas.style.width = ""; canvas.style.maxWidth = ""; canvas.style.maxHeight = "";
  } else {
    st.classList.add("zoomed");
    const fit = Math.min((st.clientWidth - 36) / canvas.width, (st.clientHeight - 36) / canvas.height);
    canvas.style.maxWidth = "none"; canvas.style.maxHeight = "none";
    canvas.style.width = `${Math.round(canvas.width * fit * zoom)}px`;
  }
  $("zoom").value = Math.round(zoom * 100);
  $("zoom-val").textContent = `${Math.round(zoom * 100)}%`;
  placeBestTag();
}
// Keep the Best Of chip inside the photo's top-left corner (the visible part when zoomed).
function placeBestTag() {
  const t = $("best-tag"), st = $("stage");
  if (t.hidden || !canvas.width) return;
  const sr = st.getBoundingClientRect(), cr = canvas.getBoundingClientRect();
  t.style.left = `${Math.max(cr.left, sr.left) - sr.left + st.scrollLeft + 14}px`;
  t.style.top = `${Math.max(cr.top, sr.top) - sr.top + st.scrollTop + 14}px`;
}
new ResizeObserver(placeBestTag).observe(canvas);
new ResizeObserver(placeBestTag).observe($("stage"));
$("stage").addEventListener("scroll", placeBestTag, { passive: true });
function setZoom(z) {
  const st = $("stage"), fx = (st.scrollLeft + st.clientWidth / 2) / Math.max(st.scrollWidth, 1), fy = (st.scrollTop + st.clientHeight / 2) / Math.max(st.scrollHeight, 1);
  zoom = Math.min(4, Math.max(1, z));
  applyZoom();
  if (zoom > 1) { st.scrollLeft = fx * st.scrollWidth - st.clientWidth / 2; st.scrollTop = fy * st.scrollHeight - st.clientHeight / 2; }
}
$("zoom").addEventListener("input", e => setZoom(e.target.value / 100));
$("zoom-in").onclick = () => setZoom(zoom + 0.25);
$("zoom-out").onclick = () => setZoom(zoom - 0.25);
$("zoom-val").ondblclick = () => setZoom(1);
window.addEventListener("resize", () => { if (zoom > 1) applyZoom(); });
// Drag to look around when zoomed in (not while cropping).
let pan = null;
$("stage").addEventListener("pointerdown", e => {
  if (zoom <= 1 || cropMode || drawing || picking) return;
  const st = $("stage"); pan = { x: e.clientX, y: e.clientY, l: st.scrollLeft, t: st.scrollTop };
  st.setPointerCapture(e.pointerId); st.style.cursor = "grabbing";
});
$("stage").addEventListener("pointermove", e => {
  if (!pan) return;
  const st = $("stage"); st.scrollLeft = pan.l - (e.clientX - pan.x); st.scrollTop = pan.t - (e.clientY - pan.y);
});
for (const ev of ["pointerup", "pointercancel"]) $("stage").addEventListener(ev, () => { pan = null; $("stage").style.cursor = ""; });
function toggleFocus() { document.body.classList.toggle("focus"); $("focus").classList.toggle("on"); setTimeout(() => { if (zoom > 1) applyZoom(); }, 50); }
$("focus").onclick = toggleFocus;


// ---------------------------------------------------------------- pages
let currentPage = "clients";
function showPage(id) {
  if (id === "folders") id = "clients";
  if (!["clients", "review", "settings"].includes(id)) id = "clients";   // "home" (the old start page) and "guide" (removed) too
  currentPage = id;
  if (id !== "clients") $("nav-back").hidden = true;   // the editor has its own; set again by renderFolder
  for (const sec of document.querySelectorAll(".page")) sec.hidden = sec.id !== `page-${id}`;
  for (const b of document.querySelectorAll(".rail button")) b.setAttribute("aria-current", b.dataset.page === (id === "review" ? "clients" : id) ? "page" : "false");
  placeRailTab();
  store.set("page", id);
  history.replaceState(null, "", `#${id}`);
  document.body.classList.toggle("editing", id === "review");
  if (id !== "review") document.body.classList.remove("focus");
  if (id === "review") draw();
  if (id === "settings") { loadSettings(); loadTaste(); }
  if (id === "clients") return openFolder(store.get("folder", ""));
}
for (const b of document.querySelectorAll(".rail button")) b.onclick = () => showPage(b.dataset.page);
// The open tab's shape slides to the tab you pick (placed without moving at first).
const railTab = document.createElement("span");
railTab.className = "rail-tab still"; railTab.setAttribute("aria-hidden", "true");
document.querySelector(".rail").prepend(railTab);
function placeRailTab() {
  const b = document.querySelector('.rail button[aria-current="page"]');
  if (!b) return;
  railTab.style.transform = `translateY(${b.offsetTop}px)`;
  railTab.style.height = `${b.offsetHeight}px`;
  if (railTab.classList.contains("still")) requestAnimationFrame(() => requestAnimationFrame(() => railTab.classList.remove("still")));
}
addEventListener("resize", () => { railTab.classList.add("still"); placeRailTab(); });
$("refresh").onclick = () => location.reload();
// Appearance: Light → Dark → Match Mac (follows the Mac's light/dark setting).
const THEMES = {
  light: ["Light", `<svg class="i" viewBox="0 0 24 24"><circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/></svg>`],
  dark: ["Dark", `<svg class="i" viewBox="0 0 24 24"><path d="M20 14.5A8 8 0 0 1 9.5 4 8 8 0 1 0 20 14.5z"/></svg>`],
  auto: ["Match Mac", `<svg class="i" viewBox="0 0 24 24"><circle cx="12" cy="12" r="8"/><path d="M12 4a8 8 0 0 1 0 16z" fill="currentColor"/></svg>`],
};
function showTheme() {
  const now = document.documentElement.dataset.theme || "light";
  window.webkit?.messageHandlers?.theme?.postMessage(now);   // the Mac app colours its window and start screen to match
  const order = Object.keys(THEMES), next = order[(order.indexOf(now) + 1) % order.length];
  const b = $("theme-btn");
  b.innerHTML = THEMES[now][1];
  b.title = `Appearance: ${THEMES[now][0]} (click for ${THEMES[next][0]})`;
  b.setAttribute("aria-label", b.title);
  b.onclick = () => { setTheme(next); toast(`Appearance: ${THEMES[next][0]}`); };
  const seg = $("set-theme");   // the same choice on the Settings page
  if (!seg.children.length) for (const [k, [label]] of Object.entries(THEMES)) {
    const s = document.createElement("button"); s.textContent = label; s.dataset.theme = k;
    s.onclick = () => setTheme(k);
    seg.appendChild(s);
  }
  for (const s of seg.children) s.setAttribute("aria-pressed", s.dataset.theme === now);
}
function setTheme(t) {
  document.documentElement.dataset.theme = t;
  try { localStorage.setItem("theme", t); } catch {}
  showTheme();
}
showTheme();
$("search").addEventListener("input", () => {
  if (currentPage === "clients") { if (folder.path) renderFolderPhotos(); else renderFolder(); }
  else if (currentPage === "review" && photos.length) applyFilter(list[idx]?.n);
});
$("search").addEventListener("keydown", e => {
  if (e.key === "Escape") { e.target.value = ""; e.target.dispatchEvent(new Event("input")); e.target.blur(); }
});

// Filter pills (they drive the hidden #filter select).
function renderPills() {
  const host = $("filter-pills"), sel = $("filter");
  if (!host) return;
  host.innerHTML = "";
  const all = filters(), main = all.filter(f => !f.id.startsWith("g:")), groups = all.filter(f => f.id.startsWith("g:"));
  const pick = id => { sel.value = id; sel.dispatchEvent(new Event("change")); };
  for (const f of main) {
    const n = photos.filter(f.test).length;
    // Empty tabs (e.g. Check eyes 0) only take room; keep Best Of / All and whatever is selected.
    if (!n && !["best", "all"].includes(f.id) && sel.value !== f.id) continue;
    const b = document.createElement("button");
    b.setAttribute("aria-pressed", sel.value === f.id);
    b.innerHTML = `<span></span><span class="n">${photos.filter(f.test).length}</span>`;
    b.firstChild.textContent = f.name;
    b.onclick = () => pick(f.id);
    host.appendChild(b);
  }
  if (!groups.length) return;
  // Groups fold into one tab with a menu, so the row stays on one line.
  const active = groups.find(f => f.id === sel.value);
  const g = document.createElement("button");
  g.className = "menu-btn";
  g.setAttribute("aria-pressed", !!active);
  g.setAttribute("aria-haspopup", "menu");
  g.innerHTML = (active ? `<span></span><span class="n">${photos.filter(active.test).length}</span>` : `<span></span>`) + `<span class="caret">▾</span>`;
  g.firstChild.textContent = active ? active.name.replace(/^Group: /, "") : "Groups";
  g.onclick = e => {
    e.stopPropagation();
    const old = document.querySelector(".menu"); if (old) { old.remove(); return; }
    const m = document.createElement("div"); m.className = "menu"; m.setAttribute("role", "menu");
    const r = g.getBoundingClientRect();
    m.style.left = `${r.left}px`; m.style.top = `${r.bottom + 6}px`;
    for (const f of groups) {
      const b = document.createElement("button"); b.setAttribute("role", "menuitem");
      b.textContent = `${sel.value === f.id ? "✓ " : "   "}${f.name.replace(/^Group: /, "")}  (${photos.filter(f.test).length})`;
      b.onclick = () => { m.remove(); pick(f.id); };
      m.appendChild(b);
    }
    document.body.appendChild(m);
  };
  host.appendChild(g);
}

// ---------------------------------------------------------------- home
let homeData = { clients: [], current: null };
// Home: Continue, Needs your attention (only when there is something),
// and one row per client, most urgent first.
const DAY = 864e5;
const today = () => { const d = new Date(); d.setHours(0, 0, 0, 0); return d; };
const daysLeft = due => due ? Math.round((new Date(due + "T00:00:00") - today()) / DAY) : null;
const shortDate = d => new Date(d + "T00:00:00").toLocaleDateString(undefined, { month: "short", day: "numeric" });
function stage(cl) {
  // [what it says, next button label, what the button does]
  if (!cl.count) return ["No photos yet", "Add photos", () => { store.set("folder", `${cl.name}/Originals`); showPage("clients"); }];
  if (!cl.prepared) return [`${cl.count} photos · not prepared`, "Prepare", () => prepareClient(cl.name)];
  if (cl.new_photos) return [`${plural(cl.new_photos, "new photo")} added since Prepare`, `Prepare ${cl.new_photos} new`, () => prepareClient(cl.name)];
  if (cl.stale) return [`${cl.stale} changed since export`, "Re-export", () => openClient(cl.name, true, "best")];
  if (cl.exported < cl.best) return [`Editing · ${cl.exported} of ${cl.best} Best Of exported`, "Review & export", () => openClient(cl.name, true, "best")];
  return [`Ready to deliver · ${cl.exported} exported`, "Mark delivered", () => setMeta(cl.name, { delivered: true })];
}
async function setMeta(name, change) {
  try {
    await api("/api/clients/meta", { name, ...change });
    setClients(await api("/api/clients"));
    if (currentPage === "clients" && !folder.path) renderLibrary();
  } catch { toast("Couldn't save that"); }
}
// The clients list (from /api/clients) that the Clients page and the editor use.
function setClients(c) {
  homeData = c;
}
// Due date: click to change it (a date picker sits over the chip).
function dueChip(cl) {
  const left = daysLeft(cl.due), chip = document.createElement("label");
  chip.className = `due${left < 0 ? " late" : left <= 3 ? " soon" : ""}`;
  chip.title = cl.due_set ? "Due date (click to change)" : `Due ${shortDate(cl.due)}: session date + 2 weeks (click to change)`;
  chip.innerHTML = left < 0 ? `<b class="num">${-left}</b> day${left < -1 ? "s" : ""} late` : left === 0 ? "due today" : left === 1 ? "due tomorrow" : `due in <b class="num">${left}</b> days`;
  const inp = document.createElement("input"); inp.type = "date"; inp.value = cl.due;
  inp.onchange = () => setMeta(cl.name, { due: inp.value });
  chip.appendChild(inp);
  return chip;
}
async function openClient(name, toReview, filter) {
  if (name !== homeData.current) {
    await api("/api/clients/open", { name });
    store.set("photo", "");
  }
  if (filter) store.set("filter", filter);
  if (toReview) store.set("page", "review");
  if (name !== homeData.current || filter || toReview) { location.hash = ""; location.reload(); }
}

// ---------------------------------------------------------------- clients
function showEmpty(html) {
  cur = null;
  canvas.width = 1; canvas.height = 1;
  $("name").textContent = "";
  let el = $("empty-state");
  if (!el) { el = document.createElement("div"); el.id = "empty-state"; el.className = "empty-state"; $("stage").appendChild(el); }
  el.innerHTML = html;
}
function setupClients(c) {
  const sel = $("client"); sel.innerHTML = "";
  for (const cl of c.clients) {
    const o = document.createElement("option"); o.value = cl.name;
    o.textContent = `${cl.name} (${cl.count})`; sel.appendChild(o);
  }
  if (!c.clients.length) { const o = document.createElement("option"); o.textContent = "No clients yet"; o.value = ""; sel.appendChild(o); }
  sel.value = c.current || "";
  sel.onchange = async () => {
    if (!sel.value) return;
    await api("/api/clients/open", { name: sel.value });
    store.set("photo", ""); location.reload();
  };
  $("show-originals").disabled = !c.current;
  $("prepare").disabled = !c.current;
  const info = c.clients.find(x => x.name === c.current);
  $("prepare").innerHTML = `${HEAD_ICON.sparkle}Prepare`;
  // Once a shoot is prepared, the header button steps aside (Prepare again lives in Export › Shoot).
  $("prepare").hidden = !!(info && info.prepared);
  $("prepare-again").disabled = !info || !info.count;
  $("prep-status").textContent = !info ? "" : info.prepared ? `Prepared ${info.prepared_when || ""}` : info.count ? `${info.count} photos, not prepared yet` : "No photos yet";
}

// New client: name and session date make the folder name; due date defaults
// to two weeks after the session.
async function newClient() {
  const preview = document.createElement("div"); preview.className = "preview";
  let dueTouched = false;
  await modal({
    title: "New client",
    text: "Photo Studio makes a folder for this shoot and opens its Originals folder, ready for you to copy the photos in.",
    fields: [{ name: "client", label: "Client or family", placeholder: "Garcia Family", required: true },
             [{ name: "date", label: "Session date", type: "date", value: isoDay(new Date()), required: true },
              { name: "due", label: "Due date", type: "date", value: plusDays(isoDay(new Date()), 14), hint: "Two weeks after the session" }]],
    ok: "Create client",
    extra: preview,
    onInput: (inp, target) => {
      if (target === inp.due) dueTouched = true;
      if (target === inp.date && !dueTouched && inp.date.value) inp.due.value = plusDays(inp.date.value, 14);
      const n = inp.client.value.trim();
      preview.innerHTML = n ? `Folder: <b></b>` : "Folder name appears here.";
      if (n) preview.querySelector("b").textContent = inp.date.value ? `${n} - ${inp.date.value}` : n;
    },
    submit: async v => {
      if (!v.client) return "Please enter a client or family name.";
      const name = v.date ? `${v.client} - ${v.date}` : v.client;
      const r = await fetch("/api/clients/new", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ name }) });
      const j = await r.json().catch(() => ({}));
      if (!r.ok) return j.error || "Couldn't create that client";
      if (v.due && v.date && v.due !== plusDays(v.date, 14)) await api("/api/clients/meta", { name: j.name || name, due: v.due }).catch(() => {});
      store.set("photo", ""); store.set("filter", "all"); store.set("page", "review"); location.hash = ""; location.reload();
    },
  });
}
$("show-originals").onclick = () => api("/api/clients/reveal", {}).catch(() => {});

// ---------------------------------------------------------------- prepare
let prepPolling = false;
async function pollPrepare(justStarted) {
  if (prepPolling) return;
  prepPolling = true;
  const el = $("prep-status"), btn = $("prepare");
  try {
    for (;;) {
      const st = await api("/api/prepare");
      if (st.running) {
        btn.disabled = true;
        showProgress(el, `${st.phase}${st.total ? ` ${st.done} of ${st.total}` : "…"}`, st.total ? st.done / st.total : null);
      } else {
        btn.disabled = false;
        if (justStarted && st.summary) {
          const s = st.summary;
          el.textContent = "";
          await tell("Shoot prepared", `${s.photos} photos in ${s.scenes} scenes, with starting edits on ${s.edited}.` +
                (s.picks != null ? (s.first_picks ? `\n${s.picks} Best Of picks suggested` : `\n${s.picks} Best Of picks added for the ${plural(s.added, "new photo")}; your earlier picks stay`) +
                  (s.flagged ? ` (${s.flagged} to check for closed eyes).` : ".") : "") +
                (s.people ? `\nFound ${s.people} people. Name them on the People tab to fill in groups.` : ""));
          store.set("filter", "best"); store.set("page", "review"); location.reload();
        } else if (justStarted && st.error) {
          el.textContent = `Prepare stopped: ${st.error}`;
        }
        break;
      }
      await new Promise(r => setTimeout(r, 1500));
    }
  } catch { el.textContent = "Lost contact with Photo Studio"; }
  prepPolling = false;
}
$("prepare-again").onclick = () => $("prepare").click();
$("prepare").onclick = async () => {
  try {
    await api("/api/prepare", {});
    pollPrepare(true);
  } catch { toast("Couldn't start Prepare"); }
};

// ---------------------------------------------------------------- folders
const FOLDER_SVG = `<svg class="i" viewBox="0 0 24 24"><path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/></svg>`;
const encPath = p => p.split("/").map(encodeURIComponent).join("/");
let folder = { path: "", folders: [], photos: [] };
// "<client>/@people" and "<client>/@people/p3" are the People pages: not real
// folders, built from who Prepare found in each photo.
const PEOPLE_SVG = `<svg class="i" viewBox="0 0 24 24"><circle cx="9" cy="8" r="3.5"/><path d="M3 20c0-3.5 2.7-6 6-6s6 2.5 6 6M16 4.5a3.5 3.5 0 0 1 0 7M18 14c2 .6 3 2.8 3 6"/></svg>`;
const faceUrl = (client, id, size = 320) => `/face/${id}?client=${encodeURIComponent(client)}&size=${size}`;
const ROLE_LABEL = { parent: "Parent", child: "Child", grandparent: "Grandparent", other: "Other family", ignore: "Not in the family" };
const personLabel = (data, id) => (data.people || []).find(q => q.id === id)?.name || `Person ${id.slice(1)}`;
async function loadClientPeople(client) {
  try { return await api(`/api/people?client=${encodeURIComponent(client)}`); } catch { return { ready: false }; }
}
function peopleFolder(path, client, pid, data) {
  const f = { path, client, virtual: "people", pid, people: data, folders: [], photos: [] };
  if (!data.ready) return f;
  if (pid) {
    f.photos = Object.entries(data.photos).filter(([, ids]) => ids.includes(pid))
      .sort(([a], [b]) => a.localeCompare(b, undefined, { numeric: true }))
      .map(([key]) => ({ name: key, path: `${client}/Originals/${key}`, key, size: 0 }));
  } else {
    f.folders = data.people.map(q => ({
      name: personLabel(data, q.id), path: `${client}/@people/${q.id}`, coverUrl: faceUrl(client, q.id),
      sub: [ROLE_LABEL[q.role], `in ${plural(q.count, "photo")}`].filter(Boolean).join(" · "),
    }));
  }
  return f;
}
// "<client>/@moments" is the Moments page: one tile per burst of frames, its
// cover the Best Of pick (or the sharpest frame). A tile opens it in Review.
const MOMENTS_SVG = `<svg class="i" viewBox="0 0 24 24"><rect x="7" y="7" width="14" height="12" rx="2"/><path d="M4 16V6a2 2 0 0 1 2-2h11"/></svg>`;
async function loadClientMoments(client) {
  try { return await api(`/api/moments?client=${encodeURIComponent(client)}`); } catch { return { ready: false }; }
}
const unpicked = data => data.moments.filter(m => !m.best && m.aside < m.frames).length;
// A moment's name: its group ("Family of four") once people are tagged; before
// that, who's in it from the faces Prepare found ("Mom & Dad", "4 people", "Candid").
function momentName(m, i, ppl) {
  if (m.group) return m.group;
  if (!ppl?.ready) return `Moment ${i + 1}`;
  const skip = new Set(ppl.people.filter(q => q.role === "ignore").map(q => q.id));
  const ids = [...new Set((m.keys || []).flatMap(k => ppl.photos[k] || []))].filter(id => !skip.has(id));
  if (!ids.length) return "Candid";   // no faces to the camera: a toss, a walk away
  const names = ids.map(id => ppl.people.find(q => q.id === id)?.name).filter(Boolean);
  if (names.length === ids.length && ids.length <= 3) return names.length === 1 ? names[0] : `${names.slice(0, -1).join(", ")} & ${names.at(-1)}`;
  return ids.length === 1 ? "Just one person" : plural(ids.length, "person").replace("persons", "people");
}
function momentsFolder(path, client, data, ppl) {
  const f = { path, client, virtual: "moments", moments: data, folders: [], photos: [] };
  if (!data.ready) return f;
  f.folders = data.moments.map((m, i) => ({
    name: momentName(m, i, ppl), cover: `${client}/Originals/${m.cover}`, icon: MOMENTS_SVG,
    path: `${client}/@moments/${i + 1}`, todo: !m.best && m.aside < m.frames,
    sub: [plural(m.frames, "frame"), m.best ? `★ ${m.best} Best Of` : m.aside < m.frames ? "" : "All set aside"].filter(Boolean).join(" · "),
    flag: !m.best && m.aside < m.frames ? "No Best Of yet" : "",
    open: from => editPhoto({ key: m.cover }, "review", from),
  }));
  return f;
}
// Into a folder: the card or tile grows into the folder's page. Back out: the
// page shrinks into the card or tile you came from.
// Originals' contact sheet unfolds instead: its photos fly to the first ones in
// the grid, and the grid's first ones fold back into it.
function goFolder(path, from) {
  const was = folder?.path || "", depth = path ? path.split("/").length : 0;
  const cells = tile => [...(tile?.querySelectorAll(".mosaic img") || [])];
  if (!from && was.startsWith(path ? path + "/" : "") && was !== path) {
    const child = was.split("/").slice(0, depth + 1).join("/");
    const tile = () => document.querySelector(`[data-path="${CSS.escape(child)}"]`);
    if (was === child && /\/Originals$/.test(child)) return heroes(gridShown(9), () => openFolder(path), () => cells(tile()));
    return hero($("drop-card"), () => openFolder(path), tile);
  }
  if (cells(from).length && /\/Originals$/.test(path)) {
    const open = async () => {   // the photos they land on, decoded (but not waiting long)
      await openFolder(path);
      await Promise.race([Promise.all(gridShown(9).map(im => im.decode().catch(() => {}))), new Promise(r => setTimeout(r, 250))]);
    };
    return heroes(cells(from), open, () => gridShown(9));
  }
  return hero(from, () => openFolder(path), () => $("drop-card"));
}
// The first n photo tiles on screen in the folder's grid.
function gridShown(n) {
  const h = innerHeight;
  return [...$("folder-photos").querySelectorAll(":scope > button img")].filter(im => {
    const r = im.getBoundingClientRect();
    return r.bottom > 0 && r.top < h;
  }).slice(0, n);
}
async function openFolder(path) {
  const m = path.match(/^(.+?)\/@people(?:\/(p\d+))?$/), mo = path.match(/^(.+?)\/@moments$/);
  try {
    if (mo) {
      const [data, ppl] = await Promise.all([loadClientMoments(mo[1]), loadClientPeople(mo[1])]);
      folder = momentsFolder(path, mo[1], data, ppl);
    } else if (m) {
      folder = peopleFolder(path, m[1], m[2], await loadClientPeople(m[1]));
    } else {
      folder = await api(`/api/folders?path=${encodeURIComponent(path)}`);
      // Inside a client, People sits next to its real folders.
      const parts = folder.path.split("/");
      if (parts.length === 1 && parts[0]) {
        const [data, mom] = await Promise.all([loadClientPeople(parts[0]), loadClientMoments(parts[0])]);
        if (mom.ready && mom.moments.length) {
          const open = unpicked(mom);
          folder.folders.unshift({ name: "Moments", path: `${parts[0]}/@moments`, icon: MOMENTS_SVG,
                                   cover: `${parts[0]}/Originals/${(mom.moments.find(x => x.best) || mom.moments[0]).cover}`,
                                   sub: `${plural(mom.moments.length, "moment")}${open ? ` · ${open} without a Best Of` : ""}` });
        }
        // Originals and Exports each get a look of their own (one photo each looked the same):
        // Originals is a contact sheet from across the shoot, Exports one finished print.
        const cl = homeData.clients.find(c => c.name === parts[0]);
        for (const f of folder.folders) {
          if (f.name === "Originals" && mom.ready && mom.moments.length >= 9) {
            const n = mom.moments.length, pick = [...Array(9)].map((_, i) => mom.moments[Math.round(i * (n - 1) / 8)].cover);
            f.mosaic = { urls: pick.map(k => `/file-thumb/${encPath(`${parts[0]}/Originals/${k}`)}`), cols: 3 };
          }
          if (f.name === "Exports" && f.cover) {
            f.print = true;
            f.flag = cl?.stale ? `${cl.stale} to re-export` : cl?.best && cl.exported >= cl.best ? "Ready to send" : "";
          }
        }
        if (data.ready && data.people.length) {
          const named = data.people.filter(q => q.name).length;
          const faces = data.people.filter(q => q.role !== "ignore").slice(0, 6).map(q => faceUrl(parts[0], q.id, 240));
          folder.folders.unshift({ name: "People", path: `${parts[0]}/@people`, coverUrl: faceUrl(parts[0], data.people[0].id), mosaic: { urls: faces, cols: 2 },
                                   sub: `${plural(data.people.length, "person").replace("persons", "people")}${named < data.people.length ? ` · ${data.people.length - named} to name` : ""}` });
        }
      }
    }
  } catch {
    if (path) return openFolder("");
    return;
  }
  store.set("folder", folder.path);
  renderFolder();
}
// ---------------------------------------------------------------- client library
// The top of the Clients page: one card per shoot (cover, name, date, where it
// stands, Best Of progress, due date and the next step), filtered by stage.
const LIB_FILTERS = [["all", "All"], ["active", "In progress"], ["ready", "Ready to deliver"], ["delivered", "Delivered"]];
function libState(cl) {
  if (cl.delivered) return "delivered";
  return cl.prepared && !cl.new_photos && !cl.stale && cl.best && cl.exported >= cl.best ? "ready" : "active";
}
// "Garcia Family - 2026-11-02 (test)" → title "Garcia Family", tag "test" (the date is shown on its own).
function splitClientName(name) {
  const m = name.match(/^(.*?)\s*-\s*\d{4}-\d{2}-\d{2}\s*(?:\((.+)\))?\s*$/);
  return m && m[1] ? { title: m[1], tag: m[2] || "" } : { title: name, tag: "" };
}
const longDate = d => new Date(d + "T00:00:00").toLocaleDateString(undefined, { month: "long", day: "numeric", year: "numeric" });
function libPill(cl) {
  // [label, style]
  if (cl.delivered) return ["Delivered", "done"];
  if (!cl.count) return ["No photos yet", "quiet"];
  if (!cl.prepared) return ["Needs Prepare", "todo"];
  if (cl.new_photos) return [`${cl.new_photos} new to prepare`, "todo"];
  if (cl.stale) return ["Re-export", "todo"];
  return libState(cl) === "ready" ? ["Ready to deliver", "ready"] : ["Editing", "work"];
}
function libCard(cl) {
  const card = document.createElement("article");
  card.className = "lib-card";
  const { title, tag } = splitClientName(cl.name);
  const [pill, tone] = libPill(cl);
  card.innerHTML = `<div class="lib-cover"></div>
    <div class="lib-body">
      <div class="lib-top"><span class="pill"></span><span class="spacer"></span></div>
      <h3><button class="lib-title"></button></h3>
      <div class="lib-meta"></div>
      <div class="lib-progress" hidden><div class="bar"><i></i></div><div class="lib-prog-text"></div></div>
      <div class="lib-actions"></div>
    </div>`;
  const cover = card.querySelector(".lib-cover");
  if (cl.cover) {
    const img = document.createElement("img"); img.alt = ""; img.loading = "lazy";
    img.src = `/file-card/${encPath(`${cl.name}/Originals/${cl.cover}`)}`;
    cover.appendChild(img);
  } else cover.innerHTML = MOMENTS_SVG;
  const p = card.querySelector(".pill"); p.textContent = pill; p.dataset.tone = tone;
  if (cl.due && !cl.delivered && cl.prepared) card.querySelector(".lib-top").appendChild(dueChip(cl));
  const t = card.querySelector(".lib-title"); t.textContent = title;
  if (tag) { const s = document.createElement("span"); s.className = "lib-tag"; s.textContent = tag; t.appendChild(s); }
  t.title = cl.name;
  card.querySelector(".lib-meta").textContent = [cl.session && longDate(cl.session), plural(cl.count, "photo")].filter(Boolean).join(" · ");
  // Progress: Best Of photos you've edited by hand, then exported.
  const prog = card.querySelector(".lib-progress"), txt = card.querySelector(".lib-prog-text");
  if (cl.delivered) {
    prog.hidden = false; prog.classList.add("done");
    txt.textContent = `Delivered ${shortDate(cl.delivered)} · ${cl.exported} exported`;
  } else if (cl.prepared && cl.best) {
    prog.hidden = false;
    const ready = libState(cl) === "ready";
    const n = ready ? cl.best : Math.min(cl.best_edited || 0, cl.best);
    prog.querySelector("i").style.width = `${Math.round(100 * n / cl.best)}%`;
    txt.innerHTML = ready ? `All <b class="num">${cl.best}</b> Best Of exported`
      : `<b class="num">${n}</b> of ${cl.best} Best Of edited${cl.exported ? ` · ${cl.exported} exported` : ""}`;
  }
  // The cover is the whole card: status and due date at the top, the name, date
  // and progress at the bottom (over a soft fade on a photo). With a photo there
  // are no buttons; the card opens the client, whose page has Review, Re-export
  // and Mark delivered. Without one (no photos yet) the next step is a button.
  const cap = document.createElement("div"); cap.className = "lib-cap";
  cap.append(card.querySelector("h3"), card.querySelector(".lib-meta"), prog);
  if (!cl.cover) {
    const acts = card.querySelector(".lib-actions"), b = document.createElement("button");
    if (cl.delivered) {
      b.className = "btn"; b.textContent = "Not delivered";
      b.onclick = () => setMeta(cl.name, { delivered: false });
    } else {
      const [, label, fn] = stage(cl);
      b.className = "btn tonal"; b.textContent = label; b.onclick = fn;
    }
    acts.appendChild(b);
    cap.appendChild(acts);
  }
  cover.append(card.querySelector(".lib-top"), cap);
  card.querySelector(".lib-body").remove();
  card.classList.add(cl.cover ? "photo" : "blank");
  // The card opens the client's folders; its buttons and the due date do their own thing.
  card.dataset.path = cl.name;
  card.onclick = e => { if (!e.target.closest("button:not(.lib-title), label")) goFolder(cl.name, card); };
  return card;
}
// Inside a client, under its name: the same stage, due date and progress as its card.
function renderClientStatus(cl) {
  const host = $("client-status");
  host.innerHTML = "";
  const [label, tone] = libPill(cl);
  const p = document.createElement("span"); p.className = "pill"; p.dataset.tone = tone; p.textContent = label;
  host.appendChild(p);
  if (cl.due && !cl.delivered && cl.prepared) host.appendChild(dueChip(cl));
  const t = document.createElement("span"); t.className = "status";
  if (cl.delivered) t.textContent = `Delivered ${shortDate(cl.delivered)}`;
  else if (cl.prepared && cl.best) t.innerHTML = `<b class="num">${Math.min(cl.best_edited || 0, cl.best)}</b> of ${cl.best} Best Of edited · ${cl.exported} exported`;
  host.appendChild(t);
  host.hidden = false;
}
function renderLibrary() {
  const q = $("search").value.trim().toLowerCase();
  const all = homeData.clients.filter(cl => !q || cl.name.toLowerCase().includes(q));
  const count = { all: all.length };
  for (const cl of all) count[libState(cl)] = (count[libState(cl)] || 0) + 1;
  let f = store.get("libFilter", "all");
  if (!LIB_FILTERS.some(([id]) => id === f)) f = "all";
  const fl = $("lib-filters"); fl.innerHTML = "";
  for (const [id, label] of LIB_FILTERS) {
    const b = document.createElement("button"); b.className = "chip";
    b.setAttribute("aria-pressed", id === f);
    b.innerHTML = `<span></span><b>${count[id] || 0}</b>`;
    b.querySelector("span").textContent = label;
    b.onclick = () => { store.set("libFilter", id); renderLibrary(); };
    fl.appendChild(b);
  }
  const order = { active: 0, ready: 1, delivered: 2 };
  const shown = all.filter(cl => f === "all" || libState(cl) === f).sort((a, b) =>
    order[libState(a)] - order[libState(b)]
    || (libState(a) === "delivered" ? b.delivered.localeCompare(a.delivered) : (a.due || "9999").localeCompare(b.due || "9999"))
    || a.name.localeCompare(b.name));
  const grid = $("lib-grid"); grid.innerHTML = "";
  for (const cl of shown) grid.appendChild(libCard(cl));
  if (!shown.length && (q || f !== "all")) {
    grid.innerHTML = `<p class="status lib-empty">${q ? "No clients match your search." : f === "delivered" ? "Nothing delivered yet." : f === "ready" ? "Nothing ready to deliver yet." : "Nothing in progress."}</p>`;
  }
  if (!q && (f === "all" || f === "active")) {
    const add = document.createElement("button"); add.className = "lib-add";
    add.innerHTML = `<span class="plus">＋</span><b>New client</b><span>A name and the session date, then add the photos</span>`;
    add.onclick = newClient;
    grid.appendChild(add);
  }
  $("folders-sub").textContent = plural(homeData.clients.length, "client");
}
function renderFolder() {
  const top = !folder.path;
  $("library").hidden = !top;
  $("folders-grid").hidden = top;
  $("crumbs").hidden = top;
  $("client-status").hidden = true;
  // Inside a client, the back button beside the search goes up one level.
  $("nav-back").hidden = top;
  if (top) { $("clients-title").textContent = "Clients"; renderClientActions(); renderLibrary(); return; }
  // Where you are: the way back above the title (Clients › Garcia Family),
  // and the folder you're in as the title.
  const parts = folder.path.split("/");
  const crumbName = (n, i) => i === 1 ? splitClientName(n).title : n === "@people" ? "People" : n === "@moments" ? "Moments"
    : folder.virtual && i === parts.length && folder.pid ? personLabel(folder.people, folder.pid) : n;
  const crumbs = $("crumbs");
  crumbs.innerHTML = "";
  ["Clients", ...parts].slice(0, -1).forEach((n, i) => {
    const b = document.createElement("button");
    b.textContent = crumbName(n, i);
    b.onclick = () => goFolder(parts.slice(0, i).join("/"));
    crumbs.appendChild(b);
    const sep = document.createElement("span"); sep.className = "sep"; sep.textContent = "›"; crumbs.appendChild(sep);
  });
  const up = parts.slice(0, -1);
  const back = $("nav-back");
  back.title = `Back to ${up.length ? crumbName(up[up.length - 1], up.length) : "Clients"}`;
  back.setAttribute("aria-label", back.title);
  back.onclick = () => goFolder(up.join("/"));
  const h = $("clients-title");
  h.textContent = crumbName(parts[parts.length - 1], parts.length);
  const cl = parts.length === 1 && homeData.clients.find(c => c.name === parts[0]);
  if (cl) {
    const tag = splitClientName(cl.name).tag;
    if (tag) { const s = document.createElement("span"); s.className = "lib-tag"; s.textContent = tag; h.appendChild(s); }
    renderClientStatus(cl);
  }
  renderCoverage(cl);
  const subs = $("folder-subs");
  subs.innerHTML = "";
  const q = $("search").value.trim().toLowerCase();
  for (const f of folder.folders) {
    if (!folder.path && q && !f.name.toLowerCase().includes(q)) continue;
    const b = document.createElement("button");
    const icon = f.icon || (f.coverUrl ? PEOPLE_SVG : FOLDER_SVG);
    if (f.todo) b.classList.add("todo");
    b.innerHTML = `<div class="cover"></div><div class="info">${icon}<div><div class="t"></div><div class="s"></div></div></div>`;
    b.querySelector(".cover").innerHTML = f.cover || f.coverUrl ? `<img alt="" loading="lazy">` : FOLDER_SVG;
    if (f.cover || f.coverUrl) { b.querySelector("img").src = f.coverUrl || `/file-thumb/${encPath(f.cover)}`; b.classList.add("photo"); }
    // A grid of photos in place of one: People's faces (one face blown up looked soft),
    // Originals' contact sheet.
    if (f.mosaic && f.mosaic.urls.length > 1) {
      const { urls, cols } = f.mosaic, g = document.createElement("div"); g.className = "mosaic";
      g.style.gridTemplateColumns = `repeat(${cols}, 1fr)`;
      g.style.gridTemplateRows = `repeat(${Math.ceil(urls.length / cols)}, 1fr)`;
      for (const u of urls) { const c = document.createElement("div"); c.innerHTML = `<img alt="" loading="lazy">`; c.firstChild.src = u; g.appendChild(c); }
      b.querySelector(".cover").replaceChildren(g);
    }
    if (f.print) b.classList.add("print");
    if (f.flag) { const fl = document.createElement("span"); fl.className = "flag"; fl.textContent = f.flag; b.querySelector(".cover").appendChild(fl); }
    b.querySelector(".t").textContent = f.name;
    // At the top level these are clients: show where each shoot stands.
    const cl = !folder.path && homeData.clients.find(c => c.name === f.name);
    b.querySelector(".s").textContent = f.sub ? f.sub : cl
      ? (!cl.count ? "No photos yet" : !cl.prepared ? `${cl.count} photos · not prepared` : `${cl.count} photos · ${cl.best} Best Of · ${cl.exported} exported`)
      : f.photos ? plural(f.photos, "photo") : "Empty";
    b.dataset.path = f.path;
    b.onclick = () => f.open ? f.open(b.querySelector(".cover img")) : goFolder(f.path, b);
    subs.appendChild(b);
  }
  subs.classList.toggle("moments", folder.virtual === "moments");
  renderClientActions();
  renderPersonBar();
  const bits = [];
  if (cl) bits.push(...[cl.session && longDate(cl.session), plural(cl.count, "photo")].filter(Boolean));
  else if (folder.virtual === "moments") {
    if (folder.moments.ready) bits.push(plural(folder.folders.length, "moment"));
    const open = folder.moments.ready ? unpicked(folder.moments) : 0;
    if (open) bits.push(`${open} without a Best Of`);
  }
  else if (folder.virtual && !folder.pid) bits.push(plural(folder.folders.length, "person").replace("persons", "people"));
  else if (folder.folders.length) bits.push(plural(folder.folders.length, "folder"));
  if (folder.photos.length && !cl) bits.push(plural(folder.photos.length, "photo"));
  $("folders-sub").textContent = bits.join(" · ");
  renderFolderPhotos();
}
// Coverage (inside a client, once there are Best Of picks): who or what is
// missing from Best Of. A person opens their page; nothing missing is one quiet line.
async function renderCoverage(cl) {
  const host = $("coverage"), path = folder.path;
  host.hidden = true;
  if (!cl || !cl.best) return;
  let c;
  try { c = await api(`/api/coverage?client=${encodeURIComponent(cl.name)}`); } catch { return; }
  if (folder.path !== path || !c.ready) return;
  host.innerHTML = "";
  host.classList.toggle("ok", !c.issues.length);
  if (!c.issues.length) {
    host.textContent = `✓ Everyone is in Best Of${c.people ? ` (${plural(c.people, "person").replace("persons", "people")})` : ""}`;
  } else {
    const h = document.createElement("b"); h.textContent = "Before you deliver"; host.appendChild(h);
    for (const i of c.issues) {
      const row = document.createElement(i.pid ? "button" : "span");
      row.className = "cov-item"; row.textContent = i.text;
      if (i.pid) { row.title = "Show their photos"; row.onclick = () => goFolder(`${cl.name}/@people/${i.pid}`, row); }
      host.appendChild(row);
    }
  }
  host.hidden = false;
}
// Buttons beside the page title: New client at the top, Review/Prepare inside a client.
function renderClientActions() {
  const host = $("client-actions");
  host.innerHTML = "";
  const add = (label, cls, fn, title) => {
    const b = document.createElement("button"); b.className = `btn ${cls}`; b.textContent = label; b.onclick = fn;
    if (title) b.title = title;
    host.appendChild(b);
  };
  const cl = folder.client && homeData.clients.find(c => c.name === folder.client);
  if (!cl) { add("＋ New client", "primary", newClient); return; }
  if (folder.photos.length) host.appendChild(gridZoom());
  if (cl.count && !cl.prepared) add("✨ Prepare", "primary", () => prepareClient(cl.name));
  else if (cl.new_photos) add(`✨ Prepare ${plural(cl.new_photos, "new photo")}`, "primary", () => prepareClient(cl.name), "Starting edits and Best Of picks for the photos added since the last Prepare; your picks stay");
  if (cl.best) add(`Review Best Of (${cl.best})`, cl.prepared && !cl.new_photos ? "primary" : "", () => openClient(cl.name, true, "best"));
  if (cl.prepared) add(cl.cleanup ? `🧹 Clean up (${cl.cleanup})` : "🧹 Clean up", "", () => cleanupClient(cl.name), "Near-duplicates, blurry frames and closed eyes to set aside, after a quick review");
  if (cl.count) add(`Review all (${cl.count})`, "", () => openClient(cl.name, true, "all"));
  if (cl.delivered) add("Not delivered", "", () => setMeta(cl.name, { delivered: false }), `Marked delivered ${shortDate(cl.delivered)}`);
  else if (libState(cl) === "ready") add("✓ Mark delivered", "", () => setMeta(cl.name, { delivered: true }), "Only a record; delivery itself stays up to you");
  if (uploadTarget()) add("Add photos…", "", () => $("upload-pick").click(), "Or drag photos onto this page");
  if (!folder.virtual) add("Show in Finder", "", () => api("/api/folders/reveal", { path: folder.path }).catch(() => {}));
}
// Photo grid zoom (folders with photos): − / slider / +, sets how wide the tiles are.
const GRID_ZOOM = { min: 120, max: 420, step: 30, start: 190 };
function setGridZoom(px) {
  px = Math.max(GRID_ZOOM.min, Math.min(GRID_ZOOM.max, Math.round(px)));
  $("folder-photos").style.setProperty("--tile", `${px}px`);
  store.set("gridZoom", px);
  return px;
}
function gridZoom() {
  const box = document.createElement("div"); box.className = "zoom grid-zoom";
  box.innerHTML = `<button title="Smaller photos" aria-label="Smaller photos">−</button>
    <input type="range" min="${GRID_ZOOM.min}" max="${GRID_ZOOM.max}" step="10" aria-label="Photo size">
    <button title="Bigger photos" aria-label="Bigger photos">+</button>`;
  const [out, inp, inn] = [box.children[0], box.children[1], box.children[2]];
  inp.value = setGridZoom(Number(store.get("gridZoom", GRID_ZOOM.start)));
  inp.oninput = () => setGridZoom(Number(inp.value));
  out.onclick = () => { inp.value = setGridZoom(Number(inp.value) - GRID_ZOOM.step); };
  inn.onclick = () => { inp.value = setGridZoom(Number(inp.value) + GRID_ZOOM.step); };
  return box;
}
// Open a client and start Prepare (the page reloads when switching clients,
// so it's started on the server first and the editor shows its progress).
async function prepareClient(name) {
  try {
    await api("/api/clients/open", { name });
    await api("/api/prepare", {});
  } catch { toast("Couldn't start Prepare"); return; }
  store.set("page", "review"); store.set("filter", "all"); store.set("photo", ""); location.hash = ""; location.reload();
}
function renderPersonBar() {
  const bar = $("person-bar");
  bar.hidden = !(folder.virtual && folder.pid);
  if (bar.hidden) return;
  const q = folder.people.people.find(x => x.id === folder.pid) || { name: "", role: "" };
  const slot = $("pb-face"), had = slot.firstChild;
  if (had && had.dataset.pid === `${folder.client}/${folder.pid}`) morphFace(had, q.role);
  else slot.replaceChildren(faceEl(faceUrl(folder.client, folder.pid, 160), q.role, `${folder.client}/${folder.pid}`));
  $("pb-name").value = q.name;
  $("pb-name").placeholder = `Person ${folder.pid.slice(1)}`;
  $("pb-role").replaceChildren(rolePicker(q.role, v => { if ($("pb-face").firstChild) morphFace($("pb-face").firstChild, v); savePersonHere({ role: v }); }));
  $("pb-sub").textContent = "Names and roles fill in group suggestions.";
}
async function savePersonHere(change) {
  try {
    const data = await api("/api/people", { client: folder.client, id: folder.pid, ...change });
    folder = peopleFolder(folder.path, folder.client, folder.pid, data);
    renderFolder();
    if (folder.client === homeData.current) { people = data; renderPeopleList(); renderWho(); }
  } catch { toast("Couldn't save that name"); }
}
$("pb-name").addEventListener("keydown", e => { if (e.key === "Enter") e.target.blur(); e.stopPropagation(); });
$("pb-name").onchange = () => savePersonHere({ name: $("pb-name").value });
// ---------------------------------------------------------------- adding photos
// Drop photos (or a camera card folder) on a client or its Originals folder:
// they're copied in one at a time; names already there are skipped.
function uploadTarget() {
  if (!folder.client || folder.virtual) return null;
  const parts = folder.path.split("/");
  if (parts.length === 1) return `${parts[0]}/Originals`;
  return parts[1] === "Originals" ? folder.path : null;
}
const isPhoto = f => /\.jpe?g$/i.test(f.name) && !f.name.startsWith(".");
async function filesFromDrop(dt) {
  const out = [];
  const walk = async entry => {
    if (!entry || entry.name.startsWith(".")) return;
    if (entry.isFile) out.push(await new Promise((res, rej) => entry.file(res, rej)));
    else if (entry.isDirectory) {
      const reader = entry.createReader();
      for (;;) {   // readEntries hands back the folder in batches
        const batch = await new Promise((res, rej) => reader.readEntries(res, rej));
        if (!batch.length) break;
        for (const e of batch) await walk(e);
      }
    }
  };
  const entries = [...dt.items].map(it => it.webkitGetAsEntry && it.webkitGetAsEntry()).filter(Boolean);
  if (entries.length) for (const e of entries) await walk(e);
  else out.push(...dt.files);
  return out;
}
let uploading = false;
async function addPhotos(files) {
  const target = uploadTarget();
  if (!target) { toast("Open a client (or its Originals folder) to add photos"); return; }
  if (uploading) { toast("Still copying the last photos"); return; }
  const photos = files.filter(isPhoto), others = files.length - photos.length;
  if (!photos.length) { toast(others ? "Only JPEG photos can be added" : "No photos found"); return; }
  uploading = true;
  const bar = $("upload-bar"), text = $("upload-text"), fill = $("upload-fill");
  bar.hidden = false;
  let added = 0, skipped = 0, failed = 0;
  for (let i = 0; i < photos.length; i++) {
    text.textContent = `Copying ${i + 1} of ${photos.length}: ${photos[i].name}`;
    fill.style.width = `${(i / photos.length) * 100}%`;
    try {
      const r = await fetch(`/api/upload?path=${encodeURIComponent(target)}&name=${encodeURIComponent(photos[i].name)}`, { method: "POST", body: photos[i] });
      const j = await r.json().catch(() => ({}));
      if (!r.ok) failed++; else if (j.skipped) skipped++; else added++;
    } catch { failed++; }
  }
  fill.style.width = "100%";
  uploading = false;
  bar.hidden = true;
  const client = target.split("/")[0];
  await openFolder(target);
  try { homeData = await api("/api/clients"); } catch {}
  const bits = [`Added ${plural(added, "photo")} to ${client}.`];
  if (skipped) bits.push(`${plural(skipped, "photo")} ${skipped === 1 ? "was" : "were"} already there.`);
  if (others) bits.push(`${plural(others, "file")} that ${others === 1 ? "isn't a JPEG was" : "aren't JPEGs were"} left out.`);
  if (failed) bits.push(`${plural(failed, "photo")} couldn't be copied.`);
  const cl = homeData.clients?.find(c => c.name === client);
  if (added && cl) {
    const go = await askYesNo("Photos added", bits.join("\n") + `\n\n${cl.prepared ? "Prepare again to add starting edits for the new photos?" : "Prepare the shoot now? It sorts scenes, adds starting edits and suggests Best Of picks."}`, "Prepare now");
    if (go) prepareClient(client);
  } else tell(added ? "Photos added" : "Nothing added", bits.join("\n"));
}
(() => {
  const card = $("drop-card");
  let depth = 0;
  const hasFiles = e => [...(e.dataTransfer?.types || [])].includes("Files");
  const page = $("page-clients");
  page.addEventListener("dragenter", e => {
    if (!hasFiles(e)) return;
    e.preventDefault(); depth++;
    $("drop-where").textContent = uploadTarget() ? `into ${uploadTarget().split("/").slice(0, 2).join(" › ")}` : "Open a client first";
    card.classList.add("dropping");
  });
  page.addEventListener("dragover", e => { if (hasFiles(e)) { e.preventDefault(); e.dataTransfer.dropEffect = uploadTarget() ? "copy" : "none"; } });
  page.addEventListener("dragleave", e => { if (hasFiles(e) && --depth <= 0) { depth = 0; card.classList.remove("dropping"); } });
  page.addEventListener("drop", async e => {
    if (!hasFiles(e)) return;
    e.preventDefault(); depth = 0; card.classList.remove("dropping");
    addPhotos(await filesFromDrop(e.dataTransfer));
  });
  // A photo dropped anywhere else would make the browser leave Photo Studio to show it.
  window.addEventListener("dragover", e => { if (hasFiles(e)) e.preventDefault(); });
  window.addEventListener("drop", e => { if (hasFiles(e) && !page.contains(e.target)) e.preventDefault(); });
  $("upload-pick").onchange = e => { const f = [...e.target.files]; e.target.value = ""; addPhotos(f); };
})();

function shownPhotos() {
  const q = $("search").value.trim().toLowerCase();
  return q ? folder.photos.filter(p => p.name.toLowerCase().includes(q)) : folder.photos;
}
function renderFolderPhotos() {
  const host = $("folder-photos");
  host.innerHTML = "";
  const shown = shownPhotos();
  if (!shown.length) {
    if (folder.virtual === "moments" && !folder.moments.ready) host.innerHTML = `<div class="folder-empty">No photos in this client yet.</div>`;
    else if (folder.virtual === "people" && !folder.people.ready) host.innerHTML = `<div class="folder-empty">Run ✨ Prepare again (Export › Shoot in the editor) to find who's in each photo.</div>`;
    else if (!folder.photos.length && uploadTarget() && !folder.folders.some(f => f.photos)) {   // an empty client or Originals
      host.innerHTML = `<div class="drop-empty"><b>Drag photos here</b>JPEG photos or a whole folder from your camera card. They're copied into Originals; your files stay where they are.<br><button class="btn primary">Choose photos…</button></div>`;
      host.querySelector("button").onclick = () => $("upload-pick").click();
    }
    else if (!folder.folders.length) host.innerHTML = `<div class="folder-empty">${folder.photos.length ? "No photos match your search." : "This folder is empty."}</div>`;
    return;
  }
  shown.forEach((p, i) => {
    const b = document.createElement("button");
    b.innerHTML = `<img alt="" loading="${i < 24 ? "eager" : "lazy"}"><span></span>`;   // the first ones in at once (they're what the contact sheet unfolds into)
    b.querySelector("img").src = `/file-thumb/${encPath(p.path)}`;
    b.querySelector("span").textContent = p.name;
    b.title = p.name;
    b.onclick = () => p.key ? editPhoto(p, undefined, b.querySelector("img")) : showLightbox(i, b.querySelector("img"));
    host.appendChild(b);
  });
}
let lbIndex = -1;
function showLightbox(i, from) {
  const shown = shownPhotos();
  if (i < 0 || i >= shown.length) return;
  if (from && $("lightbox").hidden) {   // grow out of the thumbnail
    $("lightbox").classList.add("hero-in");
    return hero(from, async () => { showLightbox(i); await $("lb-img").decode().catch(() => {}); }, () => $("lb-img"))
      .finally(() => $("lightbox").classList.remove("hero-in"));
  }
  lbIndex = i;
  const p = shown[i], img = $("lb-img"), full = `/file-view/${encPath(p.path)}`;
  // The thumbnail is already loaded: show it at once, then the full photo when it's ready.
  img.src = `/file-thumb/${encPath(p.path)}`;
  const big = new Image(); big.src = full;
  big.decode().then(() => { if (lbIndex === i) img.src = full; }).catch(() => { if (lbIndex === i) img.src = full; });
  $("lb-name").textContent = p.name;
  $("lb-pos").textContent = `${i + 1} of ${shown.length}${p.size ? ` · ${(p.size / 1048576).toFixed(1)} MB` : ""}`;
  $("lb-edit").hidden = !p.key;
  $("lb-prev").hidden = i === 0;
  $("lb-next").hidden = i === shown.length - 1;
  $("lightbox").hidden = false;
}
function closeLightbox(shrink) {
  if ($("lightbox").hidden) return;
  lbGesture.stop();
  const thumb = shrink && $("folder-photos").children[lbIndex]?.querySelector("img");
  const hide = () => { $("lightbox").hidden = true; lbIndex = -1; lbGesture.reset(); };
  if (thumb) hero($("lb-img"), hide, () => thumb); else hide();
}
$("lb-close").onclick = () => closeLightbox(true);
$("lb-prev").onclick = () => lbGesture.step(-1);
$("lb-next").onclick = () => lbGesture.step(1);
$("lightbox").addEventListener("click", e => { if (e.target.classList.contains("lb-img")) closeLightbox(true); });

// Viewer gestures (M3 Expressive physics): drag, or swipe with two fingers,
// sideways for the next photo; pull down to close. Let go part-way and it
// springs back; a flick keeps its speed. The first and last photo resist.
const lbGesture = (() => {
  const box = $("lightbox"), img = $("lb-img");
  img.draggable = false;
  let drag = null, stopAnim = () => {}, wheelEnd = 0, wheelQuietUntil = 0;
  const set = (x, y) => {
    const pull = Math.max(0, y);
    img.style.transform = x || pull ? `translate(${x}px, ${pull}px) scale(${1 - Math.min(pull, 600) / 2400})` : "";
    box.style.setProperty("--lb-dim", String(1 - Math.min(pull, 500) / 650));
  };
  const reset = () => { img.style.transform = ""; box.style.removeProperty("--lb-dim"); };
  const animate = opts => { stopAnim(); stopAnim = spring(opts); };
  function begin(axis) { stopAnim(); drag = { dx: 0, dy: 0, shown: 0, axis, pts: [[performance.now(), 0, 0]] }; }
  function move(dx, dy) {
    if (!drag) return;
    if (!drag.axis && Math.hypot(dx, dy) > 8) drag.axis = Math.abs(dx) > Math.abs(dy) ? "x" : "y";
    drag.dx = dx; drag.dy = dy;
    const now = performance.now();
    drag.pts.push([now, dx, dy]);
    while (drag.pts.length > 2 && now - drag.pts[0][0] > 90) drag.pts.shift();
    const last = lbIndex === shownPhotos().length - 1, atEdge = (dx > 0 && lbIndex === 0) || (dx < 0 && last);
    if (drag.axis === "x") { drag.shown = atEdge ? dx / 3 : dx; set(drag.shown, 0); }
    else if (drag.axis === "y") set(0, dy);
  }
  function step(dir, velocity = 0, from = 0) {
    const next = lbIndex + dir, w = box.clientWidth;
    if (next < 0 || next >= shownPhotos().length) return animate({ from, to: 0, velocity, ...SPRING.fast, onUpdate: x => set(x, 0) });
    animate({ from, to: -dir * w * .6, velocity, ...SPRING.still, precision: 4, onUpdate: x => set(x, 0), onDone: () => {
      showLightbox(next);
      animate({ from: dir * w * .3, to: 0, velocity: velocity * .4, ...SPRING.default, onUpdate: x => set(x, 0) });
    } });
  }
  function end() {
    if (!drag) return;
    const d = drag; drag = null;
    const [t0, x0, y0] = d.pts[0], [t1, x1, y1] = d.pts[d.pts.length - 1], dt = Math.max(16, t1 - t0) / 1000;
    const vx = (x1 - x0) / dt, vy = (y1 - y0) / dt, w = box.clientWidth, h = box.clientHeight;
    if (d.axis === "x") {
      const dir = d.dx < -w * .18 || vx < -600 ? 1 : d.dx > w * .18 || vx > 600 ? -1 : 0;
      if (dir) step(dir, vx, d.shown);
      else animate({ from: d.shown, to: 0, velocity: vx, ...SPRING.fast, onUpdate: x => set(x, 0) });
    } else if (d.axis === "y") {
      if (d.dy > h * .15 || vy > 700) animate({ from: d.dy, to: h, velocity: Math.max(vy, 1200), ...SPRING.still, precision: 8, onUpdate: y => set(0, y), onDone: () => closeLightbox() });
      else animate({ from: Math.max(0, d.dy), to: 0, velocity: vy, ...SPRING.fast, onUpdate: y => set(0, y) });
    }
  }
  img.addEventListener("pointerdown", e => {
    if (e.button) return;
    img.setPointerCapture(e.pointerId);
    const x0 = e.clientX, y0 = e.clientY;
    begin(null);
    const mv = ev => move(ev.clientX - x0, ev.clientY - y0);
    const up = () => { img.removeEventListener("pointermove", mv); img.removeEventListener("pointerup", up); img.removeEventListener("pointercancel", up); end(); };
    img.addEventListener("pointermove", mv); img.addEventListener("pointerup", up); img.addEventListener("pointercancel", up);
  });
  // Two-finger swipe on a trackpad; the swipe's own momentum is ignored afterwards.
  box.addEventListener("wheel", e => {
    if (Math.abs(e.deltaX) <= Math.abs(e.deltaY)) return;
    e.preventDefault();
    if (performance.now() < wheelQuietUntil) return;
    if (!drag) begin("x");
    move(drag.dx - e.deltaX, 0);
    clearTimeout(wheelEnd);
    wheelEnd = setTimeout(() => { end(); wheelQuietUntil = performance.now() + 450; }, 90);
  }, { passive: false });
  return { step, reset, stop: () => { stopAnim(); drag = null; } };
})();
$("lb-reveal").onclick = () => { const p = shownPhotos()[lbIndex]; if (p) api("/api/folders/reveal", { path: p.path }).catch(() => {}); };
$("lb-edit").onclick = () => { const p = shownPhotos()[lbIndex]; if (p && p.key) editPhoto(p); };
// tab: the panel tab to open on (the Moments page opens Review, with the moment's frames).
// From a tile (from: its <img>), the photo grows out of the tile into the
// editor. The photo is put on the canvas inside the transition, so it lands on
// the real thing; the edits follow as soon as they're worked out (as on any
// photo change). If the preview isn't ready at once (the server makes it the
// first time), the tile's own picture stands in until it is.
async function editPhoto(p, tab, from) {
  store.set("photo", p.key); store.set("filter", "all");
  if (tab) store.set("tab", tab);
  if (folder.client !== homeData.current) {
    try { await api("/api/clients/open", { name: folder.client }); } catch { toast("Couldn't open that client"); return; }
    store.set("page", "review"); location.hash = ""; location.reload(); return;
  }
  closeLightbox();
  const show = async () => {
    if (from) cur = null;   // not the last photo, even for a frame
    $("filter").value = "all"; showPage("review");
    if (tab) showTab(tab);
    const opening = applyFilter(p.key);
    const ready = await Promise.race([opening.then(() => true), new Promise(r => setTimeout(() => r(false), 120))]);
    if (ready) drawNow();
    else if (from?.naturalWidth && !cur) {
      canvas.width = from.naturalWidth; canvas.height = from.naturalHeight;
      ctx.setTransform(1, 0, 0, 1, 0, 0); ctx.drawImage(from, 0, 0);
    }
  };
  return hero(from, show, () => $("canvas"));
}
// The tile a photo is shown by on the Clients page: its moment's, or its own.
function photoTile(name) {
  if (!name) return null;
  if (folder.virtual === "moments") {
    const i = folder.moments?.moments?.findIndex(m => (m.keys || []).includes(name)) ?? -1;
    return i < 0 ? null : document.querySelector(`#folder-subs [data-path="${CSS.escape(`${folder.client}/@moments/${i + 1}`)}"] img`);
  }
  const i = shownPhotos().findIndex(q => q.key === name);
  return i < 0 ? null : $("folder-photos").children[i]?.querySelector("img");
}
document.addEventListener("keydown", e => {
  if ($("lightbox").hidden) return;
  if (e.key === "Escape") closeLightbox(true);
  else if (e.key === "ArrowRight") lbGesture.step(1);
  else if (e.key === "ArrowLeft") lbGesture.step(-1);
  else return;
  e.preventDefault(); e.stopImmediatePropagation();
}, true);

// ---------------------------------------------------------------- masks
// settings.masks: [{name, on, parts: [{type, op, invert, ...}], adj: {...}}],
// same shape as clean_masks() in server.py.
const MASK_COLORS = ["#e0533d", "#3d8be0", "#3dbb6a", "#e0a43d", "#a24de0", "#2fb7b7"];
// [key, label, lowest value]; Smooth skin and Whiten only go one way.
const MASK_ADJ = [["exposure", "Exposure"], ["contrast", "Contrast"], ["highlights", "Highlights"], ["shadows", "Shadows"],
                  ["warmth", "Warmth"], ["tint", "Tint"], ["saturation", "Saturation"],
                  ["smooth", "Smooth skin", 0], ["whiten", "Whiten", 0]];
const FACE_LABEL = { skin: "Face skin", eyes: "Eyes", lips: "Lips", teeth: "Teeth", brows: "Brows" };
const PART_LABEL = { subject: "Subject", people: "Everyone", background: "Background", sky: "Sky", person: "Person",
                     greenery: "Trees & grass", ground: "Ground", water: "Water",
                     linear: "Linear gradient", radial: "Radial gradient", range: "Brightness range", color: "Color range" };
const PART_DEFAULTS = { linear: { x1: 0.5, y1: 0, x2: 0.5, y2: 0.55 }, radial: { cx: 0.5, cy: 0.45, rx: 0.28, ry: 0.36, feather: 50 },
                        range: { lo: 70, hi: 100, soft: 10 }, color: { hue: 95, width: 40 } };
let selMask = -1, selPart = 0, drawing = null, picking = null, maskPersons = [];
masksReady = true;
const masksOf = () => settings.masks || (settings.masks = []);
const maskPersonName = pid => maskPersons.find(q => q.pid === pid)?.name || "Person";
const partName = pt => pt.type === "person" ? maskPersonName(pt.pid) : pt.type === "face" ? FACE_LABEL[pt.region] : PART_LABEL[pt.type];
const masksTabOpen = () => !$("tab-masks").hidden;
function overlayMask() {
  const mk = settings.masks?.[selMask];
  return mk && masksTabOpen() && $("mask-overlay").checked && !showBefore ? mk : null;
}
function setMaskHint(t) { $("mask-hint").textContent = t || ""; }

async function loadMaskInfo(p) {
  maskPersons = [];
  renderMaskAdd();
  try {
    const r = await api(`/api/maskinfo/${enc(p.n)}`);
    if (list[idx] !== p) return;
    maskPersons = r.persons || [];
  } catch {}
  renderMaskAdd(); renderMaskUI();
}
// Fetch the outlines the masks use (made on first use, about a second each).
async function ensureSources() {
  const c = cur;
  if (!c) return;
  const need = new Set();
  for (const mk of settings.masks || []) {
    if (mk.adj?.smooth) need.add("detail");
    for (const pt of mk.parts) {
      if (pt.type === "subject" || SCENE_PARTS.includes(pt.type)) need.add(pt.type);
      if (pt.type === "person") need.add("person:" + pt.pid);
      if (pt.type === "face") need.add(faceSource(pt));
    }
  }
  for (const n of need) {
    if (n in c.sources) continue;
    c.sources[n] = null;   // loading
    setMaskHint(SCENE_PARTS.includes(n) ? `Finding ${PART_LABEL[n].toLowerCase()}…` : n.startsWith("face:") ? "Finding faces…" : n === "detail" ? "Getting skin detail…" : "Finding outlines…");
    try {
      const im = await loadImage(`/segment/${enc(n)}/${enc(c.name)}`);
      if (c !== cur) return;
      const cv = document.createElement("canvas"); cv.width = c.w; cv.height = c.h;
      const cx = cv.getContext("2d", { willReadFrequently: true });
      cx.drawImage(im, 0, 0, c.w, c.h);
      const d = cx.getImageData(0, 0, c.w, c.h).data;
      let f;
      if (n === "detail") {   // signed, same as export_one() in server.py: 128 = none, 1/510 per step
        f = new Float32Array(c.w * c.h * 3);
        for (let i = 0; i < c.w * c.h; i++) for (let k = 0; k < 3; k++) f[i * 3 + k] = (d[i * 4 + k] - 128) / 510;
      } else {
        f = new Float32Array(c.w * c.h);
        for (let i = 0; i < f.length; i++) f[i] = d[i * 4] / 255;
      }
      c.sources[n] = f;
    } catch {
      c.sources[n] = false;
      toast(SCENE_PARTS.includes(n) ? `No ${PART_LABEL[n].toLowerCase()} found in this photo` : n.startsWith("face:") ? "No faces found for that in this photo" : "Couldn't find that area in this photo");
    }
    setMaskHint("");
    draw();
  }
}

function commitMasks() { untag(); ensureSources(); renderMaskUI(); draw(); saveSoon(); }
function addMask(type, extra = {}, label) {
  const ms = masksOf();
  ms.push({ name: label || PART_LABEL[type], on: true, parts: [{ type, ...(PART_DEFAULTS[type] || {}), ...extra }], adj: {} });
  selMask = ms.length - 1; selPart = 0;
  if (type === "linear" || type === "radial") startDrawing();
  if (type === "color") startPicking();
  commitMasks();
}
function addPart(type, extra = {}) {
  const mk = settings.masks?.[selMask]; if (!mk) return;
  mk.parts.push({ type, op: $("mask-op").value, ...(PART_DEFAULTS[type] || {}), ...extra });
  selPart = mk.parts.length - 1;
  if (type === "linear" || type === "radial") startDrawing();
  if (type === "color") startPicking();
  commitMasks();
}
function areaOptions() {
  return [["subject", "Subject"], ["people", "Everyone"], ["background", "Background"], ["sky", "Sky"],
          ["greenery", "Trees & grass"], ["ground", "Ground"], ["water", "Water"],
          ...maskPersons.map(q => ["person:" + q.pid, q.name]),
          ...Object.entries(FACE_LABEL).map(([r, t]) => ["face:" + r, t]),
          ["linear", "Linear gradient"], ["radial", "Radial gradient"], ["range", "Brightness range"], ["color", "Color range"]];
}
const splitArea = v => v.startsWith("person:") ? ["person", { pid: v.slice(7) }]
  : v.startsWith("face:") ? ["face", { region: v.slice(5) }] : [v, {}];
function renderMaskAdd() {
  const host = $("mask-add");
  host.innerHTML = "";
  const groups = [["Select", ["subject", "people", "background", "sky"]],
                  ["Scene", ["greenery", "ground", "water"]],
                  ["People", maskPersons.map(q => "person:" + q.pid)],
                  ["Portrait", Object.keys(FACE_LABEL).map(r => "face:" + r)],
                  ["Draw", ["linear", "radial"]], ["By brightness or color", ["range", "color"]]];
  const names = Object.fromEntries(areaOptions());
  for (const [g, vals] of groups) {
    if (!vals.length) continue;
    const h = document.createElement("div"); h.className = "grp"; h.textContent = g; host.appendChild(h);
    for (const v of vals) {
      const b = document.createElement("button"); b.textContent = names[v];
      const [type, extra] = splitArea(v);
      b.onclick = () => addMask(type, extra, names[v]);
      host.appendChild(b);
    }
  }
  const sel = $("mask-part-type");
  sel.innerHTML = `<option value="">Add an area…</option>`;
  for (const [v, t] of areaOptions()) { const o = document.createElement("option"); o.value = v; o.textContent = t; sel.appendChild(o); }
}
for (const id of ["mask-op", "mask-part-type", "crop-aspect", "client"]) menuSelect($(id));
$("mask-part-type").onchange = e => { const v = e.target.value; e.target.value = ""; if (v) { const [t, x] = splitArea(v); addPart(t, x); } };

// A mask copied by "Apply masks to whole scene" has mk.from; changing it by
// hand makes it yours, so applying again leaves that photo alone.
function untag(mk = settings.masks?.[selMask]) { if (mk) delete mk.from; }
function sliderRow(label, value, min, max, onInput, hue) {
  const row = document.createElement("div"); row.className = "row";
  row.innerHTML = `<label></label><output>${value}</output><input type="range" min="${min}" max="${max}" step="1" value="${value}">`;
  row.querySelector("label").textContent = label;
  const input = row.querySelector("input"), out = row.querySelector("output");
  if (hue) input.classList.add("hue");
  input.addEventListener("input", () => { out.textContent = input.value; untag(); onInput(Number(input.value)); draw(); saveSoon(); });
  return row;
}
function renderMaskUI() {
  const listEl = $("mask-list"), ms = settings.masks || [];
  if (!listEl) return;
  listEl.innerHTML = ms.length ? "" : `<p class="note">No masks yet. Pick an area below; its own sliders change just that part of the photo.</p>`;
  ms.forEach((mk, i) => {
    const row = document.createElement("div");
    row.className = `mask-row${mk.on === false ? " off" : ""}`;
    row.setAttribute("aria-current", i === selMask);
    row.innerHTML = `<span class="dot"></span><span class="nm"><span></span><small></small></span><button title="Turn on/off"></button><button title="Delete mask">×</button>`;
    row.querySelector(".dot").style.background = MASK_COLORS[i % MASK_COLORS.length];
    row.querySelector(".nm span").textContent = mk.name || "Mask";
    const [onBtn, del] = row.querySelectorAll("button");
    onBtn.textContent = mk.on === false ? "○" : "●";
    onBtn.onclick = e => { e.stopPropagation(); untag(mk); mk.on = mk.on === false; commitMasks(); };
    del.onclick = e => { e.stopPropagation(); if (mk.from) ms.forEach(m => untag(m)); ms.splice(i, 1); selMask = Math.min(selMask, ms.length - 1); if (!ms.length) delete settings.masks; stopDrawing(); commitMasks(); };
    row.onclick = () => { selMask = i; selPart = 0; stopDrawing(); renderMaskUI(); draw(); };
    listEl.appendChild(row);
  });
  renderMaskList();
  const mk = ms[selMask];
  $("mask-edit").hidden = !mk;
  if (!mk) return;
  const nameEl = $("mask-name");
  if (document.activeElement !== nameEl) nameEl.value = mk.name || "";
  const parts = $("mask-parts");
  parts.innerHTML = "";
  mk.parts.forEach((pt, j) => {
    const box = document.createElement("div"); box.className = "mask-part";
    const top = document.createElement("div"); top.className = "top";
    if (j > 0) {
      const op = document.createElement("select");
      for (const [v, t] of [["add", "＋ Add"], ["subtract", "− Subtract"], ["intersect", "∩ Only where"]]) { const o = document.createElement("option"); o.value = v; o.textContent = t; op.appendChild(o); }
      op.value = pt.op || "add"; op.title = "Add this area, take it away, or keep only where both overlap";
      op.onchange = () => { pt.op = op.value; commitMasks(); };
      top.appendChild(op);
    }
    top.append(partName(pt));
    const inv = document.createElement("label");
    inv.innerHTML = `<input type="checkbox"> Invert`;
    inv.querySelector("input").checked = !!pt.invert;
    inv.querySelector("input").onchange = e => { if (e.target.checked) pt.invert = true; else delete pt.invert; commitMasks(); };
    top.appendChild(inv);
    if (mk.parts.length > 1) {
      const x = document.createElement("button"); x.textContent = "×"; x.title = "Remove this area";
      x.onclick = () => { mk.parts.splice(j, 1); selPart = 0; stopDrawing(); commitMasks(); };
      top.appendChild(x);
    }
    box.appendChild(top);
    const btn = (label, fn) => { const b = document.createElement("button"); b.className = "btn"; b.textContent = label; b.onclick = fn; box.appendChild(b); };
    if (pt.type === "linear" || pt.type === "radial") {
      btn(drawing && drawing.m === selMask && drawing.p === j ? "Drag on the photo…" : "Redraw on the photo", () => { selPart = j; startDrawing(); renderMaskUI(); });
      if (pt.type === "radial") box.appendChild(sliderRow("Feather", pt.feather, 1, 100, v => pt.feather = v));
    } else if (pt.type === "face") {
      // Whose face: everyone in the photo, or one named person.
      const row = document.createElement("div"); row.className = "row whose";
      row.innerHTML = `<label>Whose</label><select></select>`;
      const sel = row.querySelector("select");
      for (const [v, t] of [["", "Everyone"], ...maskPersons.map(q => [q.pid, q.name])]) { const o = document.createElement("option"); o.value = v; o.textContent = t; sel.appendChild(o); }
      if (pt.pid && !maskPersons.some(q => q.pid === pt.pid)) { const o = document.createElement("option"); o.value = pt.pid; o.textContent = "Person"; sel.appendChild(o); }
      sel.value = pt.pid || "";
      sel.onchange = () => {
        const old = FACE_LABEL[pt.region], was = pt.pid ? `${maskPersonName(pt.pid)}'s ${old.toLowerCase()}` : old;
        if (sel.value) pt.pid = sel.value; else delete pt.pid;
        // Keep the mask's name in step unless it was renamed by hand.
        if (mk.parts.length === 1 && (mk.name === old || mk.name === was)) mk.name = pt.pid ? `${maskPersonName(pt.pid)}'s ${old.toLowerCase()}` : old;
        commitMasks();
      };
      box.appendChild(row);
    } else if (pt.type === "range") {
      box.appendChild(sliderRow("From (dark)", pt.lo, 0, 100, v => pt.lo = v));
      box.appendChild(sliderRow("To (bright)", pt.hi, 0, 100, v => pt.hi = v));
      box.appendChild(sliderRow("Softness", pt.soft, 1, 50, v => pt.soft = v));
    } else if (pt.type === "color") {
      box.appendChild(sliderRow("Color", pt.hue, 0, 360, v => pt.hue = v, true));
      box.appendChild(sliderRow("Range", pt.width, 5, 90, v => pt.width = v));
      btn(picking && picking.m === selMask && picking.p === j ? "Click a color in the photo…" : "Pick from the photo", () => { selPart = j; startPicking(); renderMaskUI(); });
    }
    parts.appendChild(box);
  });
  const sl = $("mask-sliders");
  sl.innerHTML = "";
  mk.adj = mk.adj || {};
  for (const [k, label, lo = -100] of MASK_ADJ) {
    const row = sliderRow(label, mk.adj[k] || 0, lo, 100, v => { if (v) mk.adj[k] = v; else delete mk.adj[k]; renderMaskList(); if (k === "smooth") ensureSources(); });
    sliderButton(row, k, 0);
    row.querySelector("input").title = "Double-click to reset";
    row.querySelector("input").addEventListener("dblclick", () => { untag(mk); delete mk.adj[k]; renderMaskUI(); draw(); saveSoon(); });
    sl.appendChild(row);
  }
}
// Just the "· N changes" counts, without rebuilding sliders being dragged.
function renderMaskList() {
  const rows = $("mask-list").querySelectorAll(".mask-row small");
  (settings.masks || []).forEach((mk, i) => {
    const n = Object.values(mk.adj || {}).filter(Boolean).length;
    if (rows[i]) rows[i].textContent = n ? `  · ${n} change${n > 1 ? "s" : ""}` : "  · move a slider below";
  });
}
$("mask-name").addEventListener("input", e => {
  const mk = settings.masks?.[selMask]; if (!mk) return;
  mk.name = e.target.value.slice(0, 40);
  untag(mk);
  const nm = $("mask-list").querySelectorAll(".mask-row .nm span")[selMask];
  if (nm) nm.textContent = mk.name || "Mask";
  saveSoon();
});
$("mask-name").addEventListener("keydown", e => { if (e.key === "Enter") e.target.blur(); e.stopPropagation(); });
$("mask-delete").onclick = () => {
  const ms = settings.masks || []; if (selMask < 0) return;
  if (ms[selMask]?.from) ms.forEach(m => untag(m));   // deleting a copy is a choice for this photo
  ms.splice(selMask, 1); selMask = ms.length ? 0 : -1;
  if (!ms.length) delete settings.masks;
  stopDrawing(); commitMasks();
};
$("mask-overlay").onchange = () => draw();

// Apply masks to whole scene: copy this photo's masks to the rest of its
// scene. Only areas found on each photo travel (gradients are placed for
// this framing); one person's masks only go where that person is; photos
// with masks made or changed by hand are skipped. Copies are marked
// (from: this photo) and replaced when you apply again.
const TRAVELS = new Set(["subject", "people", "background", "person", "face", ...SCENE_PARTS, "range", "color"]);
$("mask-scene").onclick = async () => {
  const p = list[idx]; if (!p) return;
  const mine = (settings.masks || []).filter(mk => mk.parts.every(pt => TRAVELS.has(pt.type)));
  if (!mine.length) {
    toast(settings.masks?.length ? "Gradients stay on their own photo; nothing else to copy" : "Add a mask first");
    return;
  }
  const others = photos.filter(q => q.scene === p.scene && q.n !== p.n);
  const items = {};
  let copied = 0, skipped = 0;
  for (const q of others) {
    const cur = edits[q.n] || {};
    if ((cur.masks || []).some(mk => !mk.from)) { skipped++; continue; }
    const here = new Set(((people.faces || {})[q.n] || []).map(f => f[1]).filter(Boolean));
    const masks = mine.filter(mk => mk.parts.every(pt => !pt.pid || here.has(pt.pid)))
                      .map(mk => ({ ...JSON.parse(JSON.stringify(mk)), from: p.n }));
    const next = { ...cur };
    if (masks.length) next.masks = masks; else delete next.masks;
    items[q.n] = hasEdits(next) ? next : null;
    if (masks.length) copied++;
  }
  if (!Object.keys(items).length) { toast(`Every other photo in scene ${p.scene} has its own masks — nothing changed`); return; }
  try {
    await api("/api/edits", { items });
    for (const [k, v] of Object.entries(items)) { if (v) edits[k] = v; else delete edits[k]; }
    updateStrip();
    toast(`Masks copied to ${copied} photo${copied === 1 ? "" : "s"} in scene ${p.scene}` +
          (skipped ? ` · skipped ${skipped} with your own masks` : ""));
  } catch { toast("Couldn't copy the masks"); }
};

// Drawing gradients and picking colours on the photo.
function startDrawing() { picking = null; drawing = { m: selMask, p: selPart }; $("stage").classList.add("drawing"); setMaskHint("Drag on the photo: where you press is full strength; where you let go, it has faded out."); }
function startPicking() { drawing = null; picking = { m: selMask, p: selPart }; $("stage").classList.add("drawing"); setMaskHint("Click a color in the photo."); }
function stopDrawing() { drawing = null; picking = null; $("stage").classList.remove("drawing"); setMaskHint(""); }
// Canvas pixel <-> 0..1 of the uncropped, unrotated photo (inverse of paint()).
function canvasToNorm(e) {
  const p = toImage(e), g = geo(settings), w = cur.w, h = cur.h, full = cropMode;
  let x = p.x + (full ? 0 : g.l * w), y = p.y + (full ? 0 : g.t * h);
  if (g.deg) {
    const k = fillScale(w, h, g.deg), a = -g.deg * Math.PI / 180, dx = x - w / 2, dy = y - h / 2;
    x = (dx * Math.cos(a) - dy * Math.sin(a)) / k + w / 2; y = (dx * Math.sin(a) + dy * Math.cos(a)) / k + h / 2;
  }
  return { x: x / w, y: y / h };
}
function normToCanvas(nx, ny, g, full) {
  const w = cur.w, h = cur.h;
  let x = nx * w, y = ny * h;
  if (g.deg) {
    const k = fillScale(w, h, g.deg), a = g.deg * Math.PI / 180, dx = (x - w / 2) * k, dy = (y - h / 2) * k;
    x = dx * Math.cos(a) - dy * Math.sin(a) + w / 2; y = dx * Math.sin(a) + dy * Math.cos(a) + h / 2;
  }
  return full ? [x, y] : [x - g.l * w, y - g.t * h];
}
function drawMaskGuides(g, full) {
  const mk = settings.masks?.[selMask];
  if (!mk || !masksTabOpen()) return;
  const lw = Math.max(1.5, cur.w / 600);
  ctx.save();
  ctx.lineWidth = lw; ctx.strokeStyle = "#fff"; ctx.shadowColor = "rgba(0,0,0,.6)"; ctx.shadowBlur = 3;
  for (const pt of mk.parts) {
    if (pt.type === "linear") {
      const a = normToCanvas(pt.x1, pt.y1, g, full), b = normToCanvas(pt.x2, pt.y2, g, full);
      const dx = b[0] - a[0], dy = b[1] - a[1], L = Math.hypot(dx, dy) || 1, nx = -dy / L * cur.w, ny = dx / L * cur.w;
      ctx.setLineDash([]);
      ctx.beginPath(); ctx.moveTo(a[0] - nx, a[1] - ny); ctx.lineTo(a[0] + nx, a[1] + ny); ctx.stroke();
      ctx.setLineDash([lw * 5, lw * 4]);
      ctx.beginPath(); ctx.moveTo(b[0] - nx, b[1] - ny); ctx.lineTo(b[0] + nx, b[1] + ny); ctx.stroke();
      ctx.beginPath(); ctx.moveTo(a[0], a[1]); ctx.lineTo(b[0], b[1]); ctx.stroke();
    } else if (pt.type === "radial") {
      for (const [scale, dash] of [[1, true], [Math.max(0.01, 1 - pt.feather / 100), false]]) {
        ctx.setLineDash(dash ? [lw * 5, lw * 4] : []);
        ctx.beginPath();
        for (let t = 0; t <= 64; t++) {
          const an = t / 64 * Math.PI * 2;
          const [x, y] = normToCanvas(pt.cx + Math.cos(an) * pt.rx * scale, pt.cy + Math.sin(an) * pt.ry * scale, g, full);
          if (t) ctx.lineTo(x, y); else ctx.moveTo(x, y);
        }
        ctx.stroke();
      }
    }
  }
  ctx.restore();
}
let drawStart = null;
canvas.addEventListener("pointerdown", e => {
  if (!(drawing || picking) || !cur || cropMode) return;
  e.preventDefault(); e.stopImmediatePropagation();
  const q = canvasToNorm(e), at = drawing || picking, pt = settings.masks?.[at.m]?.parts[at.p];
  if (!pt) { stopDrawing(); return; }
  if (picking) {
    // Sample the shown photo where clicked.
    const px = Math.min(cur.w - 1, Math.max(0, Math.floor(q.x * cur.w))), py = Math.min(cur.h - 1, Math.max(0, Math.floor(q.y * cur.h)));
    const j = (py * cur.w + px) * 4, d = outImage.data;
    const r = d[j] / 255, gg = d[j + 1] / 255, bb = d[j + 2] / 255;
    pt.hue = Math.round((Math.atan2(0.8660254 * (gg - bb), r - (gg + bb) / 2) * 180 / Math.PI + 360) % 360);
    stopDrawing(); commitMasks();
    return;
  }
  drawStart = q;
  canvas.setPointerCapture(e.pointerId);
}, true);
canvas.addEventListener("pointermove", e => {
  if (!drawing || !drawStart) return;
  const q = canvasToNorm(e), pt = settings.masks?.[drawing.m]?.parts[drawing.p];
  if (!pt) return;
  if (pt.type === "linear") { pt.x1 = drawStart.x; pt.y1 = drawStart.y; pt.x2 = q.x; pt.y2 = q.y; }
  else {
    let rx = Math.abs(q.x - drawStart.x), ry = Math.abs(q.y - drawStart.y);
    if (ry < 0.02) ry = rx * cur.w / cur.h;
    if (rx < 0.02) rx = ry * cur.h / cur.w;
    pt.cx = drawStart.x; pt.cy = drawStart.y; pt.rx = Math.max(rx, 0.02); pt.ry = Math.max(ry, 0.02);
  }
  draw();
});
canvas.addEventListener("pointerup", () => {
  if (!drawing || !drawStart) return;
  drawStart = null; stopDrawing(); commitMasks();
});

// ---------------------------------------------------------------- live updates
// The server sends events (/api/events) when Prepare or an export moves on,
// when photos are added to a client's Originals (Finder, another tab), and
// when a client's settings files change outside this page (another tab, or
// studio_cli.py). Each refreshes just what it touches.
let lastLocalEdit = 0;
const LOCAL_GRACE = 5000;   // our own saves come back as events too: ignore those
function listenLive() {
  if (!window.EventSource) return;
  const es = new EventSource("/api/events");
  // A tab in the background can miss messages: check what changed when it
  // comes back into view, gets focus, or reconnects.
  es.addEventListener("open", checkVersion);
  document.addEventListener("visibilitychange", () => { if (document.visibilityState === "visible") checkVersion(); });
  window.addEventListener("focus", checkVersion);
  const soon = {};
  const later = (key, fn, ms = 300) => { clearTimeout(soon[key]); soon[key] = setTimeout(fn, ms); };
  const on = (kind, fn) => es.addEventListener(kind, e => { try { fn(JSON.parse(e.data || "{}")); } catch {} });
  on("prepare", d => { pollPrepare(); if (d.finished) later("clients", refreshClients); });
  on("code", d => liveCode(d));
  on("deliver", d => { if (d.client === homeData.current) pollDeliver(); });
  on("cleanup", d => { if (cu.open && d.client === homeData.current) cuProgress(); if (d.finished) later("clients", refreshClients); });
  on("export", () => pollExport());
  on("clients", () => later("clients", refreshClients));
  on("exports", () => later("clients", refreshClients));
  on("photos", d => {
    later("clients", refreshClients);
    if (d.client === homeData.current) later("photos", refreshPhotos);
  });
  on("studio", d => {
    later("clients", refreshClients, 600);
    if (d.client !== homeData.current) return;
    if (d.files.includes("edits.json")) later("edits", refreshEdits);
    if (d.files.some(f => ["best.json", "groups.json", "flags.json", "prepared.json", "aside.json"].includes(f))) later("photos", refreshPhotos);
    if (d.files.some(f => ["names.json", "people.json"].includes(f))) later("people", loadPeople);
  });
}
let codeVersion = null;
async function checkVersion() {
  let v;
  try { v = await api("/api/version"); } catch { return; }
  const was = codeVersion;
  codeVersion = v;
  if (!was) return;
  if (v.page !== was.page || v.server !== was.server) liveCode({ what: "page" });
  else if (v.css !== was.css) liveCode({ what: "css" });
}
// The Mac app itself was rebuilt (desktop/build.sh): it calls this, and keeps
// calling it after reloads, until you restart. The page and engine don't need
// this; they update themselves (below).
window.appRebuilt = () => toast("Photo Studio has an update", { label: "Restart", stay: true, run: restartApp });
async function restartApp() {
  let busy = false;
  try { busy = (await api("/api/busy")).busy; } catch {}
  if (busy && !(await askYesNo("Restart now?", "Something is still running (Prepare, Clean up or an export). Restarting stops it; you can start it again afterwards.", "Restart", true)))
    return window.appRebuilt();
  window.webkit?.messageHandlers?.restart?.postMessage(1);
}
// Photo Studio's own code changed (see watch_code() in server.py).
function liveCode(d) {
  if (d.what === "css") {
    if (codeVersion) api("/api/version").then(v => { codeVersion = v; }).catch(() => {});
    // New styles in place, no reload.
    for (const l of document.querySelectorAll('link[rel="stylesheet"][href^="/web/"]')) l.href = l.href.split("?")[0] + "?v=" + Date.now();
    toast("Styles updated");
  } else if (d.what === "error") {
    toast(`Photo Studio wasn't updated: ${d.message}`);
  } else if (d.what === "server") {
    codeVersion = null;   // the restart is expected; don't count it twice
    toast("Photo Studio is updating…");
    // The server restarts; reload once it answers again.
    const wait = async () => { try { await api("/api/clients"); reloadWhenIdle(); } catch { setTimeout(wait, 700); } };
    setTimeout(wait, 1200);
  } else {
    reloadWhenIdle();
  }
}
// Reload in place: the page comes back to the same client, photo, tab and
// filter (they're remembered), but not while you're typing, dragging a slider
// or have unsaved changes on the way.
function reloadWhenIdle() {
  const el = document.activeElement;
  const typing = el && (el.tagName === "TEXTAREA" || (el.tagName === "INPUT" && el.type !== "range" && el.type !== "checkbox"));
  const dragging = el && el.type === "range" && el.matches(":active");
  if (typing || dragging || Date.now() - lastLocalEdit < 1500 || document.querySelector("dialog.modal[open]")) {
    setTimeout(reloadWhenIdle, 800); return;
  }
  if (cu.open) store.set("openCleanup", "1");
  store.set("scrollY", String(document.querySelector(".sheet")?.scrollTop || 0));
  location.reload();
}

async function refreshClients() {
  try {
    const c = await api("/api/clients");
    setClients(c);
    if (currentPage === "clients" && folder && !folder.virtual) {
      const keepScroll = document.querySelector(".sheet")?.scrollTop;
      await openFolder(folder.path);
      if (keepScroll != null) document.querySelector(".sheet").scrollTop = keepScroll;
    }
  } catch {}
}
// New photos, Best Of, groups and flags, without reopening the photo you're on.
async function refreshPhotos() {
  try {
    const fresh = (await api("/api/photos")).photos;
    const byName = Object.fromEntries(photos.map(p => [p.n, p]));
    photos = fresh.map(p => byName[p.n] ? Object.assign(byName[p.n], p) : p);
    if (!list.length && photos.length) { buildFilterOptions(); applyFilter(store.get("photo", "")); return; }
    const keep = list[idx]?.n;
    buildFilterOptions();
    const f = filters().find(x => x.id === $("filter").value) || filters()[0];
    const q = $("search").value.trim().toLowerCase();
    list = photos.filter(p => f.test(p) && (!q || p.n.toLowerCase().includes(q) || (p.group || "").toLowerCase().includes(q)));
    const i = list.findIndex(p => p.n === keep);
    if (i < 0) { applyFilter(keep); return; }   // the open photo left this filter
    idx = i;
    $("count").textContent = `${list.length} photos`;
    renderStrip(); updateStrip();
    const p = list[idx];
    showBest(p);
    if (document.activeElement !== $("group")) $("group").value = p.group || "";
  } catch {}
}
// Edits changed elsewhere: take them, unless you're editing this photo right now.
async function refreshEdits() {
  try {
    const fresh = await api("/api/edits");
    const p = list[idx];
    const mine = p && JSON.stringify(edits[p.n] || {});
    edits = fresh;
    updateStrip();
    if (!p || Date.now() - lastLocalEdit < LOCAL_GRACE) return;
    if (JSON.stringify(fresh[p.n] || {}) !== mine) {
      settings = JSON.parse(JSON.stringify(fresh[p.n] || {}));
      syncSliders(); resetHistory(); draw();
      toast("This photo's settings were changed elsewhere — showing the new ones");
    }
  } catch {}
}

// ---------------------------------------------------------------- set aside & clean up
// Set aside = hidden from every tab but "Set aside", never deleted, one click
// to bring back. Clean up suggests photos to set aside (cleanup.py) and this
// review screen goes through them: K keeps, X sets aside, ← goes back.
async function setAside(names, on, reasons) {
  const r = await api("/api/aside", { names, on, reasons: reasons || [] });
  for (const n of names) {
    const p = photos.find(q => q.n === n);
    if (p) { if (on) { p.aside = true; p.best = false; } else delete p.aside; }
  }
  return r;
}
async function toggleAsideHere() {
  const p = list[idx]; if (!p) return;
  const on = !p.aside, next = list[idx + 1]?.n || list[idx - 1]?.n;
  try {
    const r = await setAside([p.n], on);
    buildFilterOptions();
    toast(on ? `Set aside${r.removed_from_best ? " (and taken out of Best Of)" : ""} — it's in the Set aside tab` : "Brought back",
          { run: () => undoAside(p, on, on && r.removed_from_best) });
    // Stay on it if it still belongs in this tab, otherwise move to its neighbour.
    const f = filters().find(x => x.id === $("filter").value);
    applyFilter(f && f.test(p) ? p.n : next);
  } catch { toast("Couldn't change that photo"); }
}

// Undo from the snackbar: back as it was, Best Of included; show it again if it fits this tab.
async function undoAside(p, on, wasBest) {
  try {
    await setAside([p.n], !on);
    if (wasBest) p.best = (await api("/api/best", { name: p.n, best: true })).best;
    buildFilterOptions();
    const f = filters().find(x => x.id === $("filter").value);
    applyFilter(f && f.test(p) ? p.n : list[idx]?.n);
    toast("Undone");
  } catch { toast("Couldn't undo that"); }
}

const cu = { open: false, items: [], reasons: {}, chip: "all", pos: 0, decided: {}, polling: false };
const cuQueue = () => cu.chip === "all" ? cu.items : cu.items.filter(it => it.reasons.includes(cu.chip));
function cuState(html) {
  $("cu-main").hidden = !!html;
  $("cu-state").hidden = !html;
  if (html) $("cu-state").innerHTML = html;
}
async function openCleanup() {
  $("cleanup").hidden = false; cu.open = true;
  cu.decided = {}; cu.pos = 0; cu.chip = "all";
  const r = await api("/api/cleanup").catch(() => null);
  if (!r) { cuState("<b>Couldn't reach Photo Studio</b>"); return; }
  if (r.running || !r.when) { if (!r.running) await api("/api/cleanup", {}); return cuProgress(); }
  cuLoad(r);
}
function closeCleanup() {
  $("cleanup").hidden = true; cu.open = false;
  refreshPhotos(); refreshClients();
}
async function cuProgress() {
  if (cu.polling) return;
  cu.polling = true;
  try {
    for (;;) {
      const r = await api("/api/cleanup");
      if (!r.running) { cuLoad(r); break; }
      if (!$("cu-state").querySelector(".cu-prog") || $("cu-state").hidden)
        cuState(`<b>Looking through the shoot…</b><div class="cu-prog"></div><div>Checking eyes takes about a minute per 450 photos, the first time.</div>`);
      showProgress($("cu-state").querySelector(".cu-prog"), `${r.phase || "Starting"}${r.total ? ` · ${r.done} of ${r.total}` : ""}`, r.total ? r.done / r.total : null);
      await new Promise(res => setTimeout(res, 800));
    }
  } catch { cuState("<b>Lost contact with Photo Studio</b>"); }
  cu.polling = false;
}
function cuLoad(r) {
  if (r.error) { cuState(`<b>Clean up stopped</b>${esc(r.error)}`); return; }
  cu.items = r.photos || []; cu.reasons = r.reasons || {};
  if (!cu.items.length) {
    cuState(`<b>Nothing to clean up</b>No near-duplicates, blurry frames or closed eyes left to review.<br><button class="btn primary" id="cu-close2">Done</button>`);
    $("cu-close2").onclick = closeCleanup; return;
  }
  cuState("");
  cuNext(0);
}
function cuNext(from) {
  const q = cuQueue();
  let i = from;
  while (i < q.length && cu.decided[q[i].n]) i++;
  if (i >= q.length) { cuSummary(); return; }
  cu.pos = i; cuShow();
}
function cuSummary() {
  const vals = Object.values(cu.decided), aside = vals.filter(v => v === "aside").length, kept = vals.filter(v => v === "keep").length;
  const left = cu.items.filter(it => !cu.decided[it.n]).length;
  cuState(`<b>${left ? "Done with this group" : "All reviewed"}</b>${plural(aside, "photo")} set aside, ${plural(kept, "photo")} kept${left ? `, ${left} still to review in other groups` : ""}.<br>Set-aside photos are in the <b style="display:inline;font:inherit;font-weight:700">Set aside</b> tab. Nothing was deleted.<br>` +
          `${left ? `<button class="btn" id="cu-more">Review the rest</button> ` : ""}<button class="btn primary" id="cu-close2">Done</button>`);
  $("cu-close2").onclick = closeCleanup;
  if ($("cu-more")) $("cu-more").onclick = () => { cu.chip = "all"; cuState(""); cuNext(0); };
  cuChips();
}
function cuChips() {
  const host = $("cu-chips"); host.innerHTML = "";
  const left = it => !cu.decided[it.n];
  const counts = { all: cu.items.filter(left).length };
  for (const it of cu.items) if (left(it)) for (const r of it.reasons) counts[r] = (counts[r] || 0) + 1;
  for (const [id, name] of [["all", "All"], ...Object.entries(cu.reasons)]) {
    if (id !== "all" && !counts[id]) continue;
    const b = document.createElement("button"); b.className = "chip";
    b.setAttribute("aria-pressed", cu.chip === id);
    b.innerHTML = `<span></span><b>${counts[id] || 0}</b>`;
    b.firstChild.textContent = name;
    b.onclick = () => { cu.chip = id; cuState(""); cuNext(0); };
    host.appendChild(b);
  }
  const done = Object.keys(cu.decided).length;
  $("cu-sub").textContent = `${done} of ${cu.items.length} reviewed`;
}
function cuShow() {
  const q = cuQueue(), it = q[cu.pos];
  if (!it) return cuSummary();
  $("cu-img").src = `/preview/${enc(it.n)}`;
  $("cu-name").textContent = it.n.replace(/\.jpe?g$/i, "");
  $("cu-keepfig").hidden = !it.keeper;
  document.querySelector(".cu-body").classList.toggle("single", !it.keeper);
  if (it.keeper) { $("cu-keepimg").src = `/preview/${enc(it.keeper)}`; $("cu-keepname").textContent = it.keeper.replace(/\.jpe?g$/i, ""); }
  const d = cu.decided[it.n];
  $("cu-why").innerHTML = it.labels.map(l => `<span class="tag"></span>`).join("") + (d ? ` <span class="status">— you chose ${d === "aside" ? "Set aside" : "Keep"}</span>` : "");
  [...$("cu-why").querySelectorAll(".tag")].forEach((t, i) => t.textContent = it.labels[i]);
  const left = q.filter(x => !cu.decided[x.n]).length;
  $("cu-all").textContent = `Set aside all ${left} left${cu.chip === "all" ? "" : ` (${cu.reasons[cu.chip]})`}`;
  $("cu-all").disabled = !left;
  $("cu-back").disabled = cu.pos === 0;
  cuChips();
  // Get the next photos ready.
  for (const nx of q.slice(cu.pos + 1, cu.pos + 3)) { new Image().src = `/preview/${enc(nx.n)}`; if (nx.keeper) new Image().src = `/preview/${enc(nx.keeper)}`; }
}
async function cuDecide(choice) {
  const it = cuQueue()[cu.pos]; if (!it) return;
  const before = cu.decided[it.n];
  try {
    if (choice === "aside" && before !== "aside") await setAside([it.n], true, it.reasons);
    if (choice === "keep") {
      if (before === "aside") await setAside([it.n], false);
      await api("/api/cleanup/keep", { names: [it.n] });
    }
    cu.decided[it.n] = choice;
  } catch { toast("Couldn't save that — is Photo Studio running?"); return; }
  cuNext(cu.pos + 1);
}
async function cuAllLeft() {
  const left = cuQueue().filter(it => !cu.decided[it.n]);
  if (!left.length) return;
  const ok = await askYesNo(`Set aside ${plural(left.length, "photo")}?`, `All the photos left in ${cu.chip === "all" ? "this review" : `“${cu.reasons[cu.chip]}”`} go to the Set aside tab. Nothing is deleted, and any of them can be brought back.`, "Set aside all");
  if (!ok) return;
  try {
    const byReason = {};
    for (const it of left) (byReason[it.reasons.join(",")] ||= []).push(it.n);
    for (const [rs, names] of Object.entries(byReason)) await setAside(names, true, rs.split(","));
    for (const it of left) cu.decided[it.n] = "aside";
  } catch { toast("Couldn't set them aside"); }
  cuNext(0);
}
$("cu-keep").onclick = () => cuDecide("keep");
$("cu-aside").onclick = () => cuDecide("aside");
$("cu-back").onclick = () => { if (cu.pos > 0) { cu.pos--; cuShow(); } };
$("cu-all").onclick = cuAllLeft;
$("cu-done").onclick = closeCleanup;
$("cu-rescan").onclick = async () => { await api("/api/cleanup", {}).catch(() => {}); cu.decided = {}; cuProgress(); };
$("cleanup-open").onclick = openCleanup;
document.addEventListener("keydown", e => {
  if (!cu.open || $("cleanup").hidden || document.querySelector("dialog.modal[open]")) return;
  if (e.metaKey || e.ctrlKey || e.altKey) return;
  const k = e.key.toLowerCase();
  if (k === "escape") closeCleanup();
  else if ($("cu-main").hidden) return;
  else if (k === "k") cuDecide("keep");
  else if (k === "x") cuDecide("aside");
  else if (e.key === "ArrowLeft") $("cu-back").click();
  else if (e.key === "ArrowRight") { const q = cuQueue(); if (cu.pos < q.length - 1) { cu.pos++; cuShow(); } }
  else return;
  e.preventDefault(); e.stopImmediatePropagation();
}, true);
// Opened from another client's page: the page reloads onto that client first.
async function cleanupClient(name) {
  if (name !== homeData.current) {
    try { await api("/api/clients/open", { name }); } catch { toast("Couldn't open that client"); return; }
    store.set("openCleanup", "1"); store.set("page", "review"); location.hash = ""; location.reload(); return;
  }
  if (currentPage !== "review") showPage("review");
  openCleanup();
}

// ---------------------------------------------------------------- review tab
// Everything about "is this photo a keeper?" for the open photo: Best Of /
// Keep / Set aside, quick checks (eyes, sharpness within its moment, Apple's
// photo score, any Clean up suggestion), and the moment's other frames.
let rvToken = 0, rvInfo = null;
const reviewOpen = () => !$("tab-review").hidden;
function loadReview() {
  clearTimeout(loadReview.t);
  loadReview.t = setTimeout(async () => {
    const p = list[idx];
    if (!p || !reviewOpen()) return;
    const t = ++rvToken;
    $("rv-name").textContent = p.n.replace(/\.jpe?g$/i, "");
    renderDecide(p, rvInfo && rvInfo.n === p.n ? rvInfo : null);
    try {
      const info = await api(`/api/photoinfo/${enc(p.n)}`);
      if (t !== rvToken || list[idx] !== p) return;
      rvInfo = { ...info, n: p.n };
      renderReview(p, rvInfo);
    } catch { $("rv-checks").innerHTML = `<p class="note">Couldn't check this photo.</p>`; }
  }, 120);
}
function renderDecide(p, info) {
  $("rv-best").setAttribute("aria-pressed", !!p.best);
  $("rv-aside").setAttribute("aria-pressed", !!p.aside);
  $("rv-sig").setAttribute("aria-pressed", !!p.sig);
  $("rv-keep").setAttribute("aria-pressed", !!(info && info.kept && !p.aside && !p.best));
  $("rv-status").textContent = p.aside ? "Set aside: only in the Set aside tab, out of Best Of and exports. Nothing deleted."
    : p.best ? "In Best Of."
    : info && info.kept ? "Kept. Clean up won't suggest it again."
    : info && info.suggestion ? "Clean up suggests setting this one aside (see Checks)."
    : "Not in Best Of.";
}
function renderReview(p, info) {
  renderDecide(p, info);
  const rows = [];
  const row = (cls, k, v) => rows.push([cls, k, v]);
  if (info.suggestion) row("bad", "Clean up", `Suggested to set aside: ${info.suggestion.reasons.join(", ")}${info.suggestion.keeper ? ` (keeping ${info.suggestion.keeper.replace(/\.jpe?g$/i, "")})` : ""}`);
  if (info.eyes == null) row("info", "Eyes", "No clear faces to check");
  else if (info.eyes >= info.eyes_ok) row("good", "Eyes", "Open");
  else row("bad", "Eyes", "May be closed or squinting: look closely");
  const n = info.moment.length;
  if (n <= 1) row("info", "Sharpness", "The only frame of this moment");
  else if (info.sharp_rank === 1) row("good", "Sharpness", `Sharpest of ${n} in this moment`);
  else if (info.sharp_vs_best >= 0.85) row("good", "Sharpness", `About as sharp as the best (${info.sharp_rank} of ${n})`);
  else if (info.sharp_vs_best >= 0.6) row("warn", "Sharpness", `Softer than others in this moment (${info.sharp_rank} of ${n})`);
  else row("bad", "Sharpness", `Much softer than the sharpest (${info.sharp_rank} of ${n})`);
  if (info.brightness < 0.12) row("bad", "Exposure", "Very dark");
  else if (info.brightness > 0.88) row("bad", "Exposure", "Very bright");
  if (info.score != null) row(info.score >= 0.5 ? "good" : info.score >= 0 ? "info" : "warn", "Photo score", `${info.score >= 0.5 ? "High" : info.score >= 0 ? "Okay" : "Low"} (${info.score.toFixed(2)})`);
  const host = $("rv-checks"); host.innerHTML = "";
  for (const [cls, k, v] of rows) {
    const r = document.createElement("div"); r.className = `rv-row ${cls}`;
    r.innerHTML = `<span class="dot"></span><span class="k"></span><span class="v"></span>`;
    r.querySelector(".k").textContent = k; r.querySelector(".v").textContent = v;
    host.appendChild(r);
  }
  // This moment's frames.
  $("rv-moment-sub").textContent = n > 1 ? `${n} frames` : "";
  const m = $("rv-moment"); m.innerHTML = "";
  for (const f of info.moment) {
    const b = document.createElement("button");
    b.title = f.n + (f.best ? " · Best Of" : f.aside ? " · set aside" : "");
    b.setAttribute("aria-current", f.n === p.n);
    b.innerHTML = `<img alt="" loading="lazy">${f.best ? `<span class="star">★</span>` : ""}${f.aside ? `<span class="gone"></span>` : ""}`;
    b.querySelector("img").src = `/thumb/${enc(f.n)}`;
    b.onclick = () => goToPhoto(f.n);
    m.appendChild(b);
  }
  const pick = info.moment.find(f => f.best && f.n !== p.n);
  $("rv-swap-row").hidden = !(pick && !p.best && !p.aside);
  if (pick) { $("rv-swap").querySelector("span").textContent = `Make this the pick instead of ${pick.n.replace(/\.jpe?g$/i, "")}`; $("rv-swap").onclick = () => swapPick(pick.n, p.n); }
}
// Open a photo, switching tab if it isn't in the one you're on.
function goToPhoto(n) {
  const i = list.findIndex(q => q.n === n);
  if (i >= 0) { open(i); return; }
  const q = photos.find(x => x.n === n); if (!q) return;
  $("filter").value = q.aside ? "aside" : "all"; store.set("filter", $("filter").value);
  applyFilter(n);
}
async function swapPick(oldN, newN) {
  try {
    await api("/api/best", { name: oldN, best: false });
    const r = await api("/api/best", { name: newN, best: true });
    for (const q of photos) { if (q.n === oldN) q.best = false; if (q.n === newN) q.best = true; }
    showBest(list[idx]); updateStrip(); buildFilterOptions();
    toast(`Best Of pick swapped (${r.count} photos)`);
  } catch { toast("Couldn't swap the pick"); }
}
$("rv-best").onclick = () => {
  const p = list[idx]; if (!p) return;
  if (p.aside) { toast("Bring it back first (Set aside again, or X)"); return; }
  $("best-btn").click();
};
$("rv-aside").onclick = () => toggleAsideHere();
$("rv-sig").onclick = async () => {
  const p = list[idx]; if (!p) return;
  if (p.aside && !p.sig) { toast("Bring it back first (X)"); return; }
  try {
    const r = await api("/api/signature", { names: [p.n], on: !p.sig });
    if (p.sig) delete p.sig; else p.sig = true;
    renderDecide(p, rvInfo && rvInfo.n === p.n ? rvInfo : null); updateStrip(); buildFilterOptions();
    toast(p.sig ? `✦ Signature Edit (${r.count})` : `No longer a Signature Edit (${r.count})`);
  } catch { toast("Couldn't change that"); }
};
$("rv-cover").onclick = async () => {
  const p = list[idx]; if (!p) return;
  try {
    await api("/api/clients/meta", { name: homeData.current, cover: p.n });
    homeData = await api("/api/clients");
    toast("This photo is now on the client's card");
  } catch { toast("Couldn't change that"); }
};
$("rv-keep").onclick = async () => {
  const p = list[idx]; if (!p) return;
  try {
    if (p.aside) await setAside([p.n], false);
    await api("/api/cleanup/keep", { names: [p.n] });
    buildFilterOptions(); updateStrip();
    toast("Kept: Clean up won't suggest it again");
    const f = filters().find(x => x.id === $("filter").value);
    if (f && !f.test(p)) applyFilter(p.n); else loadReview();
  } catch { toast("Couldn't save that"); }
};

// ---------------------------------------------------------------- your taste
// What Photo Studio has learned from your choices (taste.py), shown plainly,
// with a switch and a way to forget it.
function renderTaste(t) {
  $("taste-on").checked = !!t.on;
  $("taste-sub").textContent = t.when ? `Updated ${t.when}${t.decisions ? ` · ${plural(t.decisions, "decision")} recorded since it started` : ""}` : "Nothing learned yet";
  const host = $("taste-lines"); host.innerHTML = "";
  for (const l of t.lines || []) {
    const r = document.createElement("div"); r.className = `taste-row${l.used && t.on ? " used" : ""}`;
    r.innerHTML = `<span class="dot"></span><div><div class="t"></div><div class="s"></div></div><span class="tag"></span>`;
    r.querySelector(".t").textContent = l.what; r.querySelector(".s").textContent = l.text;
    r.querySelector(".tag").textContent = l.used ? (t.on ? "IN USE" : "OFF") : "LEARNING";
    host.appendChild(r);
  }
}
async function loadTaste() { try { renderTaste(await api("/api/taste")); } catch {} }
$("taste-on").onchange = async e => {
  try { renderTaste(await api("/api/taste", { on: e.target.checked })); toast(e.target.checked ? "New shoots will use what's learned" : "New shoots won't use what's learned"); }
  catch { toast("Couldn't change that"); }
};
$("taste-learn").onclick = async () => {
  $("taste-learn").disabled = true;
  try { renderTaste(await api("/api/taste/learn", {})); toast("Updated from all your clients"); } catch { toast("Couldn't learn right now"); }
  $("taste-learn").disabled = false;
};
$("taste-forget").onclick = async () => {
  if (!(await askYesNo("Forget what's learned?", "Photo Studio goes back to its built-in settings. Your photos, picks and edits aren't touched, and it can learn again from them with Learn now.", "Forget", true))) return;
  try { renderTaste(await api("/api/taste/forget", {})); toast("Forgotten"); } catch { toast("Couldn't do that"); }
};

// ---------------------------------------------------------------- Settings page
// App-wide choices (server.py settings_status). Appearance is wired up with the
// header's theme button; Your taste is above.
let setData = null, setFineTimer = 0;
async function loadSettings() {
  try { showSettings(await api("/api/settings")); } catch { toast("Couldn't load settings"); }
}
function showSettings(d) {
  setData = d;
  const bk = d.backups;
  $("set-backup-sub").textContent = `Each client's edits, picks and groups are copied once a day; the last ${bk.kept} days are kept.`;
  $("set-backup-folder").textContent = bk.folder + (bk.custom ? "" : " (default)");
  $("set-backup-reset").hidden = !bk.custom;
  $("set-backup-last").textContent = bk.last ? `Last backup ${bk.last === isoDay(new Date()) ? "today" : bk.last}` : "No backups yet";
  $("set-clients").textContent = d.clients;
  const web = $("set-web"), size = String(d.delivery.web_size);
  if (![...web.options].some(o => o.value === size)) web.add(new Option(size, size));
  web.value = size;
  $("set-zip").checked = !!d.delivery.zip;
  const th = $("set-touch");
  if (!th.children.length) for (const [k, label] of TOUCH) {
    const row = document.createElement("div"); row.className = "row"; row.dataset.k = k;
    row.innerHTML = `<label></label><output></output><input type="range" min="0" max="100" step="1" aria-label="${label}">`;
    row.querySelector("label").textContent = label;
    const input = row.querySelector("input");
    input.addEventListener("input", () => { row.querySelector("output").textContent = input.value; saveSetDelivery({ touch: touchValues() }); });
    th.appendChild(row);
  }
  for (const row of th.children) if (!row.contains(document.activeElement)) {
    row.querySelector("input").value = d.delivery.touch[row.dataset.k];
    row.querySelector("output").textContent = d.delivery.touch[row.dataset.k];
  }
  const f = d.fine, busy = f.state === "downloading" || f.state === "installing";
  $("set-fine").textContent = f.installed ? "Installed. Lens blur draws hair and edges more finely."
    : busy ? `${f.message} ${Math.round(f.progress * 100)}%`
    : !f.can_install ? "Available in the Photo Studio app."
    : f.state === "error" ? `${f.message}.` : `Finer edges around hair for Lens blur, about ${f.download_mb} MB.`;
  $("set-fine-get").hidden = f.installed || busy || !f.can_install;
  $("set-fine-get").textContent = f.state === "error" ? "Try again" : "Download";
  clearTimeout(setFineTimer);
  if (busy && currentPage === "settings") setFineTimer = setTimeout(loadSettings, 1000);
}
function touchValues() {
  return Object.fromEntries([...$("set-touch").children].map(r => [r.dataset.k, +r.querySelector("input").value]));
}
let setSaveTimer = 0;
function saveSetDelivery(change) {
  clearTimeout(setSaveTimer);
  setSaveTimer = setTimeout(() => api("/api/settings/delivery", change).then(showSettings).catch(() => toast("Couldn't save that")), 400);
}
$("set-web").onchange = e => saveSetDelivery({ web_size: +e.target.value });
$("set-zip").onchange = e => saveSetDelivery({ zip: e.target.checked });
$("set-touch-reset").onclick = () => saveSetDelivery({ touch: setData.touch_defaults });
menuSelect($("set-web"));
async function setBackups(action, done) {
  try { showSettings(await api("/api/settings/backups", { action })); if (done) toast(done); }
  catch { toast("Couldn't do that"); }
}
$("set-backup-choose").onclick = () => setBackups("choose");
$("set-backup-reset").onclick = () => setBackups("reset", "Backups go to the default folder");
$("set-backup-now").onclick = async () => {
  $("set-backup-now").disabled = true;
  await setBackups("now", "Backed up");
  $("set-backup-now").disabled = false;
};
$("set-backup-reveal").onclick = () => api("/api/settings/reveal", { what: "backups" }).catch(() => toast("Couldn't open that folder"));
$("set-clients-reveal").onclick = () => api("/api/settings/reveal", { what: "clients" }).catch(() => toast("Couldn't open that folder"));
$("set-fine-get").onclick = async () => {
  try { await api("/api/extras/install", {}); } catch { return toast("Couldn't start the download"); }
  fine = null;   // the editor's note asks again
  loadSettings();
};

// ---------------------------------------------------------------- delivery (Export tab)
// Numbered, sized and tagged copies for the client (delivery.py). Sending
// them stays yours to do.
const TOUCH = [["smooth", "Smooth skin"], ["teeth", "Whiten teeth"], ["eyes", "Brighten eyes"], ["blur", "Lens blur"]];
let dl = null, dlPolling = false;
async function loadDeliver() {
  try { dl = await api("/api/deliver"); } catch { return; }
  const st = dl.settings || {};
  for (const k of ["name", "full", "web", "web_size", "signature"]) if (document.activeElement !== $(`dl-${k}`)) $(`dl-${k}`).value = st[k] ?? "";
  $("dl-zip").checked = !!st.zip;
  const th = $("dl-touch");
  if (!th.children.length) {
    for (const [k, label] of TOUCH) th.appendChild(sliderRow(label, st.touch?.[k] ?? 0, 0, 100, v => { dl.settings.touch[k] = v; saveDeliverSoon({ touch: dl.settings.touch }); }));
  }
  dlPreview();
  $("dl-best").querySelector("span").textContent = `Export Best Of for the client (${dl.best})`;
  $("dl-best").disabled = !dl.best;
  $("dl-sig").querySelector("span").textContent = dl.signature ? `Export Signature Edits (${dl.signature})` : "Export Signature Edits";
  $("dl-sig").disabled = !dl.signature;
  $("dl-sig").title = dl.signature ? "Your ✦ Signature photos, full size, with finishing touches" : "Mark photos ✦ Signature Edit in the Review tab first";
  if (dl.running) pollDeliver(); else dlShowResult();
}
function dlPreview() {
  const n = $("dl-name").value.trim() || "Photos", count = dl?.best || 1, digits = Math.max(3, String(count).length);
  $("dl-preview").textContent = `${n} - ${"1".padStart(digits, "0")}.jpg, ${n} - ${"2".padStart(digits, "0")}.jpg … in Exports › ${n}`;
}
let dlSaveTimer = null;
function saveDeliverSoon(change) {
  clearTimeout(dlSaveTimer);
  dlSaveTimer = setTimeout(() => api("/api/deliver/settings", change).then(s => { if (dl) dl.settings = s; }).catch(() => toast("Couldn't save that")), 400);
}
for (const k of ["name", "full", "web", "web_size", "signature"]) {
  $(`dl-${k}`).addEventListener("input", e => { if (k === "name") dlPreview(); saveDeliverSoon({ [k]: k === "web_size" ? +e.target.value : e.target.value }); });
  $(`dl-${k}`).addEventListener("keydown", e => { if (e.key === "Enter") e.target.blur(); e.stopPropagation(); });
}
$("dl-zip").onchange = e => saveDeliverSoon({ zip: e.target.checked });
async function startDeliver(kind) {
  clearTimeout(dlSaveTimer);
  try {
    await api("/api/deliver/settings", { name: $("dl-name").value, zip: $("dl-zip").checked });
    const r = await api("/api/deliver", { kind });
    if (!r.ok) { toast("An export for the client is already running"); return; }
    pollDeliver();
  } catch { toast("Couldn't start the export"); }
}
$("dl-best").onclick = () => startDeliver("best");
$("dl-sig").onclick = () => startDeliver("signature");
async function pollDeliver() {
  if (dlPolling) return;
  dlPolling = true;
  try {
    for (;;) {
      dl = { ...(dl || {}), ...(await api("/api/deliver")) };
      if (!dl.running) break;
      showProgress($("dl-status"), `Exporting ${dl.kind === "signature" ? "Signature Edits" : "Best Of"} ${dl.total ? `${Math.min(dl.done + 1, dl.total)} of ${dl.total}` : "…"}`, dl.total ? dl.done / dl.total : null);
      await new Promise(r => setTimeout(r, 1000));
    }
  } catch {}
  dlPolling = false;
  dlShowResult(true);
}
function dlShowResult(fresh) {
  const host = $("dl-status");
  if (!dl || (!dl.result && !dl.error)) { host.textContent = ""; return; }
  if (dl.error) { host.textContent = `Export stopped: ${dl.error}`; return; }
  const r = dl.result, name = r.folder.split("/").pop();
  host.innerHTML = `✓ ${plural(r.count, "photo")} in Exports › ${esc(name)}${r.zip ? " (and a zip)" : ""}. Ready to send. <br><button class="btn">Show in Finder</button>`;
  host.querySelector("button").onclick = () => api("/api/folders/reveal", { path: `${homeData.current}/Exports/${name}` }).catch(() => {});
  if (fresh) toast(`${plural(r.count, "photo")} ready for the client`);
}

// ---------------------------------------------------------------- who's who
let people = { ready: false };
const ROLES = [["", "Who are they?"], ["parent", "Parent"], ["child", "Child"], ["grandparent", "Grandparent"], ["other", "Other family"], ["ignore", "Not in the family"]];
// Who someone is: a button that opens the app's own menu (the system dropdown looked out of place).
function rolePicker(value, onPick) {
  const b = document.createElement("button");
  b.className = "role-btn"; b.setAttribute("aria-haspopup", "menu"); b.setAttribute("aria-label", "Who they are");
  const show = v => { b.dataset.role = v; b.innerHTML = `<span></span><span class="caret">▾</span>`; b.firstChild.textContent = ROLES.find(r => r[0] === v)[1]; };
  show(value || "");
  b.onclick = e => {
    e.stopPropagation();
    const old = document.querySelector(".menu"); if (old) { old.remove(); if (old.owner === b) return; }
    const m = document.createElement("div"); m.className = "menu"; m.setAttribute("role", "menu"); m.owner = b;
    const r = b.getBoundingClientRect();
    m.style.left = `${r.left + scrollX}px`; m.style.top = `${r.bottom + scrollY + 6}px`;
    for (const [v, t] of ROLES.slice(1)) {
      const it = document.createElement("button"); it.setAttribute("role", "menuitemradio"); it.setAttribute("aria-checked", v === b.dataset.role);
      it.textContent = t;
      it.onclick = () => { m.remove(); if (v !== b.dataset.role) { show(v); onPick(v); } };
      m.appendChild(it);
    }
    document.body.appendChild(m);
  };
  return b;
}
const personName = id => (people.people || []).find(q => q.id === id)?.name || `Person ${id.slice(1)}`;
async function loadPeople() {
  try { people = await api("/api/people"); } catch { people = { ready: false }; }
  renderPeopleList(); renderWho();
}
function renderWho() {
  const host = $("who-here"), sug = $("group-suggest"), p = list[idx];
  if (!host) return;
  host.innerHTML = "";
  sug.hidden = true;
  if (!people.ready) { host.innerHTML = `<span class="status">Run ✨ Prepare again (Export › Shoot) to find who's in each photo.</span>`; return; }
  if (!p) return;
  const ids = people.photos[p.n] || [];
  if (!ids.length) host.innerHTML = `<span class="status">No one recognised in this photo.</span>`;
  for (const id of ids) {
    const c = document.createElement("span");
    c.innerHTML = `<img alt="" src="/face/${id}">`;
    c.append(personName(id));
    host.appendChild(c);
  }
  const g = people.suggest[p.n];
  if (g && g !== (p.group || "")) {
    sug.innerHTML = `Suggested: <b></b><span class="spacer"></span><button class="btn">Use</button>`;
    sug.querySelector("b").textContent = g;
    sug.querySelector("button").onclick = () => { $("group").value = g; setGroups({ [p.n]: g }, `Group: ${g}`).then(renderWho); };
    sug.hidden = false;
  }
}
function renderPeopleList() {
  const host = $("people-list"), box = $("whos-who");
  const faces = new Map([...host.querySelectorAll(".face")].map(f => [f.dataset.pid, f]));   // kept, so a change of role morphs
  host.innerHTML = "";
  if (!people.ready) { box.hidden = true; return; }
  box.hidden = false;
  const named = people.people.filter(q => q.name).length;
  $("whos-who-sub").textContent = `${named} of ${people.people.length} named`;
  if (named < people.people.length && !box.dataset.seen) { box.open = true; box.dataset.seen = 1; }
  for (const q of people.people) {
    const row = document.createElement("div"); row.className = "person";
    row.innerHTML = `<img alt=""><div><input placeholder="Name" aria-label="Name"><span class="n"></span></div><span class="role-slot"></span>`;
    let face = faces.get(q.id);
    if (face) morphFace(face, q.role); else face = faceEl(`/face/${q.id}`, q.role, q.id);
    row.querySelector("img").replaceWith(face);
    const inp = row.querySelector("input");
    inp.value = q.name;
    inp.placeholder = `Person ${q.id.slice(1)}`;
    row.querySelector(".n").textContent = `in ${q.count} photos`;
    row.querySelector(".role-slot").replaceWith(rolePicker(q.role, v => { morphFace(face, v); savePerson({ id: q.id, role: v }); }));
    inp.addEventListener("keydown", e => { if (e.key === "Enter") e.target.blur(); e.stopPropagation(); });
    inp.onchange = () => savePerson({ id: q.id, name: inp.value });
    host.appendChild(row);
  }
  const missing = photos.filter(p => !p.group && people.suggest[p.n]).length;
  const counts = {};
  for (const g of Object.values(people.suggest)) counts[g] = (counts[g] || 0) + 1;
  const top = Object.entries(counts).sort((a, b) => b[1] - a[1]);
  $("suggest-summary").textContent = top.length ? `Suggested: ${top.map(([g, n]) => `${g} ${n}`).join(" · ")}` : "Name people to get group suggestions.";
  $("fill-groups").querySelector("span").textContent = missing ? `Fill in groups (${missing} photo${missing > 1 ? "s" : ""} without one)` : "Every photo has a group";
  $("fill-groups").disabled = !missing;
  $("replace-groups").disabled = !top.length;
}
async function savePerson(change) {
  try { people = await api("/api/people", change); renderPeopleList(); renderWho(); }
  catch { toast("Couldn't save that name"); }
}
async function applySuggestions(replace) {
  try {
    const r = await api("/api/people/apply", { replace });
    photos = (await api("/api/photos")).photos;
    buildFilterOptions();
    const p = list[idx]; if (p) $("group").value = p.group || "";
    renderPeopleList(); renderWho();
    toast(`Groups filled in on ${r.count} photo${r.count === 1 ? "" : "s"}`);
  } catch { toast("Couldn't fill in the groups"); }
}
$("fill-groups").onclick = () => applySuggestions(false);
$("replace-groups").onclick = () => {
  askYesNo("Replace all groups?", "Every photo that has a suggestion gets it, including photos where you set the group yourself.", "Replace groups", true)
    .then(yes => { if (yes) applySuggestions(true); });
};

// ---------------------------------------------------------------- groups
async function setGroups(items, label) {
  try {
    await api("/api/groups", { items });
    for (const [k, g] of Object.entries(items)) { const p = photos.find(x => x.n === k); if (p) p.group = g || ""; }
    buildFilterOptions();
    toast(label);
  } catch { toast("Couldn't save the group"); }
}
$("group").addEventListener("change", () => {
  const p = list[idx]; if (!p) return;
  const g = $("group").value.trim();
  if (g === (p.group || "")) return;
  setGroups({ [p.n]: g }, g ? `Group: ${g}` : "Group cleared");
});
$("group").addEventListener("keydown", e => { if (e.key === "Enter") e.target.blur(); e.stopPropagation(); });
$("group-scene").onclick = () => {
  const p = list[idx]; if (!p) return;
  const g = $("group").value.trim();
  const scene = photos.filter(q => q.scene === p.scene);
  setGroups(Object.fromEntries(scene.map(q => [q.n, g])), g ? `Group “${g}” set on ${scene.length} photos` : `Group cleared on ${scene.length} photos`);
};

// Before / after and outline
const before = on => { if (showBefore !== on) { showBefore = on; $("tag").textContent = "Before"; $("tag").classList.toggle("show", on); $("before").classList.toggle("primary", on); draw(); } };
const bb = $("before");
bb.addEventListener("pointerdown", e => { e.preventDefault(); before(true); });
for (const ev of ["pointerup", "pointerleave", "pointercancel"]) bb.addEventListener(ev, () => before(false));

document.addEventListener("keydown", e => {
  if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") { e.preventDefault(); $("search").focus(); return; }
  if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "z" && currentPage === "review" && document.activeElement?.tagName !== "INPUT") {
    e.preventDefault(); e.shiftKey ? stepHistory(redoStack, undoStack) : stepHistory(undoStack, redoStack); return;
  }
  if (e.metaKey || e.ctrlKey || e.altKey) return;
  if (["INPUT", "SELECT", "TEXTAREA"].includes(document.activeElement?.tagName) && document.activeElement.type !== "range") return;
  if (currentPage !== "review") return;
  const onSlider = document.activeElement?.type === "range";
  if ((e.key === "ArrowRight" || e.key === "ArrowDown") && !onSlider) { e.preventDefault(); open(idx + 1); }
  else if ((e.key === "ArrowLeft" || e.key === "ArrowUp") && !onSlider) { e.preventDefault(); open(idx - 1); }
  else if (e.key.toLowerCase() === "b" && !e.repeat) before(true);
  else if (e.key.toLowerCase() === "m") { const c = $("show-mask"); if (!c.disabled) { c.checked = !c.checked; showMask = c.checked; draw(); } }
  else if (e.key.toLowerCase() === "c" && document.activeElement?.tagName !== "SELECT") setCropMode(!cropMode);
  else if (e.key.toLowerCase() === "f") toggleFocus();
  else if (e.key.toLowerCase() === "x") toggleAsideHere();
  else if ((e.key === "Enter" || e.key === "Escape") && cropMode) setCropMode(false);
});
document.addEventListener("keyup", e => { if (e.key.toLowerCase() === "b") before(false); });

// ---------------------------------------------------------------- start
(async () => {
  buildSliders();
  let clients;
  try {
    clients = await api("/api/clients");
    photos = (await api("/api/photos")).photos;
    edits = await api("/api/edits");
  } catch {
    $("name").textContent = "Can't reach Photo Studio. Start it with “Start Photo Studio”.";
    return;
  }
  setupClients(clients);
  setClients(clients);
  showPage(location.hash.slice(1) || store.get("page", clients.current && photos.length ? "review" : "clients"));
  const sel = $("filter");
  buildFilterOptions();
  sel.onchange = () => { store.set("filter", sel.value); applyFilter(list[idx]?.n); };
  if (!clients.current) { showEmpty("Welcome to <b>Photo Studio</b>.<br>Click <b>＋ New client</b> to start your first shoot."); }
  else if (!photos.length) { showEmpty(`Add <b>${esc(clients.current)}</b>'s photos to the <b>Originals</b> folder that opened in Finder,<br>then click <b>Prepare</b>.`); }
  else {
    // Nothing picked yet (before Prepare): show everything.
    if (sel.value === "best" && !photos.some(p => p.best)) sel.value = "all";
    applyFilter(store.get("photo", ""));
  }
  pollExport();
  pollPrepare();
  loadPeople();
  listenLive();
  if (store.get("openCleanup", "") === "1") { store.set("openCleanup", ""); openCleanup(); }
  // Back where you were after an automatic reload.
  const sy = +store.get("scrollY", "0");
  if (sy) { store.set("scrollY", ""); setTimeout(() => { const sh = document.querySelector(".sheet"); if (sh) sh.scrollTop = sy; }, 500); }
})();
