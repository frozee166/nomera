/* Общий компонент «машина с номером» (шаг 6Б) + окна, характеристики и эффекты для магазина авто и гаража.
   renderCar(car, plate, opts) -> DOM-элемент. У элемента есть метод setPlate(plate, flash) для смены номера на лету.
   Зелёный фон картинок вырезается в canvas (chroma key), результат кешируется на сессию. */
import { api, esc } from './api.js';
import { renderPlate } from './plate.js';

export const cid = (c) => c.car_id ?? c.id;
export const TIER_ROMAN = ['', 'I', 'II', 'III', 'IV', 'V'];
const IMG_BASE = '/static/cars/';

/* ---------- Окна (свои, независимые от market.js) ---------- */
const modals = new Set();
export function openModal(html, { top = false, cls = '', onClose } = {}) {
  const el = document.createElement('div');
  el.className = `modal show${top ? ' top' : ''}${cls ? ' ' + cls : ''}`;
  el.innerHTML = html;
  document.body.append(el);
  document.body.classList.add('modal-open');
  const m = {
    el,
    close() {
      if (!modals.has(m)) return;
      modals.delete(m);
      el.remove();
      if (!document.querySelector('.modal.show')) document.body.classList.remove('modal-open');
      onClose?.();
    },
  };
  // закрытие: тап по затемнению или по любому элементу с data-x
  el.addEventListener('click', (e) => { if (e.target === el || e.target.closest('[data-x]')) m.close(); });
  modals.add(m);
  return m;
}
export const hasModals = () => modals.size > 0;
export const closeTopModal = () => { [...modals].pop()?.close(); };
export const closeAllModals = () => { [...modals].forEach((m) => m.close()); };

/* ---------- Вырезание зелёного фона ---------- */
const MAXPX = 768;          // обрабатываем в уменьшенном размере: быстрее и экономит память
const T0 = 35, T1 = 80;     // разница «зелёный минус max(красный, синий)»: до T0 пиксель целый, от T1 прозрачный
const keyed = new Map();    // адрес картинки -> Promise<объектный URL | null>

function keyImage(src) {
  if (keyed.has(src)) return keyed.get(src);
  const p = new Promise((resolve) => {
    const im = new Image();
    im.decoding = 'async';
    im.onload = () => {
      try {
        const k = Math.min(1, MAXPX / Math.max(im.naturalWidth, im.naturalHeight));
        const w = Math.max(1, Math.round(im.naturalWidth * k)), h = Math.max(1, Math.round(im.naturalHeight * k));
        const cv = document.createElement('canvas');
        cv.width = w; cv.height = h;
        const ctx = cv.getContext('2d', { willReadFrequently: true });
        ctx.drawImage(im, 0, 0, w, h);
        const data = ctx.getImageData(0, 0, w, h), px = data.data;
        for (let i = 0; i < px.length; i += 4) {
          const r = px[i], g = px[i + 1], b = px[i + 2], m = r > b ? r : b, diff = g - m;
          if (diff > T0 && g > 90) {
            if (diff >= T1) px[i + 3] = 0;
            else { px[i + 3] = Math.round(px[i + 3] * (1 - (diff - T0) / (T1 - T0))); px[i + 1] = m; }   // мягкий край + убираем зелёный ореол
          }
        }
        ctx.putImageData(data, 0, 0);
        cv.toBlob((blob) => resolve(blob ? URL.createObjectURL(blob) : null), 'image/png');
      } catch { resolve(null); }   // например, canvas «испорчен» чужим доменом
    };
    im.onerror = () => resolve(null);
    im.src = src;
  });
  keyed.set(src, p);
  return p;
}

/* ---------- Ленивый запуск: обрабатываем картинку, когда она близко к экрану ---------- */
const lazyCb = new WeakMap();
let io = null;
function lazy(el, cb) {
  if (typeof IntersectionObserver === 'undefined') return cb();
  io ??= new IntersectionObserver((es) => {
    for (const x of es) {
      if (!x.isIntersecting) continue;
      io.unobserve(x.target);
      const f = lazyCb.get(x.target); lazyCb.delete(x.target); f?.();
    }
  }, { rootMargin: '300px' });
  lazyCb.set(el, cb);
  io.observe(el);
}

/* ---------- renderCar ---------- */
export function renderCar(car, plate, opts = {}) {
  const el = document.createElement('div');
  el.className = 'cv' + (opts.cls ? ' ' + opts.cls : '');
  // API отдаёт готовый image_url (/static/cars/<файл>); запасной вариант: имя файла из каталога
  const src = car.image_url || (IMG_BASE + encodeURIComponent(car.image ?? ''));
  el.innerHTML = `<img alt="${esc(car.title)}" decoding="async" loading="lazy" draggable="false"><div class="cv-plate" hidden></div>`;
  const img = el.querySelector('img'), pl = el.querySelector('.cv-plate');

  const done = () => el.classList.add('rdy');
  img.onload = done; img.onerror = done;
  lazy(el, () => { keyImage(src).then((u) => { img.src = u || src; }); });   // не получилось вырезать: показываем как есть

  /* Номер: позиция в долях картинки, масштаб от натуральной ширины знака к целевой */
  const geo = car.plate;
  const layout = () => {
    const inner = pl.firstElementChild, W = el.clientWidth;
    if (!inner || !geo || !W) return;
    const nw = inner.offsetWidth, nh = inner.offsetHeight;
    if (!nw || !nh) return;
    const tw = geo.plate_w * W, s = tw / nw;
    pl.style.width = tw + 'px';
    pl.style.height = nh * s + 'px';
    inner.style.transform = `scale(${s})`;
  };
  const ro = typeof ResizeObserver !== 'undefined' ? new ResizeObserver(layout) : null;

  el.setPlate = (p, flash = false) => {
    ro?.disconnect();
    if (!p || !geo) { pl.hidden = true; pl.innerHTML = ''; ro?.observe(el); return; }
    pl.innerHTML = `<div class="cv-plate-in">${renderPlate(p, 'md')}</div>`;
    pl.style.left = geo.cx * 100 + '%';
    pl.style.top = geo.cy * 100 + '%';
    pl.hidden = false;
    if (ro) { ro.observe(el); ro.observe(pl.firstElementChild); } else addEventListener('resize', layout);
    layout();
    if (flash) {
      el.classList.remove('flash'); void el.offsetWidth; el.classList.add('flash');
      setTimeout(() => el.classList.remove('flash'), 900);
    }
  };
  if (plate) el.setPlate(plate); else ro?.observe(el);
  return el;
}

/* ---------- Характеристики ---------- */
const num = (v, d = 0) => Number(v).toFixed(d).replace('.', ',');
// [ключ, подпись, формат, «меньше = лучше»]
const DEFS = [
  ['power_hp', 'Мощность', (v) => `${v} л.с.`, false],
  ['t0_100_s', '0–100 км/ч', (v) => `${num(v, 1)} с`, true],
  ['t0_200_s', '0–200 км/ч', (v) => `${num(v, 1)} с`, true],
  ['vmax_kmh', 'Макс. скорость', (v) => `${v} км/ч`, false],
  ['mass_kg', 'Масса', (v) => `${v} кг`, false],
  ['torque_nm', 'Момент', (v) => `${v} Н·м`, false],
  ['cx', 'Cx', (v) => num(v, 2), false],
];
const GEAR = { mt: 'Механика', at: 'Автомат', amt: 'Робот', dct: 'Робот', cvt: 'Вариатор' };

let statsP = null;
async function loadStats() {
  const items = []; let page = 1, pages = 1;
  do {
    const d = await api('/api/cars?' + new URLSearchParams({ sort: 'price', page, per_page: 50 }));
    items.push(...(d.items || [])); pages = d.pages || 1; page++;
  } while (page <= pages && page <= 10);
  const max = {}, min = {};
  for (const [k] of DEFS) {
    const vals = items.map((c) => c.specs?.[k]).filter((v) => v != null);
    if (vals.length) { max[k] = Math.max(...vals); min[k] = Math.min(...vals); }
  }
  return { max, min };
}
// Максимумы по каталогу для полосок. Грузится один раз за сессию; при ошибке вернёт null (полоски просто не рисуются)
export function catalogStats() {
  if (!statsP) statsP = loadStats().catch(() => { statsP = null; return null; });
  return statsP;
}

// Плитки характеристик. st = результат catalogStats() или null
export function specsHtml(car, st) {
  const s = car.specs || {};
  const tiles = DEFS.map(([k, label, f, inv]) => {
    const v = s[k];
    let bar = '';
    if (v != null && st?.max?.[k]) {
      const pct = inv ? (st.min[k] / v) * 100 : (v / st.max[k]) * 100;   // время разгона: чем быстрее, тем полнее полоска
      bar = `<span class="sp-bar"><i style="width:${Math.max(4, Math.min(100, pct)).toFixed(1)}%"></i></span>`;
    }
    return `<div class="sp-t"><small>${esc(label)}</small><b>${v == null ? '—' : esc(f(v))}</b>${bar}</div>`;
  });
  const g = car.gearbox;
  const gtxt = g ? `${GEAR[g.type] || g.type || ''}${g.gears ? ' · ' + g.gears + ' ст.' : ''}` : '—';
  tiles.push(`<div class="sp-t"><small>Коробка</small><b>${esc(gtxt)}</b></div>`);
  return `<div class="sp-grid">${tiles.join('')}</div>`;
}

// Ключевые значения для карточки гаража: л.с., 0–100, макс. скорость
export function keyStatsHtml(car) {
  const s = car.specs || {};
  const p = (v, f) => (v == null ? '—' : f(v));
  return `<span><b>${esc(p(s.power_hp, String))}</b> л.с.</span>
    <span>0–100: <b>${esc(p(s.t0_100_s, (v) => num(v, 1)))}</b> с</span>
    <span><b>${esc(p(s.vmax_kmh, String))}</b> км/ч</span>`;
}

/* ---------- Эффект покупки: вспышка и конфетти из снежинок ---------- */
const FLAKE = '<svg viewBox="0 0 24 24"><path d="M12 3v18M4.2 7.5l15.6 9M4.2 16.5l15.6-9M9.5 4.5L12 6.5l2.5-2M9.5 19.5l2.5-2 2.5 2"/></svg>';
export function carBurst() {
  const el = document.createElement('div');
  el.className = 'cburst';
  let h = '<i class="cbf"></i>';
  for (let i = 0; i < 34; i++) {
    const a = Math.random() * 6.283, d = 80 + Math.random() * 200, r = Math.round(Math.random() * 360);
    h += `<b class="cbs" style="--x:${(Math.cos(a) * d).toFixed(0)}px;--y:${(Math.sin(a) * d - 50).toFixed(0)}px;--r:${r}deg;--s:${(12 + Math.random() * 16).toFixed(0)}px;--dl:${(Math.random() * 0.25).toFixed(2)}s;--c:${i % 3 ? '#ffe08a' : '#fff'}">${FLAKE}</b>`;
  }
  el.innerHTML = h;
  document.body.append(el);
  setTimeout(() => el.remove(), 1900);
}
