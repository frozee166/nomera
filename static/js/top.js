/* Топ игроков (часть 5Б.1): вкладки «Игроки» / «Гражданские», подиум, список, «Моё место»,
   поиск игрока, выбор номера для топа, блок «Как считается рейтинг» (данные из /api/info/odds).
   Шаг 7Б.1: вкладка «По дуэлям» (победы, мелко: винрейт). */
import { $, api, esc, toast, haptic, soon } from './api.js';
import { avatarSvg } from './profile.js';
import { renderPlate, badge, flag } from './plate.js';
import { renderCar } from './car-view.js';
import { getMy, pkey } from './market.js';

const TTL = 30000;          // клиентский кэш: старше 30 секунд — обновляем при возвращении на вкладку
const LIMIT = 200;          // длина топа игроков
const CIVIL_LIMIT = 50;     // длина топа номеров
const PAGE = 20;            // сколько строк списка дорисовывать за раз при прокрутке

const KINDS = {
  score: { label: 'очкам', unit: (n) => plural(n, ['очко', 'очка', 'очков']) },
  laurels: { label: 'лаврам', unit: () => '🌿' },
  spins: { label: 'прокруткам', unit: (n) => plural(n, ['прокрутка', 'прокрутки', 'прокруток']) },
  duels: { label: 'дуэлям', unit: (n) => plural(n, ['победа', 'победы', 'побед']) },
};

const S = { mounted: false, tab: 'players', kind: 'score', shown: PAGE, items: [], civil: [], odds: null, oddsOpen: false };
const cache = new Map();    // ключ -> { ts, data }
let seq = 0, observer = null;
let carCatalog = null, carCatalogPromise = null;

/* ---------- Утилиты ---------- */
const fmt = (n) => Number(n || 0).toLocaleString('ru-RU');
function plural(n, [a, b, c]) {
  n = Math.abs(n) % 100; const m = n % 10;
  return n > 10 && n < 20 ? c : m > 1 && m < 5 ? b : m === 1 ? a : c;
}
const put = (k, data) => cache.set(k, { ts: Date.now(), data });
const get = (k) => cache.get(k)?.data;
const fresh = (k) => cache.has(k) && Date.now() - cache.get(k).ts < TTL;
const staleAll = () => cache.forEach((v) => { v.ts = 0; });
const vip = (it) => (it.is_vip ? '<span class="tp-vip">VIP</span>' : '');
// Винрейт в процентах: из побед/поражений строки топа, иначе из готового поля (доля 0–1 или проценты)
const wr = (it) => {
  if (it?.duel_wins != null) { const t = it.duel_wins + (it.duel_losses || 0); return t ? Math.round((it.duel_wins / t) * 100) : 0; }
  const w = it?.winrate ?? it?.duel_winrate;
  return w == null ? null : Math.round(w <= 1 ? w * 100 : w);
};
const val = (v, kind, it) => (kind === 'duels'
  ? `<b>${fmt(v)}</b><small>${wr(it) == null ? KINDS.duels.unit(v) : `винрейт ${wr(it)}%`}</small>`
  : `<b>${fmt(v)}</b><small>${KINDS[kind].unit(v)}</small>`);
const sk = (n) => Array.from({ length: n }, () => '<div class="tp-row sk"><i style="height:46px;width:100%"></i></div>').join('');

/* ---------- Окна (используем существующие .modal / .mcard / .mx) ---------- */
function openModal(html, cls = '', full = false) {
  const el = document.createElement('div');
  el.className = 'modal show ' + (full ? 'full' : 'top');   // full — на весь экран, как окна рынка
  el.innerHTML = `<div class="mcard ${cls}"><button class="mx" aria-label="Закрыть">×</button>${html}</div>`;
  document.body.appendChild(el);
  document.body.classList.add('modal-open');
  const close = () => {
    el.remove();
    if (!document.querySelector('.modal.show')) document.body.classList.remove('modal-open');
  };
  el.addEventListener('click', (e) => { if (e.target === el || e.target.closest('.mx')) close(); });
  return { el, close, $: (s) => el.querySelector(s) };
}

/* ---------- Каркас раздела ---------- */
export function mountTop() {
  if (S.mounted) return;
  S.mounted = true;
  const root = $('#tab-top');
  root.classList.remove('stub');
  root.innerHTML = `
    <div class="tp-head">
      <div><h1 class="h1">Топ игроков</h1><p class="tp-sub">Топ-200 коллекционеров и их достижения</p></div>
      <button class="ib tp-find" data-act="find" aria-label="Поиск игрока"><svg viewBox="0 0 24 24"><circle cx="11" cy="11" r="6.5"/><path d="M20 20l-4.2-4.2"/></svg></button>
    </div>
    <div class="tp-tabs">
      <button class="on" data-tt="players">Игроки</button>
      <button data-tt="civil">Гражданские</button>
      <button class="soon" data-tt="special">Спецномера<small>Скоро</small></button>
    </div>
    <div class="chips tp-kinds" id="tp-kinds">
      <button class="chip on" data-kind="score">По очкам</button>
      <button class="chip" data-kind="laurels">По лаврам</button>
      <button class="chip" data-kind="spins">По прокруткам</button>
      <button class="chip" data-kind="duels">По дуэлям</button>
    </div>
    <div id="tp-meta">
      <div class="tp-acc" id="tp-acc">
        <button class="tp-acc-h" data-act="rules">Как считается рейтинг<svg viewBox="0 0 24 24"><path d="M6 9l6 6 6-6"/></svg></button>
        <div class="tp-acc-b" id="tp-rules"></div>
      </div>
      <button class="tp-pick" data-act="pick" id="tp-pick"><u>Выбрать номер для топа</u></button>
    </div>
    <div id="tp-body"></div>
    <button class="tp-me" id="tp-me" data-act="me" hidden></button>`;
  root.addEventListener('click', onClick);
  // Крафт, апгрейд, покупка и продажа меняют очки и номера: кэш топа считаем устаревшим
  document.addEventListener('plates:changed', staleAll);
  // Вернулись в приложение, а вкладка «Топ» открыта — обновляем устаревшие данные
  document.addEventListener('visibilitychange', () => {
    if (!document.hidden && root.classList.contains('active')) load(false);
  });
}

// Вызывается из app.js при открытии вкладки
export function showTop() {
  mountTop();
  load(false);
}

function onClick(e) {
  const t = e.target;
  let b;
  if ((b = t.closest('[data-tt]'))) {
    const v = b.dataset.tt;
    if (v === 'special') return soon();
    if (v === S.tab) return;
    haptic.sel(); S.tab = v; S.shown = PAGE; return load(false);
  }
  if ((b = t.closest('[data-kind]'))) {
    const k = b.dataset.kind;
    if (k === S.kind) return;
    haptic.sel(); S.kind = k; S.shown = PAGE; return load(false);
  }
  if ((b = t.closest('[data-act]'))) {
    const a = b.dataset.act;
    if (a === 'find') return openSearch();
    if (a === 'pick') return openPicker();
    if (a === 'rules') return toggleRules();
    if (a === 'me') return goMe();
    if (a === 'retry') return load(true);
  }
  if ((b = t.closest('[data-i]'))) {
    const it = S.items[+b.dataset.i];
    if (it) { haptic.tap(); openPlayerCard(it, S.kind); }
  }
}

/* ---------- Загрузка с кэшем ---------- */
async function load(force) {
  const my = ++seq;
  chrome();
  if (S.tab === 'civil') {
    const k = 'civil';
    if (get(k)) paint();
    else $('#tp-body').innerHTML = `<div class="tp-list">${sk(6)}</div>`;
    if (!force && fresh(k)) return;
    try {
      const d = await api(`/api/top/plates?kind=civil&limit=${CIVIL_LIMIT}`);
      put(k, d.items || []);
      if (my === seq) paint();
    } catch (e) {
      if (my !== seq) return;
      if (get(k)) toast(e.message); else showError(e.message);
    }
    return;
  }

  const kind = S.kind, lk = `p:${kind}`, mk = `me:${kind}`;
  if (get(lk)) paint();
  else $('#tp-body').innerHTML = `<div class="tp-list">${sk(8)}</div>`;
  paintMe();

  const jobs = [];
  if (force || !fresh(lk)) {
    jobs.push(api(`/api/top?kind=${kind}&limit=${LIMIT}`).then((d) => { put(lk, d.items || []); }));
  }
  // «Моё место» и выбранный номер — второстепенные данные: их сбой не ломает список
  const side = [];
  if (force || !fresh(mk)) side.push(api(`/api/top/me?kind=${kind}`).then((d) => put(mk, d)).catch(() => {}));
  if (force || !fresh('feat')) side.push(api('/api/top/featured').then((d) => put('feat', d.featured || null)).catch(() => {}));

  try { await Promise.all(jobs); }
  catch (e) {
    if (my !== seq) return;
    if (get(lk)) toast(e.message); else showError(e.message);
    return;
  }
  if (my === seq) paint();
  await Promise.all(side);
  if (my === seq) { paintMe(); paintPick(); }
}

function showError(msg) {
  $('#tp-body').innerHTML = `<div class="empty"><b>Не получилось загрузить</b>${esc(msg)}<br><button class="btn" data-act="retry">Повторить</button></div>`;
}

/* ---------- Отрисовка ---------- */
function chrome() {
  document.querySelectorAll('#tab-top [data-tt]').forEach((b) => b.classList.toggle('on', b.dataset.tt === S.tab));
  document.querySelectorAll('#tp-kinds [data-kind]').forEach((b) => b.classList.toggle('on', b.dataset.kind === S.kind));
  $('#tp-kinds').hidden = S.tab !== 'players';
  $('#tp-meta').hidden = S.tab !== 'players';
  if (S.tab !== 'players') $('#tp-me').hidden = true;
}

function paint() {
  if (S.tab === 'civil') return paintCivil();
  const items = get(`p:${S.kind}`) || [];
  S.items = items;
  const body = $('#tp-body');
  if (!items.length) {
    body.innerHTML = S.kind === 'duels'
      ? '<div class="empty"><b>Пока пусто</b>Победите в дуэли, и вы появитесь здесь.</div>'
      : '<div class="empty"><b>Пока пусто</b>Игроки появятся здесь, как только наберут очки.</div>';
    return;
  }
  body.innerHTML = `${podium(items)}<div class="tp-list" id="tp-list"></div><div id="tp-more"></div>`;
  renderList();
  mountCarViews(body.querySelector('.podium'));
  paintMe(); paintPick();
  if (!carCatalog && items.some((item) => item.car)) loadCarCatalog(items);
}

async function loadCarCatalog(items) {
  if (!carCatalogPromise) {
    carCatalogPromise = (async () => {
      const byId = new Map();
      let page = 1, pages = 1;
      do {
        const d = await api('/api/cars?' + new URLSearchParams({ sort: 'power', page, per_page: 30 }));
        for (const car of d.items || []) byId.set(car.car_id, car);
        pages = d.pages || 1; page++;
      } while (page <= pages);
      carCatalog = byId;
      return byId;
    })().catch((error) => { carCatalogPromise = null; throw error; });
  }
  try {
    await carCatalogPromise;
    if (S.items === items && S.tab === 'players') paint();
  } catch { /* Без геометрии каталога сохраняется картинка и номер в строке. */ }
}

function carVisual(car, cls) {
  return car ? `<div data-car-view data-car-class="${cls}"></div>` : '';
}

function mountCarViews(root) {
  root.querySelectorAll('[data-car-view]').forEach((slot) => {
    const index = Number(slot.closest('[data-i]')?.dataset.i);
    const car = S.items[index]?.car;
    if (!car) return;
    const model = carCatalog?.get(car.car_id);
    const viewCar = model || { car_id: car.car_id, title: car.title, image: car.image, plate: null };
    slot.append(renderCar(viewCar, model ? car.plate : null, { cls: slot.dataset.carClass }));
    const fallback = slot.parentElement.querySelector('[data-car-fallback]');
    if (model && fallback) fallback.hidden = true;
  });
}

function podium(items) {
  const slot = (n) => {
    const it = items[n - 1];
    if (!it) return '<div class="pd pd-empty"></div>';
    return `<button class="pd pd-${n}" data-i="${n - 1}" ${it.is_me ? 'data-me="1"' : ''}>
      <span class="pd-ava">${avatarSvg(it.avatar)}<i class="pd-medal">${n}</i></span>
      <span class="pd-nick"><span class="tp-nm">${esc(it.nickname)}</span>${vip(it)}</span>
      <div class="pd-car">${it.car ? `${carVisual(it.car, 'tp-podium-car')}<span data-car-fallback>${it.car.plate ? renderPlate(it.car.plate, 'sm') : '<span class="pd-nopl">Номер не установлен</span>'}</span><small>${esc(it.car.title)}</small>` : it.featured ? renderPlate(it.featured, 'sm') : '<span class="pd-nopl">Номер не выбран</span>'}</div>
      <span class="pd-val">${val(it.value, S.kind, it)}</span>
      <span class="pd-base">${n}</span></button>`;
  };
  return `<div class="podium">${slot(2)}${slot(1)}${slot(3)}</div>`;
}

function rowHtml(it, i) {
  const n = it.plates_count || 0, s = it.total_spins || 0;
  return `<button class="tp-row ${it.is_me ? 'me' : ''}" data-i="${i}" ${it.is_me ? 'data-me="1"' : ''}>
    <span class="tp-pos">${it.place}</span>
    <span class="tp-ava">${avatarSvg(it.avatar)}</span>
    <span class="tp-main">
      <span class="tp-nick"><span class="tp-nm">${esc(it.nickname)}</span>${vip(it)}${it.is_me ? '<em class="mine">Вы</em>' : ''}</span>
      <small class="tp-sub">${fmt(n)} ${plural(n, ['номер', 'номера', 'номеров'])} · ${fmt(s)} ${plural(s, ['прокрутка', 'прокрутки', 'прокруток'])}</small>
      ${it.car ? `<div class="tp-row-car">${carVisual(it.car, 'tp-row-car-img')}<span>${it.car.plate ? renderPlate(it.car.plate, 'sm') : '<i class="tp-car-no-plate">Номер не установлен</i>'}<small>${esc(it.car.title)}</small></span></div>` : ''}
    </span>
    <span class="tp-val">${val(it.value, S.kind, it)}</span></button>`;
}

// Список с 4-го места; порциями по PAGE (подгрузка при прокрутке)
function renderList() {
  const list = $('#tp-list'), more = $('#tp-more');
  if (!list) return;
  if (observer) observer.disconnect();
  const end = Math.min(S.items.length, 3 + S.shown);
  let html = '';
  for (let i = 3; i < end; i++) html += rowHtml(S.items[i], i);
  list.innerHTML = html;
  mountCarViews(list);
  if (end >= S.items.length) return;
  observer = new IntersectionObserver((es) => {
    if (!es.some((x) => x.isIntersecting)) return;
    S.shown += PAGE;
    renderList();
  }, { rootMargin: '400px' });
  observer.observe(more);
}

function paintMe() {
  const bar = $('#tp-me');
  const d = get(`me:${S.kind}`);
  if (S.tab !== 'players' || !d || d.coming_soon || d.place == null) { bar.hidden = true; return; }
  bar.hidden = false;
  bar.innerHTML = `<span>Ваше место: <b>${fmt(d.place)}</b> · ${fmt(d.value)} ${esc(KINDS[S.kind].unit(d.value))}</span>
    <svg viewBox="0 0 24 24"><path d="M6 15l6-6 6 6"/></svg>`;
}

function paintPick() {
  const f = get('feat');
  $('#tp-pick').innerHTML = `<u>Выбрать номер для топа</u>${f ? renderPlate(f, 'sm') : ''}`;
}

function goMe() {
  haptic.tap();
  const d = get(`me:${S.kind}`);
  const idx = S.items.findIndex((x) => x.is_me);
  if (idx < 0) return toast(`Вы пока вне топ-${d?.top_limit || LIMIT}`);
  if (idx >= 3 && idx >= 3 + S.shown) { S.shown = idx - 2 + PAGE; renderList(); }
  const el = document.querySelector('#tab-top [data-me="1"]');
  if (!el) return;
  el.scrollIntoView({ behavior: 'smooth', block: 'center' });
  el.classList.add('flash');
  setTimeout(() => el.classList.remove('flash'), 1500);
}

/* ---------- Гражданские: самые редкие номера ---------- */
function paintCivil() {
  const items = get('civil') || [];
  const body = $('#tp-body');
  if (!items.length) { body.innerHTML = '<div class="empty"><b>Пока пусто</b>Редкие номера появятся здесь.</div>'; return; }
  body.innerHTML = `<div class="mk-count">Самые редкие номера в игре</div>` + items.map((p) => `
    <div class="lcard r-${esc(p.rarity)}">
      <div class="l-top">
        <span class="l-seller">${p.owner ? `<span class="tp-ava xs">${avatarSvg(p.owner.avatar)}</span> ${esc(p.owner.nickname)}` : 'Владелец неизвестен'}</span>
        <span class="tp-rank">#${p.place}</span>
      </div>
      <div class="l-plate"><span class="pl-w">${renderPlate(p, 'lg')}</span></div>
      <div class="l-meta">${badge(p.rarity)}</div>
    </div>`).join('');
}

/* ---------- Как считается рейтинг (всё из GET /api/info/odds) ---------- */
async function toggleRules() {
  const acc = $('#tp-acc');
  S.oddsOpen = !acc.classList.contains('open');
  acc.classList.toggle('open', S.oddsOpen);
  haptic.tap();
  if (!S.oddsOpen || S.odds) return;
  const box = $('#tp-rules');
  box.innerHTML = '<p>Загрузка…</p>';
  try { S.odds = await api('/api/info/odds'); renderRules(); }
  catch (e) { box.innerHTML = `<p>${esc(e.message)}</p>`; }
}

function renderRules() {
  const o = S.odds, pts = o.top?.score_points || {};
  const rows = (o.rarities || []).map((r) => {
    const p = r.score_points ?? pts[r.id];
    return p == null ? '' : `<div class="tp-pt">${badge(r.id)}<b>+${fmt(p)}</b></div>`;
  }).join('');
  $('#tp-rules').innerHTML = `
    <p>Очки — это сумма очков за все ваши номера. Чем номер реже, тем больше очков он приносит.</p>
    <div class="tp-pts">${rows}</div>
    ${o.top?.note ? `<p>${esc(o.top.note)}</p>` : ''}
    <p>«По лаврам» — текущий баланс лавров, «По прокруткам» — сколько раз вы крутили, «По дуэлям» — число побед в дуэлях.</p>`;
}

/* ---------- Карточка игрока ---------- */
function openPlayerCard(it, kind) {
  const k = KINDS[kind] ? kind : 'score';
  const st = (label, v, on) => `<div class="pc-st ${on ? 'on' : ''}"><b>${fmt(v)}</b><small>${label}</small></div>`;
  const stats = [
    st('Очки', it.score, k === 'score'),
    k === 'laurels' ? st('Лавры', it.value, true) : '',
    k === 'duels' ? st('Побед в дуэлях', it.value, true) : '',
    st('Прокруток', it.total_spins, k === 'spins'),
    st('Номеров', it.plates_count, false),
  ].join('');
  const m = openModal(`<div class="pc">
    <div class="pc-ava">${avatarSvg(it.avatar)}</div>
    <div class="pc-nick">${esc(it.nickname)}${vip(it)}</div>
    <div class="pc-lvl">Уровень ${it.level}</div>
    <div class="pc-place">Место ${fmt(it.place)} · по ${KINDS[k].label}</div>
    <div class="pc-stats">${stats}</div>
    <div class="pc-pl">${it.featured ? `<span class="pl-w">${renderPlate(it.featured, 'md')}</span>` : '<span class="pc-no">Номер не выбран</span>'}</div>
    ${it.id && !it.is_me ? '<button class="btn pc-trade" data-trade>Предложить обмен</button>' : ''}
  </div>`);
  m.el.querySelector('[data-trade]')?.addEventListener('click', () => { m.close(); document.dispatchEvent(new CustomEvent('screen', { detail: { name: 'trades', player: { id: it.id, nickname: it.nickname, avatar: it.avatar, level: it.level }, source: 'top' } })); });
  return m;
}

/* ---------- Поиск игрока ---------- */
function openSearch() {
  const m = openModal(`<div class="mt">Поиск игрока</div>
    <input class="search" id="sr-q" maxlength="16" placeholder="Ник игрока" autocomplete="off" spellcheck="false">
    <div class="sr-res" id="sr-res"><div class="hint">Введите начало ника.</div></div>`, 'big');
  const input = m.$('#sr-q'), box = m.$('#sr-res');
  let timer, token = 0, found = [];
  const run = async () => {
    const q = input.value.trim(), my = ++token;
    if (!q) { box.innerHTML = '<div class="hint">Введите начало ника.</div>'; return; }
    try {
      const d = await api('/api/top/search?q=' + encodeURIComponent(q));
      if (my !== token) return;
      found = d.items || [];
      box.innerHTML = found.length ? found.map((it, i) => `
        <button class="tp-row" data-s="${i}">
          <span class="tp-ava">${avatarSvg(it.avatar)}</span>
          <span class="tp-main"><span class="tp-nick"><span class="tp-nm">${esc(it.nickname)}</span>${vip(it)}${it.is_me ? '<em class="mine">Вы</em>' : ''}</span></span>
          <span class="tp-val"><b>#${fmt(it.place)}</b><small>по очкам</small></span>
        </button>`).join('') : '<div class="hint">Никого не нашли.</div>';
    } catch (e) {
      if (my === token) box.innerHTML = `<div class="hint">${esc(e.message)}</div>`;
    }
  };
  input.addEventListener('input', () => { clearTimeout(timer); timer = setTimeout(run, 350); });
  box.addEventListener('click', (e) => {
    const b = e.target.closest('[data-s]'); if (!b) return;
    const it = found[+b.dataset.s]; if (it) { haptic.tap(); openPlayerCard(it, 'score'); }
  });
  setTimeout(() => input.focus(), 60);
}

/* ---------- Выбор номера для топа ---------- */
// Склад: GET /api/inventory (страницы, поиск q), что выставлено на рынок — getMy() из market.js
const PK_PER_PAGE = 24;

async function openPicker() {
  const m = openModal(`<div class="mt">Номер для топа</div>
    <div class="hint pk-note">Номера, выставленные на рынок, выбрать нельзя.</div>
    <input class="search" id="pk-q" placeholder="Поиск по номеру" autocomplete="off" spellcheck="false">
    <div class="sgrid" id="pk-grid"></div><div id="pk-empty"></div>
    <button class="btn ghost" id="pk-more" hidden>Показать ещё</button>
    <button class="btn ghost" id="pk-clear" hidden>Убрать номер из топа</button>`, 'big', true);
  const grid = m.$('#pk-grid'), empty = m.$('#pk-empty'), more = m.$('#pk-more'), clr = m.$('#pk-clear');
  const P = { q: '', page: 0, pages: 1, items: [], total: null, listed: new Set(), req: 0, loading: false, busy: false };

  if (!fresh('feat')) { try { put('feat', (await api('/api/top/featured')).featured || null); } catch { /* не критично */ } }
  const cur = () => get('feat');
  clr.hidden = !cur();

  const cell = (p, i) => {
    const on = P.listed.has(pkey(p.country, p.display));
    const f = cur(), sel = f && f.country === p.country && f.display === p.display;
    return `<button class="scell r-${esc(p.rarity)} ${on ? 'off' : ''} ${sel ? 'sel' : ''}" data-k="${i}">
      <span class="pl-w">${renderPlate(p, 'sm')}</span>
      <span class="im"><span>${badge(p.rarity)}</span><span>${flag(p.country)}${esc(p.country)}</span></span>${on ? '<small class="onm">На рынке</small>' : ''}</button>`;
  };

  async function fetchPage(reset) {
    if (reset) { P.page = 0; P.pages = 1; P.items = []; grid.innerHTML = ''; empty.innerHTML = '<div class="empty slim">Загрузка…</div>'; more.hidden = true; }
    else if (P.loading || P.page >= P.pages) return;
    const my = ++P.req; P.loading = true;
    try {
      const qs = new URLSearchParams({ page: P.page + 1, per_page: PK_PER_PAGE });
      if (P.q) qs.set('q', P.q);
      const [d] = await Promise.all([api('/api/inventory?' + qs), reset ? getMy().then((r) => {
        P.listed = new Set((r.listings || []).map((l) => pkey(l.country, l.display)));
      }).catch(() => {}) : null]);
      if (my !== P.req) return;
      const from = P.items.length;
      P.page = d.page; P.pages = d.pages; P.items.push(...d.items);
      if (!P.q && d.counts) P.total = d.counts.total;
      grid.insertAdjacentHTML('beforeend', d.items.map((p, k) => cell(p, from + k)).join(''));
      more.hidden = P.page >= P.pages;
      empty.innerHTML = P.items.length ? '' : (P.total === 0 && !P.q
        ? '<div class="empty slim"><b>Склад пуст</b>Прокрутите номер — и выберите его для топа.</div>'
        : '<div class="empty slim"><b>Ничего не найдено</b>Измените запрос</div>');
    } catch (e) {
      if (my === P.req) { empty.innerHTML = `<div class="empty slim">${esc(e.message)}</div>`; }
    } finally { if (my === P.req) P.loading = false; }
  }

  let t;
  m.$('#pk-q').addEventListener('input', (e) => { clearTimeout(t); const v = e.target.value.trim(); t = setTimeout(() => { P.q = v; fetchPage(true); }, 400); });
  more.onclick = () => fetchPage(false);

  const save = async (payload, okText) => {
    if (P.busy) return; P.busy = true;
    try {
      const r = await api('/api/top/featured', { method: 'POST', body: payload });
      put('feat', r.featured || null);
      staleAll();
      haptic.ok(); toast(okText);
      m.close();
      load(true);
    } catch (e) { haptic.err(); toast(e.message); }
    finally { P.busy = false; }
  };
  grid.addEventListener('click', (e) => {
    const c = e.target.closest('[data-k]'); if (!c) return;
    const p = P.items[+c.dataset.k]; if (!p) return;
    if (P.listed.has(pkey(p.country, p.display))) { haptic.err(); return toast('Номер выставлен на рынок. Сначала снимите его с продажи.'); }
    save({ country: p.country, display: p.display }, 'Номер выбран для топа');
  });
  clr.onclick = () => save({ display: '' }, 'Номер убран из топа');
  fetchPage(true);
}
