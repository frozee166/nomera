/* Общий компонент «машина с номером» (шаг 6Б) + окна, характеристики и эффекты для магазина авто и гаража.
   renderCar(car, plate, opts) -> DOM-элемент. У элемента есть метод setPlate(plate, flash) для смены номера на лету.
   Если у машины есть views (шаг 12Б), номер встаёт по четырёхугольнику вида (opts.view: front | rear | angle),
   а renderCarViewer добавляет переключатель видов. Без views работает прежний путь по car.plate.
   opts.fit = 'content' (крупные места, топ): машина масштабируется по рамке view.content (непрозрачная часть
   картинки) так, чтобы занять около 90% ширины контейнера; без него сцена вписывается целиком.
   Картинки машин: WebP с прозрачным фоном, обычный <img> с ленивой загрузкой и скелетоном (класс .rdy ставится по загрузке). */
import { api, esc } from './api.js';
import { renderPlate } from './plate.js';
import { plateFit } from './quad.js';

export const cid = (c) => c.car_id ?? c.id;
export const TIER_ROMAN = ['', 'I', 'II', 'III', 'IV', 'V'];
const IMG_BASE = '/static/cars/';
/* Номер на машине (все места: профиль, топ, гараж, магазин, дуэли). Знак всегда рисуется полным (md, с тиснением)
   и масштабируется вниз; вариант выбирается по ширине номера на экране и меняется при смене размера:
   от FULL_PX — обычный знак; от COMPACT_MIN_PX до FULL_PX — компактный (блок страны крупнее ГОСТ, «RUS» и флаг видны);
   меньше COMPACT_MIN_PX (топ, дуэли) — снова обычный знак по ГОСТ, уменьшенный целиком, как на фото: мелкие детали
   сливаются сглаживанием. У машины с видами вариант общий для всех видов (по виду спереди), чтобы при смене вида
   знак не менял облик. Упрощённого знака без флага больше нет (шаг 13А). */
const FULL_PX = 140, COMPACT_MIN_PX = 50;
const FILL_W = .9, FILL_H = .92;   // доля контейнера, которую занимает машина при opts.fit = 'content'
const sizeKey = (screenW) => (screenW >= FULL_PX || screenW < COMPACT_MIN_PX ? 'md' : 'mdc');
function plateVariant(inner, plate, want) {
  if (inner.dataset.size === want) return;
  inner.dataset.size = want;
  inner.innerHTML = renderPlate(plate, 'md', { compact: want === 'mdc' });
}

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

/* Стек экранов-окон (шаг 17): профиль игрока и история номера открываются поверх друг друга.
   Ключ — что показывает окно (player:ID, plate:RU:KEY). Если такое окно уже открыто ниже,
   новое не создаём, а закрываем всё, что над ним: так «Назад» не ходит по кругу
   (история → профиль → история того же номера = возврат к первой истории). */
const stacked = [];   // [{ key, m }] снизу вверх
export function openStacked(key, open) {
  for (let i = stacked.length - 1; i >= 0; i--) if (!modals.has(stacked[i].m)) stacked.splice(i, 1);
  const at = stacked.findIndex((s) => s.key === key);
  if (at >= 0) {
    const target = stacked[at].m;
    while (modals.size && [...modals].pop() !== target) closeTopModal();
    stacked.length = at + 1;
    return target;
  }
  const m = open();
  if (m) stacked.push({ key, m });
  return m;
}

/* ---------- renderCar ---------- */
export function renderCar(car, plate, opts = {}) {
  if (car.views?.front) return renderViews(car, plate, opts);
  const el = document.createElement('div');
  el.className = 'cv' + (opts.cls ? ' ' + opts.cls : '');
  // API отдаёт готовый image_url (/static/cars/<файл>); запасной вариант: имя файла из каталога
  const src = car.image_url || (IMG_BASE + encodeURIComponent(car.image ?? ''));
  el.innerHTML = `<img alt="${esc(car.title)}" width="512" height="512" decoding="async" loading="lazy" draggable="false"><div class="cv-plate" hidden></div>`;
  const img = el.querySelector('img'), pl = el.querySelector('.cv-plate');

  const done = () => el.classList.add('rdy');   // скелетон скрывается, когда картинка загружена (или не загрузилась)
  img.onload = done; img.onerror = done;
  img.src = src;

  /* Номер: позиция в долях картинки, масштаб от натуральной ширины знака к целевой */
  const geo = car.plate;
  let curPlate = null;
  const layout = () => {
    const inner = pl.firstElementChild, W = el.clientWidth;
    if (!inner || !geo || !W) return;
    const nw = inner.offsetWidth, nh = inner.offsetHeight;
    if (!nw || !nh) return;
    const tw = geo.plate_w * W, s = tw / nw;
    if (inner.dataset.size !== sizeKey(tw)) { plateVariant(inner, curPlate, sizeKey(tw)); return layout(); }
    pl.style.width = tw + 'px';
    pl.style.height = nh * s + 'px';
    inner.style.transform = `scale(${s})`;
  };
  const ro = typeof ResizeObserver !== 'undefined' ? new ResizeObserver(layout) : null;

  el.setPlate = (p, flash = false) => {
    ro?.disconnect();
    if (!p || !geo) { pl.hidden = true; pl.innerHTML = ''; ro?.observe(el); return; }
    curPlate = p;
    pl.innerHTML = `<div class="cv-plate-in" data-size="md">${renderPlate(p, 'md')}</div>`;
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

/* ---------- Машина с видами (шаг 12Б) ---------- */
export const VIEW_LABELS = { front: 'Спереди', rear: 'Сзади', angle: 'Под углом' };

// Один ResizeObserver на все машины. Узел, который был на странице и исчез, перестаёт отслеживаться
const watched = new WeakMap();   // узел -> { layout, seen }
const sizes = typeof ResizeObserver !== 'undefined' ? new ResizeObserver((entries) => {
  const run = new Set();
  for (const { target } of entries) {
    const w = watched.get(target);
    if (!w) continue;
    if (target.isConnected) { w.seen = true; run.add(w.layout); } else if (w.seen) unwatch(target);
  }
  run.forEach((layout) => layout());
}) : null;
function watch(node, layout) {
  if (!sizes) return;
  watched.set(node, { layout, seen: false });
  sizes.observe(node);
}
function unwatch(node) {
  sizes?.unobserve(node);
  watched.delete(node);
}

const idle = (fn) => (window.requestIdleCallback ? window.requestIdleCallback(fn, { timeout: 2000 }) : setTimeout(fn, 300));

// Пропорции контейнера для машины по рамке content: рамка занимает FILL_W × FILL_H контейнера
function contentAspect(view) {
  const [x0, y0, x1, y1] = view.content, [w, h] = view.size;
  return `${((x1 - x0) * w / FILL_W).toFixed(1)} / ${((y1 - y0) * h / FILL_H).toFixed(1)}`;
}

/* Каждый вид — «сцена» натурального размера картинки (view.size): в ней картинка и номер,
   натянутый на view.quad. Сцена целиком масштабируется под контейнер; контейнер держит
   пропорции front, поэтому при переключении ничего не прыгает. */
function renderViews(car, plate, opts) {
  const views = car.views;
  const names = Object.keys(VIEW_LABELS).filter((n) => views[n]);
  const el = document.createElement('div');
  el.className = 'cv cv2' + (opts.cls ? ' ' + opts.cls : '');
  const byContent = opts.fit === 'content' && views.front.content;
  // Контейнер держит пропорции front (по рамке машины, если byContent), поэтому при переключении видов ничего не прыгает
  el.style.aspectRatio = byContent ? contentAspect(views.front) : `${views.front.size[0]} / ${views.front.size[1]}`;
  if (byContent) el.classList.add('cv-fit');

  const scenes = new Map();   // имя вида -> { node, ready }
  let current = plate || null;
  let want = views[opts.view] ? opts.view : 'front';
  let shown = want;

  // масштаб и сдвиг сцены вида в контейнере W×H
  function sceneFit(name, W, H) {
    const view = views[name], [w, h] = view.size;
    let s = Math.min(W / w, H / h), tx = (W - w * s) / 2, ty = (H - h * s) / 2;
    if (byContent && view.content) {
      const [x0, y0, x1, y1] = view.content;
      s = Math.min(FILL_W * W / ((x1 - x0) * w), FILL_H * H / ((y1 - y0) * h));
      tx = W / 2 - (x0 + x1) / 2 * w * s;
      ty = H / 2 - (y0 + y1) / 2 * h * s;
    }
    return { s, tx, ty };
  }
  // ширина номера на экране в виде name: доля верхней стороны места, которую занимает номер
  function plateScreenW(name, W, H, nw, nh) {
    const view = views[name], [w, h] = view.size, { s } = sceneFit(name, W, H);
    const quad = view.quad.map(([x, y]) => [x * w, y * h]);
    const fit = plateFit(nw, nh, quad, { foreshortened: name === 'angle' });
    return Math.hypot(quad[1][0] - quad[0][0], quad[1][1] - quad[0][1]) * s * (nw / fit.w);
  }

  function layoutScene(name) {
    const W = el.clientWidth, H = el.clientHeight, { node } = scenes.get(name);
    if (!W || !H) return;
    const view = views[name], [w, h] = view.size, { s, tx, ty } = sceneFit(name, W, H);
    node.style.transform = `translate(${tx}px, ${ty}px) scale(${s})`;
    const box = node.querySelector('.cv-q'), inner = box?.firstElementChild;
    if (!inner) return;
    const nw = inner.offsetWidth, nh = inner.offsetHeight;
    if (!nw || !nh) return;
    const quad = view.quad.map(([x, y]) => [x * w, y * h]);
    const fit = plateFit(nw, nh, quad, { foreshortened: name === 'angle' });
    // вариант знака — по ширине номера вида спереди (общий для всех видов)
    const key = sizeKey(plateScreenW('front', W, H, nw, nh));
    if (inner.dataset.size !== key) { plateVariant(inner, current, key); return layoutScene(name); }
    box.style.width = fit.w + 'px';
    box.style.height = fit.h + 'px';
    box.style.transform = fit.transform;
    inner.style.left = fit.left + 'px';
    inner.style.top = fit.top + 'px';
  }
  const layout = () => scenes.forEach((_, name) => layoutScene(name));

  function paintPlate(name) {
    const { node } = scenes.get(name);
    const old = node.querySelector('.cv-q');
    if (old) { unwatch(old.firstElementChild); old.remove(); }
    if (!current) return;
    node.insertAdjacentHTML('beforeend', `<div class="cv-q"><div class="cv-plate-in" data-size="md">${renderPlate(current, 'md')}</div></div>`);
    watch(node.querySelector('.cv-plate-in'), layout);   // шрифт номера может догрузиться позже
    layoutScene(name);
  }

  function ensure(name, lazy = false) {
    if (scenes.has(name)) return scenes.get(name);
    const view = views[name];
    const node = document.createElement('div');
    node.className = 'cv-scene';
    node.dataset.view = name;
    node.style.width = view.size[0] + 'px';
    node.style.height = view.size[1] + 'px';
    node.innerHTML = `<img alt="${esc(car.title)}" decoding="async" draggable="false"${lazy ? ' loading="lazy"' : ''}>`;
    const img = node.firstElementChild;
    const ready = new Promise((resolve) => { img.onload = () => resolve(true); img.onerror = () => resolve(false); });
    img.src = view.image_url;
    el.append(node);
    const scene = { node, ready };
    scenes.set(name, scene);
    paintPlate(name);
    layoutScene(name);
    return scene;
  }

  const show = (name) => {
    shown = name;
    scenes.forEach(({ node }, n) => node.classList.toggle('on', n === name));
  };

  const first = ensure(want, true);
  show(want);
  first.ready.then(() => el.classList.add('rdy'));   // скелетон скрывается и при ошибке загрузки

  el.views = names;
  el.view = () => want;
  // Быстрые нажатия: показывается только последний выбранный вид, и только когда он загрузился
  el.setView = (name) => {
    if (!views[name]) return;
    want = name;
    const scene = ensure(name);
    scene.ready.then((ok) => {
      if (want !== name) return;
      if (ok) { show(name); el.classList.add('rdy'); el.dispatchEvent(new CustomEvent('viewchange', { detail: name })); return; }
      if (name === shown) return;
      scenes.delete(name); scene.node.remove();   // следующее нажатие попробует загрузить снова
      want = shown;
      el.dispatchEvent(new CustomEvent('viewfail'));
    });
  };
  el.preloadViews = () => first.ready.then(() => idle(() => names.forEach((n) => ensure(n))));
  el.relayout = layout;
  el.setPlate = (p, flash = false) => {
    current = p || null;
    scenes.forEach((_, name) => paintPlate(name));
    if (flash && current) {
      el.classList.remove('flash'); void el.offsetWidth; el.classList.add('flash');
      setTimeout(() => el.classList.remove('flash'), 900);
    }
  };
  watch(el, layout);
  if (!sizes) { requestAnimationFrame(layout); addEventListener('resize', layout); }
  return el;
}

/* Крупный показ машины: renderCar и переключатель видов под ней (если видов два и больше).
   Звук нажатия на кнопку приложение проигрывает само (app.js). */
export function renderCarViewer(car, plate, opts = {}) {
  const box = document.createElement('div');
  box.className = 'cvw';
  const carEl = renderCar(car, plate, { fit: 'content', ...opts });
  box.append(carEl);
  box.setPlate = (p, flash) => carEl.setPlate(p, flash);
  box.view = () => carEl.view?.() ?? 'front';
  if (!(carEl.views?.length > 1)) return box;

  const seg = document.createElement('div');
  seg.className = 'cv-seg';
  seg.setAttribute('role', 'group');
  seg.setAttribute('aria-label', 'Вид машины');
  seg.innerHTML = carEl.views.map((n) => `<button type="button" data-view="${n}">${VIEW_LABELS[n]}</button>`).join('');
  const mark = () => seg.querySelectorAll('button').forEach((b) => b.setAttribute('aria-pressed', String(b.dataset.view === carEl.view())));
  seg.addEventListener('click', (e) => {
    const b = e.target.closest('[data-view]');
    if (!b) return;
    e.stopPropagation();
    carEl.setView(b.dataset.view);
    mark();
  });
  carEl.addEventListener('viewfail', mark);
  // opts.onView(name): вид сменён нажатием и картинка показана (шаг 13А: «Моя машина» сохраняет ракурс)
  if (opts.onView) carEl.addEventListener('viewchange', (e) => opts.onView(e.detail));
  mark();
  box.append(seg);
  carEl.preloadViews();
  return box;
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

/* ---------- Эффект покупки/победы: вспышка и конфетти из снежинок ---------- */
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
