/* Замер толщины штриха номера на стенде (шаг 12Б.1).
   Модель сначала уменьшается до разрешения референса, потом обе картинки растягиваются
   до 4 px/мм одинаково: размытие у них общее. Толщина — медиана по хребту карты расстояний
   (порог — середина между бумагой и краской, цветные пиксели флагов не считаются). */
import { plateSVG } from '/static/js/plate-svg.js';

const PX = 4, W = 520 * PX, H = 112 * PX;
const load = async (src) => { const im = new Image(); im.src = src; await im.decode(); return im; };

async function pixels(src, nat) {
  let im = await load(src);
  if (nat) {
    const c = document.createElement('canvas'); c.width = nat[0]; c.height = nat[1];
    const g = c.getContext('2d'); g.imageSmoothingQuality = 'high'; g.drawImage(im, 0, 0, nat[0], nat[1]); im = c;
  }
  const c = document.createElement('canvas'); c.width = W; c.height = H;
  const g = c.getContext('2d'); g.imageSmoothingQuality = 'high'; g.drawImage(im, 0, 0, W, H);
  return g.getImageData(0, 0, W, H).data;
}

// Толщина штриха в мм внутри рамки [x0, x1, y0, y1] (мм знака 520×112)
function stroke(d, [x0, x1, y0, y1]) {
  const xs = [Math.round(x0 * PX), Math.round(x1 * PX)], ys = [Math.round(y0 * PX), Math.round(y1 * PX)];
  const grey = (i) => (Math.max(d[i], d[i + 1], d[i + 2]) - Math.min(d[i], d[i + 1], d[i + 2]) > 60 ? -1 : (d[i] + d[i + 1] + d[i + 2]) / 3);
  const L = [];
  for (let y = ys[0]; y < ys[1]; y++) for (let x = xs[0]; x < xs[1]; x++) { const l = grey((y * W + x) * 4); if (l >= 0) L.push(l); }
  L.sort((a, b) => a - b);
  const mid = (L[Math.floor(L.length * .9)] + L[Math.floor(L.length * .01)]) / 2;
  const w = xs[1] - xs[0], h = ys[1] - ys[0], m = new Float32Array(w * h);
  for (let y = 0; y < h; y++) for (let x = 0; x < w; x++) { const l = grey(((y + ys[0]) * W + x + xs[0]) * 4); m[y * w + x] = l >= 0 && l < mid ? 1e9 : 0; }
  const at = (x, y) => (x < 0 || y < 0 || x >= w || y >= h ? 0 : m[y * w + x]);
  for (let y = 0; y < h; y++) for (let x = 0; x < w; x++) if (m[y * w + x]) {
    m[y * w + x] = Math.min(m[y * w + x], at(x - 1, y) + 1, at(x, y - 1) + 1, at(x - 1, y - 1) + 1.414, at(x + 1, y - 1) + 1.414);
  }
  for (let y = h - 1; y >= 0; y--) for (let x = w - 1; x >= 0; x--) if (m[y * w + x]) {
    m[y * w + x] = Math.min(m[y * w + x], at(x + 1, y) + 1, at(x, y + 1) + 1, at(x + 1, y + 1) + 1.414, at(x - 1, y + 1) + 1.414);
  }
  const ridge = [];
  for (let y = 1; y < h - 1; y++) for (let x = 1; x < w - 1; x++) {
    const v = m[y * w + x]; if (v < 2) continue;
    let top = true;
    for (let dy = -1; dy <= 1 && top; dy++) for (let dx = -1; dx <= 1; dx++) if (m[(y + dy) * w + x + dx] > v) { top = false; break; }
    if (top) ridge.push(v);
  }
  ridge.sort((a, b) => a - b);
  return (2 * ridge[Math.floor(ridge.length / 2)] - 1) / PX;
}

// Что меряем: ключ штриха в SW, страна, номер, рамка в мм
export const JOBS = [
  ['ru', 'RU', 'А150МР 97', [8, 394, 12, 100], 'RU основная строка'],
  ['ruReg', 'RU', 'А150МР 97', [400, 514, 8, 74], 'RU регион'],
  ['rus', 'RU', 'А150МР 97', [402, 468, 77, 102], 'RU «RUS»'],
  ['ua', 'UA', 'AO 7702 HM', [50, 512, 14, 104], 'UA'],
  ['by', 'BY', '4444 AT-1', [82, 512, 14, 104], 'BY'],
  ['kz', 'KZ', '777 XXX 17', [74, 232, 10, 100], 'KZ цифры «777» (фото)', 'kz_xxx'],
  ['kzLet', 'KZ', '777 XXX 17', [232, 392, 10, 100], 'KZ буквы «XXX» (фото)', 'kz_xxx'],
  ['kzReg', 'KZ', '777 XXX 17', [404, 514, 10, 100], 'KZ регион «17» (фото)', 'kz_xxx'],
];

// Замер референса и модели; fit — штрих модели, при котором замер равен референсу
export async function measureAll(jobs = JOBS, { fit = true } = {}) {
  const url = (c, d, o) => 'data:image/svg+xml;charset=utf-8,' + encodeURIComponent(plateSVG({ country: c, display: d }, { emboss: false, ...o }));
  const rows = [];
  for (const [key, c, d, box, label, refName] of jobs) {
    const r = await load(`/preview/ref/${refName ? refName + '_ref' : c.toLowerCase() + '_ref'}.png`), nat = [r.naturalWidth, r.naturalHeight];
    const ref = stroke(await pixels(r.src), box);
    const model = stroke(await pixels(url(c, d), nat), box);
    let best = null;
    if (fit) {
      let lo = 2, hi = 16;
      for (let i = 0; i < 12; i++) { const s = (lo + hi) / 2; if (stroke(await pixels(url(c, d, { sw: { [key]: s } }), nat), box) < ref) lo = s; else hi = s; }
      best = (lo + hi) / 2;
    }
    rows.push({ label, res: nat.join('×'), ref, model, fit: best });
  }
  return rows;
}
