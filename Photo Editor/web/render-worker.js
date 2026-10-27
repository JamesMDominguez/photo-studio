// A background thread for the editor's preview: draws one band of rows at a
// time with render.js (the same code as on the page, so the same pixels), so
// the page and its sliders never wait for the colour work. See the background
// drawing section in app.js.
import { renderPixels, lensRows } from "./render.js";

// "full" and "draft": the open photo and its smaller copy, with everything
// drawn from it (people outline, mask areas, skin detail, lens blur layers).
const slots = {};

onmessage = ({ data: m }) => {
  if (m.type === "photo") {
    const p = m.photo;
    slots[m.slot] = { id: m.id, w: p.w, h: p.h, src: { width: p.w, height: p.h, data: p.src }, mask: p.mask, sources: p.sources, lens: null };
    if (m.slot === "full") delete slots.draft;
    return;
  }
  const c = slots[m.slot];
  if (!c || c.id !== m.id) { postMessage({ job: m.job, y0: m.y0, y1: m.y1, missing: true }); return; }
  let img = c.src;
  if (m.amt > 0 && c.sources.lens && c.mask) {
    c.lens ||= { width: c.w, height: c.h, data: new Uint8ClampedArray(c.w * c.h * 4) };
    lensRows(c, m.amt, c.lens, m.y0, m.y1);
    img = c.lens;
  }
  const rows = m.y1 - m.y0, out = { width: c.w, height: rows, data: new Uint8ClampedArray(c.w * rows * 4) };
  renderPixels(img, c.mask, m.settings, out, m.center, { ...c.sources, people: c.mask }, m.ovl, m.y0, m.y1);
  postMessage({ job: m.job, y0: m.y0, y1: m.y1, px: out.data }, [out.data.buffer]);
};
postMessage({ type: "ready" });
