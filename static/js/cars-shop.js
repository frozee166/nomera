/* Магазин авто (шаг 6Б). Открывается как экран внутри «Ещё»: openCarShop(box) / closeCarShop().
   API: GET /api/cars?q=&tier=&sort=&page=, GET /api/cars/{id}, POST /api/cars/buy. */
import { $, api, esc, toast, haptic } from './api.js';
import { applySpin, state } from './profile.js';
import { renderCar, renderCarViewer, openModal, closeAllModals, specsHtml, catalogStats, carBurst, cid, TIER_ROMAN } from './car-view.js';
import { sfx } from './sound.js';

const PER = 12;
const CONFIRM_DELAY = 1500;   // кнопка покупки в окне подтверждения активна через 1,5 с
const LAU = '🌿';
const SORTS = [['price', 'Цена'], ['power', 'Мощность'], ['name', 'Название']];
const bal = () => state.profile?.laurels ?? 0;

const S = { box: null, q: '', tier: 0, sort: 'price', page: 0, pages: 1, total: 0, items: [], loading: false, req: 0, obs: null, busy: false, timer: 0 };

/* ---------- Вход / выход ---------- */
export function openCarShop(box) {
  clearTimeout(S.timer); S.obs?.disconnect();
  Object.assign(S, { box, q: '', tier: 0, sort: 'price', page: 0, pages: 1, total: 0, items: [], loading: false, req: 0, obs: null, busy: false });
  catalogStats();   // заранее греем максимумы для полосок
  box.innerHTML = `<div class="cs">
    <div class="cs-head">
      <div><h1 class="h1 sm">Магазин авто</h1><p class="sub-p">Коллекция легенд для вашего гаража.</p></div>
      <div class="cs-bal" id="cs-bal"></div>
    </div>
    <input class="search" id="cs-q" placeholder="Поиск по названию" autocomplete="off" spellcheck="false" maxlength="40">
    <div class="cs-lab">Класс</div>
    <div class="chips" id="cs-t"></div>
    <div class="cs-lab">Сортировка</div>
    <div class="cflt" id="cs-s"></div>
    <div class="cs-count" id="cs-count"></div>
    <div class="cs-grid" id="cs-grid"></div>
    <div id="cs-empty"></div>
    <div id="cs-more"></div>
  </div>`;
  paintBal(); paintFilters();

  $('#cs-q', box).oninput = (e) => {
    clearTimeout(S.timer);
    const v = e.target.value;
    S.timer = setTimeout(() => { S.q = v; load(true); }, 350);
  };
  $('#cs-t', box).onclick = (e) => {
    const b = e.target.closest('[data-t]'); if (!b) return;
    const t = +b.dataset.t; if (t === S.tier) return;
    haptic.sel(); S.tier = t; paintFilters(); load(true);
  };
  $('#cs-s', box).onclick = (e) => {
    const b = e.target.closest('[data-s]'); if (!b || b.dataset.s === S.sort) return;
    haptic.sel(); S.sort = b.dataset.s; paintFilters(); load(true);
  };
  $('#cs-grid', box).onclick = (e) => {
    const c = e.target.closest('.cs-card'); if (!c) return;
    const it = S.items.find((x) => String(cid(x)) === c.dataset.id);
    if (it) { haptic.tap(); openCar(it); }
  };
  load(true);
}

export function closeCarShop() {
  clearTimeout(S.timer); S.obs?.disconnect(); S.obs = null;
  S.box = null; S.req++; S.loading = false;
  closeAllModals();
}

/* ---------- Шапка и фильтры ---------- */
function paintBal() {
  const el = S.box && $('#cs-bal', S.box);
  if (el) el.innerHTML = `${LAU} <b>${esc(bal())}</b>`;
}
function paintFilters() {
  $('#cs-t', S.box).innerHTML = [0, 1, 2, 3, 4, 5].map((t) => t
    ? `<button class="chip t-${t} ${S.tier === t ? 'on' : ''}" data-t="${t}"><i class="dot"></i>${TIER_ROMAN[t]}</button>`
    : `<button class="chip ${!S.tier ? 'on' : ''}" data-t="0">Все</button>`).join('');
  $('#cs-s', S.box).innerHTML = SORTS.map(([k, n]) => `<button class="${S.sort === k ? 'on' : ''}" data-s="${k}">${esc(n)}</button>`).join('');
}

/* ---------- Список ---------- */
const skeleton = () => Array.from({ length: 6 }, () =>
  '<div class="cs-card sk t-1"><i style="width:100%;aspect-ratio:1"></i><i style="height:14px;width:80%;margin-top:8px"></i><i style="height:11px;width:55%;margin-top:5px"></i><i style="height:16px;width:40%;margin-top:7px"></i></div>').join('');

function card(it) {
  const b = document.createElement('button');
  b.className = `cs-card t-${esc(it.tier)}`;
  b.dataset.id = cid(it);
  b.innerHTML = `<span class="cs-img"></span>
    <span class="cs-name">${esc(it.title)}</span>
    <span class="cs-sub">${esc(it.subtitle)}</span>
    <span class="cs-price">${LAU} ${esc(it.price)}</span>`;
  const box = b.querySelector('.cs-img');
  box.append(renderCar(it, null));
  if (it.owned) box.insertAdjacentHTML('beforeend', '<i class="cs-own">✓ В гараже</i>');
  return b;
}

function markOwned(id) {
  const it = S.items.find((x) => cid(x) === id); if (it) it.owned = true;
  const b = S.box?.querySelector(`.cs-card[data-id="${id}"]`);
  if (b && !b.querySelector('.cs-own')) b.querySelector('.cs-img').insertAdjacentHTML('beforeend', '<i class="cs-own">✓ В гараже</i>');
}

async function load(reset) {
  const box = S.box; if (!box) return;
  if (reset) {
    S.items = []; S.page = 0; S.pages = 1; S.req++; S.loading = false;
    S.obs?.disconnect();
    $('#cs-grid', box).innerHTML = skeleton();
    $('#cs-empty', box).innerHTML = '';
    $('#cs-count', box).innerHTML = '';
  } else if (S.loading || S.page >= S.pages) return;
  const my = S.req; S.loading = true;
  try {
    const p = new URLSearchParams({ sort: S.sort, page: S.page + 1, per_page: PER });
    if (S.q.trim()) p.set('q', S.q.trim());
    if (S.tier) p.set('tier', S.tier);
    const d = await api('/api/cars?' + p);
    if (my !== S.req || S.box !== box) return;
    if (d.laurels !== undefined) { applySpin({ laurels: d.laurels }); paintBal(); }
    const grid = $('#cs-grid', box);
    if (S.page === 0) grid.innerHTML = '';
    S.page = d.page; S.pages = d.pages; S.total = d.total;
    const frag = document.createDocumentFragment();
    for (const it of d.items || []) { S.items.push(it); frag.append(card(it)); }
    grid.append(frag);
    $('#cs-count', box).innerHTML = S.total ? `Найдено: <b>${esc(S.total)}</b>` : '';
    $('#cs-empty', box).innerHTML = S.items.length ? '' : '<div class="empty slim"><b>Ничего не найдено</b>Измените запрос или фильтры</div>';
    arm();
  } catch (e) {
    if (my === S.req && S.box === box) {
      toast(e.message);
      if (!S.items.length) {
        $('#cs-grid', box).innerHTML = '';
        $('#cs-empty', box).innerHTML = `<div class="empty slim"><b>Не удалось загрузить</b>${esc(e.message)}<br><button class="btn" id="cs-retry">Повторить</button></div>`;
        $('#cs-retry', box).onclick = () => load(true);
      }
    }
  } finally { if (my === S.req) S.loading = false; }
}

function arm() {   // подгрузка при прокрутке: следим за пустым блоком под списком
  S.obs?.disconnect();
  if (!S.box || S.page >= S.pages) return;
  S.obs = new IntersectionObserver((es) => { if (es.some((x) => x.isIntersecting)) load(false); }, { rootMargin: '500px' });
  S.obs.observe($('#cs-more', S.box));
}

/* ---------- Окно машины ---------- */
function openCar(it) {
  const id = cid(it);
  let car = it, st = null;
  const m = openModal(`<div class="mcard big cw t-${esc(it.tier)}">
    <button class="mx" data-x aria-label="Закрыть">×</button>
    <div class="cw-img"></div>
    <div class="cw-title"><b>${esc(it.title)}</b><small>${esc(it.subtitle)}</small></div>
    <div class="cw-meta" id="cw-meta"></div>
    <div id="cw-specs"></div>
    <div class="cw-buy" id="cw-buy"></div></div>`);
  const q = (s) => m.el.querySelector(s);
  q('.cw-img').append(renderCarViewer(it, null));

  const paintMeta = () => {
    q('#cw-meta').innerHTML = `<span class="cw-tier">Класс ${esc(TIER_ROMAN[car.tier] ?? car.tier)}</span>
      <span class="cs-price">${LAU} ${esc(car.price)}${car.owned ? '<i class="cs-own in">✓ В гараже</i>' : ''}</span>`;
  };
  const paintSpecs = () => { q('#cw-specs').innerHTML = specsHtml(car, st); };
  const paintBuy = () => {
    const price = car.price, have = bal();
    q('#cw-buy').innerHTML = car.owned
      ? '<button class="btn off" disabled>Уже в гараже</button>'
      : have < price
        ? `<button class="btn off" disabled>Купить за ${esc(price)} лавров</button><div class="lack">Не хватает ${esc(price - have)}</div>`
        : `<button class="btn" id="cw-go">Купить за ${esc(price)} лавров</button>`;
  };
  paintMeta(); paintSpecs(); paintBuy();
  q('#cw-buy').onclick = (e) => { if (e.target.closest('#cw-go') && !S.busy) confirmBuy(); };

  catalogStats().then((s) => { st = s; if (s && m.el.isConnected) paintSpecs(); });
  // свежая карточка и баланс с сервера
  api('/api/cars/' + id).then((d) => {
    if (d.laurels !== undefined) { applySpin({ laurels: d.laurels }); paintBal(); }
    if (d.car?.owned) markOwned(id);
    if (!m.el.isConnected) return;
    car = d.car; paintMeta(); paintSpecs(); paintBuy();
  }).catch((e) => { if (m.el.isConnected) toast(e.message); });

  function confirmBuy() {
    const c = car;
    const cm = openModal(`<div class="mcard gold"><button class="mx" data-x aria-label="Закрыть">×</button>
      <div class="mt">Купить ${esc(c.title)} за ${esc(c.price)} лавров?</div>
      <p class="ask dim">После покупки останется: <b>${esc(Math.max(0, bal() - c.price))}</b> ${LAU}</p>
      <div class="mb2"><button class="btn ghost" data-x>Отмена</button><button class="btn" id="cs-buy" disabled>Купить</button></div></div>`, { top: true });
    const go = cm.el.querySelector('#cs-buy');
    setTimeout(() => { if (go.isConnected && !S.busy) go.disabled = false; }, CONFIRM_DELAY);
    go.onclick = () => { if (!go.disabled) buy(c, cm, go); };
  }

  async function buy(c, cm, go) {
    if (S.busy) return;
    S.busy = true; go.disabled = true;
    try {
      const r = await api('/api/cars/buy', { method: 'POST', body: { car_id: cid(c) } });
      cm.close();
      applySpin({ laurels: r.laurels }); paintBal();
      c.owned = true; car.owned = true; markOwned(cid(c));
      if (m.el.isConnected) { paintMeta(); paintBuy(); }
      sfx.play('car_buy'); carBurst(); haptic.ok(); toast('Машина в гараже');
    } catch (e) {
      cm.close(); sfx.play('fail'); haptic.err(); toast(e.message);
      // например «уже в гараже» или «не хватает лавров»: подтягиваем актуальное состояние
      api('/api/cars/' + id).then((d) => {
        applySpin({ laurels: d.laurels }); paintBal();
        if (d.car?.owned) markOwned(id);
        if (m.el.isConnected) { car = d.car; paintMeta(); paintBuy(); }
      }).catch(() => {});
    } finally { S.busy = false; }
  }
}
