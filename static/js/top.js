/* Топ игроков (часть 5Б.1): вкладки «Игроки» / «Гражданские», подиум, список, «Моё место»,
   поиск игрока, блок «Как считается рейтинг» (данные из /api/info/odds).
   Шаг 7Б.1: вкладка «По дуэлям» (победы, мелко: винрейт).
   Шаг 13А: у игрока машина профиля (car, ракурс profile_car_view) и номер, установленный на неё (car_plate).
   Отдельного выбора номера для топа больше нет. */
import { $, api, esc, toast, haptic, soon } from './api.js';
import { avatarSvg } from './profile.js';
import { renderPlate, badge } from './plate.js';
import { renderCar, renderCarViewer } from './car-view.js';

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
    </div>
    <div id="tp-body"></div>
    <button class="tp-me" id="tp-me" data-act="me" hidden></button>`;
  root.addEventListener('click', onClick);
  // Крафт, апгрейд, покупка и продажа меняют очки и номера: кэш топа считаем устаревшим
  document.addEventListener('plates:changed', staleAll);
  document.addEventListener('profilecar:changed', staleAll);   // шаг 13А: машина или ракурс профиля сменились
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
  // «Моё место» — второстепенные данные: их сбой не ломает список
  const side = [];
  if (force || !fresh(mk)) side.push(api(`/api/top/me?kind=${kind}`).then((d) => put(mk, d)).catch(() => {}));

  try { await Promise.all(jobs); }
  catch (e) {
    if (my !== seq) return;
    if (get(lk)) toast(e.message); else showError(e.message);
    return;
  }
  if (my === seq) paint();
  await Promise.all(side);
  if (my === seq) paintMe();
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
  paintMe();
}

function carVisual(car, cls) {
  return car ? `<div data-car-view data-car-class="${cls}"></div>` : '';
}

function mountCarViews(root) {
  root.querySelectorAll('[data-car-view]').forEach((slot) => {
    const index = Number(slot.closest('[data-i]')?.dataset.i);
    const player = S.items[index];
    const car = player?.car;
    if (!car) return;
    slot.append(renderCar(car, player.car_plate || null,
      { cls: slot.dataset.carClass, fit: 'content', view: player.profile_car_view || undefined }));
  });
}

/* Крупный номер под машиной (шаг 12Б.1, фаза 3): только номер, установленный на машину профиля (шаг 13А).
   Нет машины или номера на ней — номера нет. Ширину задаёт обёртка .tp-bigpl, на самой машине номер мелкий. */
const shownPlate = (it) => (it.car && it.car_plate) || null;
function bigPlate(it) {
  const p = shownPlate(it);
  return p ? `<span class="tp-bigpl">${renderPlate(p, 'sm')}</span>` : '';
}

function podium(items) {
  const slot = (n) => {
    const it = items[n - 1];
    if (!it) return '<div class="pd pd-empty"></div>';
    return `<button class="pd pd-${n}" data-i="${n - 1}" ${it.is_me ? 'data-me="1"' : ''}>
      <span class="pd-ava">${avatarSvg(it.avatar)}<i class="pd-medal">${n}</i></span>
      ${it.car ? `<div class="pd-car">${carVisual(it.car, 'tp-podium-car')}</div>` : ''}
      ${bigPlate(it)}
      <span class="pd-nick"><span class="tp-nm">${esc(it.nickname)}</span>${vip(it)}</span>
      <span class="pd-val">${val(it.value, S.kind, it)}</span>
      <span class="pd-base">${n}</span></button>`;
  };
  return `<div class="podium">${slot(2)}${slot(1)}${slot(3)}</div>`;
}

function rowHtml(it, i) {
  const n = it.plates_count || 0, s = it.total_spins || 0;
  // Карточка: сверху аватар, ник, VIP, счётчики и результат; снизу машина слева и крупный номер справа
  const car = it.car || shownPlate(it)
    ? `<span class="tp-row-car">${it.car ? carVisual(it.car, 'tp-row-car-img') : '<span></span>'}
        <span class="tp-row-pl">${bigPlate(it)}${it.car ? `<small>${esc(it.car.title)}</small>` : ''}</span></span>` : '';
  return `<button class="tp-row ${it.is_me ? 'me' : ''}" data-i="${i}" ${it.is_me ? 'data-me="1"' : ''}>
    <span class="tp-pos">${it.place}</span>
    <span class="tp-row-in">
      <span class="tp-row-head">
        <span class="tp-ava">${avatarSvg(it.avatar)}</span>
        <span class="tp-main">
          <span class="tp-nick"><span class="tp-nm">${esc(it.nickname)}</span>${vip(it)}${it.is_me ? '<em class="mine">Вы</em>' : ''}</span>
          <small class="tp-sub">${fmt(n)} ${plural(n, ['номер', 'номера', 'номеров'])} · ${fmt(s)} ${plural(s, ['прокрутка', 'прокрутки', 'прокруток'])}</small>
        </span>
        <span class="tp-val">${val(it.value, S.kind, it)}</span>
      </span>${car}
    </span></button>`;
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
// Строка блокировки под ником (шаг 16): флаги приходят из GET /api/top/player/{id}
function blockLine(it) {
  if (it.blocked_by_them) return '<div class="pc-block them">Игрок вас заблокировал</div>';
  if (it.blocked_by_me) return '<div class="pc-block me">Вы заблокировали этого игрока</div>';
  return '';
}
// Карточка по публичному id (ник в истории номера и др.)
export async function openPlayerById(id, kind = 'score') {
  try { return openPlayerCard(await api(`/api/top/player/${encodeURIComponent(id)}?kind=${kind}`), kind); }
  catch (e) {   // поверх экрана истории toast не виден: показываем небольшой диалог
    const d = openModal(`<p class="pc-why">${esc(e.message)}</p><button class="btn" data-ok>Понятно</button>`);
    d.$('[data-ok]').addEventListener('click', d.close);
    return null;
  }
}
export function openPlayerCard(it, kind) {
  const k = KINDS[kind] ? kind : 'score';
  const plate = shownPlate(it);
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
    <div class="pc-blk">${blockLine(it)}</div>
    <div class="pc-lvl">Уровень ${it.level}</div>
    <div class="pc-place">Место ${fmt(it.place)} · по ${KINDS[k].label}</div>
    ${it.car ? `<div class="pc-car"></div><div class="pc-car-name">${esc(it.car.title)}</div>` : ''}
    <div class="pc-stats">${stats}</div>
    ${plate ? `<div class="pc-pl"><span class="pl-w">${renderPlate(plate, 'md')}</span></div>` : ''}
    ${it.id && !it.is_me ? '<button class="btn pc-trade" data-trade>Предложить обмен</button>' : ''}
  </div>`, it.car ? 'big' : '');   // big: карточка с машиной прокручивается на низких экранах
  // Ракурс по умолчанию — из профиля игрока; переключение здесь только локальное
  if (it.car) m.$('.pc-car').append(renderCarViewer(it.car, it.car_plate || null, { view: it.profile_car_view || undefined }));
  // В списках топа флагов блокировки нет: дочитываем карточку и показываем строку под ником
  const flags = (it.id && !it.is_me && it.blocked_by_them === undefined)
    ? api(`/api/top/player/${encodeURIComponent(it.id)}?kind=${k}`).then((full) => {
      const box = m.el.querySelector('.pc-blk'); if (box) box.innerHTML = blockLine(full);
      return full;
    }).catch(() => ({}))
    : Promise.resolve(it);
  // Кнопка обмена видна всегда; при блокировке в любую сторону окно обмена не открываем
  m.el.querySelector('[data-trade]')?.addEventListener('click', async () => {
    const f = await flags;
    const why = f.blocked_by_them ? 'Обмен недоступен: этот игрок вас заблокировал'
      : f.blocked_by_me ? 'Обмен недоступен: вы заблокировали этого игрока' : '';
    if (why) {   // небольшой диалог поверх карточки (toast оказался бы под затемнением окна)
      const d = openModal(`<p class="pc-why">${why}</p><button class="btn" data-ok>Понятно</button>`);
      d.$('[data-ok]').addEventListener('click', d.close);
      return;
    }
    m.close(); document.dispatchEvent(new CustomEvent('screen', { detail: { name: 'trades', player: { id: it.id, nickname: it.nickname, avatar: it.avatar, level: it.level }, source: 'top' } })); });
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

