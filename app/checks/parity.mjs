// Node side of parity.py: runs web/render.js on the same inputs and compares.
import fs from "node:fs";
import path from "node:path";
globalThis.ImageData = class { constructor(w, h) { this.width = w; this.height = h; this.data = new Uint8ClampedArray(w * h * 4); } };
const { renderPixels, lensImage } = await import(new URL("../web/render.js", import.meta.url));

const dir = process.argv[2];
const { W, H, jobs } = JSON.parse(fs.readFileSync(path.join(dir, "jobs.json")));
const n = W * H, read = f => fs.readFileSync(path.join(dir, f));
const rgba = b => { const o = new Uint8ClampedArray(n * 4); for (let i = 0; i < n; i++) { o[i * 4] = b[i * 3]; o[i * 4 + 1] = b[i * 3 + 1]; o[i * 4 + 2] = b[i * 3 + 2]; o[i * 4 + 3] = 255; } return o; };
const src = { data: rgba(read("src.raw")), width: W, height: H };
// The people outline, firmed up the same way as loadMask() in app.js.
const pr = read("people.raw"), mask = new Float32Array(n);
for (let i = 0; i < n; i++) { const t = Math.min(Math.max((pr[i] / 255 - 0.3) / 0.4, 0), 1); mask[i] = t * t * (3 - 2 * t); }
let failed = 0;
for (const job of jobs) {
  const sources = { people: mask };
  for (const [k, f] of Object.entries(job.sources)) {
    const b = read(f);
    if (k === "detail") { const a = new Float32Array(n * 3); for (let i = 0; i < n * 3; i++) a[i] = (b[i] - 128) / 510; sources[k] = a; }
    else { const a = new Float32Array(n); for (let i = 0; i < n; i++) a[i] = b[i] / 255; sources[k] = a; }
  }
  let img = src;
  if (job.lens) {
    const gray = f => { const r = read(f), o = new Uint8ClampedArray(n * 4); for (let i = 0; i < n; i++) o[i * 4] = r[i]; return o; };
    const keep = gray(job.lens.keep), depth = gray(job.lens.depth);
    img = lensImage({ w: W, h: H, src, mask, sources: { lens: { keep, depth, levels: job.lens.levels.map(f => rgba(read(f))) } } }, job.settings.blur / 100);
  }
  const out = { data: new Uint8ClampedArray(n * 4) };
  renderPixels(img, mask, job.settings, out, job.center, sources, null);
  const py = read(`${job.name}.py.raw`);
  let max = 0, over = 0;
  for (let i = 0; i < n; i++) for (let c = 0; c < 3; c++) { const d = Math.abs(out.data[i * 4 + c] - py[i * 3 + c]); if (d > max) max = d; if (d > 1) over++; }
  const ok = max <= 1;
  if (!ok) failed++;
  console.log(`${ok ? "ok  " : "FAIL"} ${job.name.padEnd(18)} largest difference ${max}/255${over ? `, ${over} values off by more than 1` : ""}`);
}
process.exit(failed ? 1 : 0);
