/* Рынок машин (шаг 18В, фаза 3): раздел «Машины» на вкладке «Рынок».
   Вкладки «Все объявления» и «Мои»; выставление (из рынка или из окна своей машины), снятие и покупка.
   market.js сюда ничего не импортирует: показ раздела и кнопка «+ Продать машину» приходят событием
   'carmarket' ({action: 'show' | 'sell'}), поэтому циклических импортов при загрузке нет.
   API: GET /api/market/cars/listings, GET /api/market/cars/my, POST /api/market/cars/list|cancel|buy,
        GET /api/garage (выбор машины для продажи).
   Ошибки с кодом (already_listed, same_model, own_listing, gone) показываются понятным текстом. */
import { $, api, esc, nickLink, tagChip, toast, haptic } from './api.js';
import { applySpin } from './profile.js';
import { LAU, busy, fmtDate, fmtNum, hideModal, myLaurels, showModal, syncBal } from './market.js';
import { renderCar, carBurst, TIER_ROMAN } from './car-view.js';
import { openCarHistory } from './plate-history.js';
import { carsChanged } from './car-item.js';
import { infoDialog } from './likes.js';
import { sfx } from './sound.js';
import { liveFeed } from './market-live.js';
import { onSync, keepScroll } from './live.js';

const PER = 20;
const TIERS = [1, 2, 3, 4, 5];
const SORTS = [['new', 'Новые'], ['price_asc', 'Дешевле'], ['price_desc', 'Дороже'], ['tier', 'Класс выше']];
const DEF = { q: '', tier: '', sort: 'new', min: '', max: '' };
const CODE_MSG = {
  same_model: 'У вас уже есть эта модель: в гараже может быть только одна машина каждой модели.',
  own_listing: 'Это ваше объявление: свою машину купить нельзя.',
  gone: 'Эту машину уже купили или сняли с продажи.',
  already_listed: 'Эта машина уже выставлена на рынок.',
};
export const carErr = (e) => CODE_MSG[e?.code] || e?.message || 'Ошибка';
const RULES = { fee_percent: 5, min_fee: 1, min_price: 1, max_price: 100000 };
// Та же формула, что market_rules.calc_fee: процент вниз, но не меньше минимальной комиссии. Точная сумма — в ответе сервера.
const feeOf = (price, r) => Math.max(r.min_fee, Math.floor((price * r.fee_percent) / 100));
const tierChip = (t) => `<span class="cw-tier t-${esc(t)}">Класс ${esc(TIER_ROMAN[t] ?? t)}</span>`;
const CLOCK = '<svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/></svg>';

const C = {
  tab: 'all', f: { ...DEF }, fopen: false, items: [], byId: new Map(), page: 0, pages: 1, total: 0,
  loading: false, req: 0, dirty: true, mounted: false, shown: false,
};
let ft;

document.addEventListener('carmarket', (e) => {
  const a = e.detail?.action;
  if (a === 'show') show();
  else if (a === 'hide') C.shown = false;
  else if (a === 'stale') { if (C.mounted && C.tab === 'all' && !C.dirty) live.stale(); }
  else if (a === 'sell') openCarSell();
});
document.addEventListener('cars:changed', () => { C.dirty = true; });

/* ---------- Живая лента (шаг 24): пачки market_batch темы market:cars ---------- */
const cmOpen = () => C.mounted && C.shown && !!$('#tab-market')?.classList.contains('active') && !box()?.hidden;
function cmMatches(it) {   // те же условия, что фильтр GET /api/market/cars/listings
  const f = C.f;
  if (C.tab !== 'all') return false;
  if (f.tier && String(it.tier) !== String(f.tier)) return false;
  const q = f.q.trim().slice(0, 40).toLowerCase();
  if (q && !String(it.title ?? '').toLowerCase().includes(q)) return false;
  if (f.min && it.price < Number(f.min)) return false;
  if (f.max && it.price > Number(f.max)) return false;
  return true;
}
const live = liveFeed('cars', {
  host: () => box(), list: () => $('#cm-list'), byId: C.byId,
  isOpen: cmOpen, canInsert: () => C.tab === 'all' && C.f.sort === 'new' && !C.loading,
  matches: cmMatches,
  insert(items) {
    const list = $('#cm-list'); if (!list) return;
    items.forEach((it) => C.byId.set(it.id, it));
    C.items.unshift(...items); C.total += items.length;
    list.insertAdjacentHTML('afterbegin', items.map((it) => card(it).replace('<article class="lcard ccard', '<article class="lcard ccard lc-in')).join(''));
    mountImages(list); paintCount(); paintEmpty();
  },
  removed() { if (C.tab === 'all') { C.total = Math.max(0, C.total - 1); paintCount(); } },
  reload: () => load(),
});
document.addEventListener('ws:resync', () => { if (C.mounted && C.tab === 'all' && !C.dirty) live.stale(); });
// Мои машины изменились на другом устройстве или лот купили: «Мои» перечитываются
onSync(['cars'], () => {
  if (!C.mounted || C.tab === 'all') return;
  if (cmOpen()) keepScroll(loadMy); else C.dirty = true;
});

const box = () => $('#mk-cars');

function mount() {
  box().innerHTML = `<div class="chips" id="cm-tabs"></div><div id="cm-filters"></div><div id="cm-body"></div>`;
  $('#cm-tabs').onclick = (e) => {
    const b = e.target.closest('[data-t]'); if (!b || b.dataset.t === C.tab) return;
    C.tab = b.dataset.t; paintTabs(); paintFilters(); load();
  };
  bindFilters();
  $('#cm-body').onclick = onBodyClick;
  addEventListener('scroll', checkMore, { passive: true });
  C.mounted = true;
  paintTabs(); paintFilters();
}

function show() {
  if (!box()) return;
  if (!C.mounted) mount();
  C.shown = true;
  if (C.dirty) { C.dirty = false; load(); }
}

function paintTabs() {
  $('#cm-tabs').innerHTML = [['all', 'Все объявления'], ['my', 'Мои']]
    .map(([id, n]) => `<button class="chip ${C.tab === id ? 'on' : ''}" data-t="${id}">${n}</button>`).join('');
}

/* ---------- Фильтры ---------- */
const activeCount = () => [C.f.q.trim(), C.f.tier, C.f.sort !== 'new' ? 1 : '', C.f.min, C.f.max].filter(Boolean).length;
function paintFilters() {
  const el = $('#cm-filters');
  if (C.tab !== 'all') { el.innerHTML = ''; return; }
  const f = C.f, n = activeCount();
  const chip = (attr, v, label, on) => `<button class="chip ${on ? 'on' : ''}" ${attr}="${esc(v)}">${label}</button>`;
  el.innerHTML = `<div class="fbar"><button class="fbtn ${C.fopen ? 'open' : ''}" id="cm-ftoggle">Фильтры <i id="cm-fn"${n ? '' : ' hidden'}>${n}</i><svg viewBox="0 0 24 24"><path d="M6 9l6 6 6-6"/></svg></button></div>
    <div class="card fpanel" id="cm-fpanel" ${C.fopen ? '' : 'hidden'}>
      <label for="cm-q">Поиск</label>
      <div class="frow"><input id="cm-q" maxlength="40" autocomplete="off" spellcheck="false" placeholder="Название модели" value="${esc(f.q)}"><button class="btn" id="cm-find">Найти</button></div>
      <label>Класс</label>
      <div class="chips cm-chips" id="cm-tier">${chip('data-tier', '', 'Все', !f.tier)}${TIERS.map((t) => chip('data-tier', t, TIER_ROMAN[t] ?? t, String(f.tier) === String(t))).join('')}</div>
      <label>Порядок</label>
      <div class="chips cm-chips" id="cm-sort">${SORTS.map(([v, l]) => chip('data-sort', v, l, f.sort === v)).join('')}</div>
      <div class="f2"><div><label for="cm-min">Цена от</label><input id="cm-min" inputmode="numeric" maxlength="6" placeholder="1" value="${esc(f.min)}"></div>
        <div><label for="cm-max">Цена до</label><input id="cm-max" inputmode="numeric" maxlength="6" placeholder="100000" value="${esc(f.max)}"></div></div>
      <button class="btn ghost" id="cm-reset">Сбросить</button>
    </div>`;
}
function paintFcount() {
  const el = $('#cm-fn'); if (!el) return;
  const n = activeCount(); el.hidden = !n; el.textContent = n;
}
function bindFilters() {
  const el = $('#cm-filters');
  const FIELD = { 'cm-q': 'q', 'cm-min': 'min', 'cm-max': 'max' };
  el.addEventListener('input', (e) => {
    const k = FIELD[e.target.id]; if (!k) return;
    if (k !== 'q') e.target.value = e.target.value.replace(/\D/g, '');
    C.f[k] = e.target.value; paintFcount();
    clearTimeout(ft); ft = setTimeout(load, 400);
  });
  el.addEventListener('keydown', (e) => { if (e.key === 'Enter' && e.target.tagName === 'INPUT') { e.target.blur(); load(); } });
  el.addEventListener('click', (e) => {
    const t = e.target.closest('#cm-ftoggle');
    if (t) { C.fopen = !C.fopen; t.classList.toggle('open', C.fopen); $('#cm-fpanel').hidden = !C.fopen; return; }
    if (e.target.closest('#cm-find')) return load();
    if (e.target.closest('#cm-reset')) { C.f = { ...DEF }; paintFilters(); load(); return; }
    const tier = e.target.closest('[data-tier]');
    if (tier) { C.f.tier = tier.dataset.tier; repaintChips('#cm-tier', 'data-tier', C.f.tier); load(); return; }
    const sort = e.target.closest('[data-sort]');
    if (sort) { C.f.sort = sort.dataset.sort; repaintChips('#cm-sort', 'data-sort', C.f.sort); load(); }
  });
}
function repaintChips(sel, attr, value) {
  $(sel).querySelectorAll(`[${attr}]`).forEach((b) => b.classList.toggle('on', b.getAttribute(attr) === String(value)));
  paintFcount();
}

/* ---------- Карточки ---------- */
const skCards = (n) => Array.from({ length: n }, () =>
  '<div class="lcard sk"><i style="height:14px;width:45%"></i><i style="height:150px"></i><i style="height:38px"></i></div>').join('');

function card(it, note = '') {
  const mine = it.is_mine;
  return `<article class="lcard ccard t-${esc(it.tier)}" data-id="${esc(it.id)}">
    <div class="l-top"><span class="l-seller l-who"><span class="l-snm">${mine ? esc(it.seller_nickname) : nickLink(it.seller_id, it.seller_nickname)}</span>${tagChip(it.seller_look)}${mine ? '<em class="mine">Ваше</em>' : ''}</span>
      <button class="l-clock" data-act="hist" aria-label="История владения">${CLOCK}</button></div>
    <div class="cm-img" data-act="hist"></div>
    <div class="cm-name"><b>${esc(it.title)}</b>${tierChip(it.tier)}</div>
    <div class="l-buy"><span class="price">${LAU} ${fmtNum(it.price)}</span>${mine
    ? '<button class="btn ghost lb" data-act="cancel">Снять</button>'
    : '<button class="btn lb" data-act="buy">Купить</button>'}</div>
    ${note ? `<div class="l-note">${note}</div>` : ''}
  </article>`;
}
function mountImages(root) {
  root.querySelectorAll('.ccard .cm-img:empty').forEach((el) => {
    const it = C.byId.get(el.closest('.ccard').dataset.id);
    if (it?.car) el.append(renderCar(it.car, null, { fit: 'content' }));
    else el.remove();
  });
}
const histRow = (it, right) => `<div class="hrow cm-row t-${esc(it.tier)}"><div class="hr-l"><b>${esc(it.title)}</b>${tierChip(it.tier)}</div><div class="hr-i">${right}</div></div>`;

/* ---------- Загрузка ---------- */
function load() {
  clearTimeout(ft);
  live.reset();
  if (C.tab === 'all') loadPaged(true); else loadMy();
}
function query() {
  const p = new URLSearchParams({ page: C.page + 1, per_page: PER, sort: C.f.sort });
  if (C.f.q.trim()) p.set('q', C.f.q.trim());
  if (C.f.tier) p.set('tier', C.f.tier);
  if (C.f.min) p.set('min_price', C.f.min);
  if (C.f.max) p.set('max_price', C.f.max);
  return p;
}
function fail(e) {
  toast(e.message);
  $('#cm-body').innerHTML = `<div class="empty"><b>Не удалось загрузить</b>${esc(e.message)}<button class="btn" data-retry>Повторить</button></div>`;
}
async function loadPaged(reset) {
  const body = $('#cm-body');
  if (reset) {
    C.page = 0; C.pages = 1; C.items = []; C.byId.clear(); C.total = 0;
    body.innerHTML = `<div class="mk-count" id="cm-count"></div><div id="cm-list">${skCards(2)}</div><div id="cm-empty"></div><div class="loader" id="cm-loader" hidden>Загрузка…</div>`;
  } else if (C.loading || C.page >= C.pages) return;
  const id = ++C.req, first = C.page === 0;
  C.loading = true;
  if (!first) $('#cm-loader').hidden = false;
  try {
    const d = await api('/api/market/cars/listings?' + query());
    if (id !== C.req) return;
    C.page = d.page; C.pages = d.pages; C.total = d.total;
    const list = $('#cm-list');
    if (first) list.innerHTML = '';
    // Живые вставки и закрытия сдвигают страницы на сервере: уже показанные лоты не дублируем
    const items = first ? d.items : d.items.filter((it) => !C.byId.has(it.id) && !list.querySelector(`[data-id="${CSS.escape(it.id)}"]`));
    items.forEach((it) => C.byId.set(it.id, it));
    C.items.push(...items);
    list.insertAdjacentHTML('beforeend', items.map((it) => card(it)).join(''));
    mountImages(list);
    if (d.laurels !== undefined) syncBal(d.laurels);
    paintCount(); paintEmpty();
  } catch (e) {
    if (id === C.req) {
      C.pages = C.page;   // ошибка: автоподгрузка по прокрутке останавливается, иначе повторяла бы запрос без конца
      if (first) fail(e); else toast(e.message);
    }
  } finally {
    if (id === C.req) { C.loading = false; const l = $('#cm-loader'); if (l) l.hidden = true; setTimeout(checkMore, 0); }
  }
}
function paintCount() { const el = $('#cm-count'); if (el) el.innerHTML = `Объявлений: <b>${fmtNum(C.total)}</b>`; }
function paintEmpty() {
  const el = $('#cm-empty'); if (!el) return;
  if (C.items.length) { el.innerHTML = ''; return; }
  el.innerHTML = activeCount()
    ? '<div class="empty"><b>Ничего не найдено</b>Измените фильтры или запрос<button class="btn ghost" data-reset>Сбросить фильтры</button></div>'
    : '<div class="empty"><b>Машин на продаже пока нет</b>Станьте первым: выставьте свою машину<button class="btn" data-sell>Продать машину</button></div>';
}
function checkMore() {
  if (!C.mounted || !C.shown || C.tab !== 'all' || C.loading || C.page >= C.pages) return;
  if (!$('#tab-market')?.classList.contains('active') || box()?.hidden) return;
  if (innerHeight + scrollY >= document.documentElement.scrollHeight - 500) loadPaged(false);
}

async function loadMy() {
  const body = $('#cm-body'), id = ++C.req;
  C.byId.clear(); C.items = []; C.loading = false;
  body.innerHTML = skCards(1);
  try {
    const d = await api('/api/market/cars/my');
    if (id !== C.req) return;
    syncBal(d.laurels);
    const listings = d.listings || [], sales = d.sales || [], purchases = d.purchases || [];
    listings.forEach((l) => C.byId.set(l.id, l));
    body.innerHTML = `<div class="card mk-lim"><b>Сейчас на продаже</b><span>${fmtNum(d.active_count ?? listings.length)} / ${fmtNum(d.limit ?? '—')}</span></div>` +
      (listings.length
        ? listings.map((l) => card(l, `Комиссия ${fmtNum(l.fee)} · вы получите <b>${LAU} ${fmtNum(l.payout)}</b>`)).join('')
        : '<div class="empty slim">Пока ничего не выставлено<button class="btn" data-sell>+ Продать машину</button></div>') +
      '<h2 class="sec">Мои продажи</h2>' +
      (sales.length
        ? sales.map((s) => histRow(s, `<b>+${fmtNum(s.payout)}</b><small>цена ${fmtNum(s.price)}, комиссия ${fmtNum(s.fee)}</small><small>${nickLink(s.buyer_id, s.buyer_nickname ?? 'Игрок')} · ${fmtDate(s.sold_at)}</small>`)).join('')
        : '<div class="empty slim">Продаж пока нет</div>') +
      '<h2 class="sec">Мои покупки</h2>' +
      (purchases.length
        ? purchases.map((s) => histRow(s, `<b>−${fmtNum(s.price)}</b><small>${nickLink(s.seller_id, s.seller_nickname ?? 'Игрок')} · ${fmtDate(s.sold_at)}</small>`)).join('')
        : '<div class="empty slim">Покупок пока нет</div>');
    mountImages(body);
  } catch (e) { if (id === C.req) fail(e); }
}

function removeCard(id) {
  $('#cm-list')?.querySelector(`[data-id="${CSS.escape(id)}"]`)?.remove();
  C.items = C.items.filter((x) => x.id !== id); C.byId.delete(id);
  C.total = Math.max(0, C.total - 1); paintCount(); paintEmpty();
}

async function onBodyClick(e) {
  if (e.target.closest('[data-sell]')) return openCarSell();
  if (e.target.closest('[data-reset]')) { C.f = { ...DEF }; paintFilters(); return load(); }
  if (e.target.closest('[data-retry]')) return load();
  const btn = e.target.closest('[data-act]'); if (!btn) return;
  const it = C.byId.get(btn.closest('.ccard')?.dataset.id); if (!it) return;
  const act = btn.dataset.act;
  if (act === 'hist') { haptic.tap(); return openCarHistory({ uid: it.uid, car: it.car ?? { title: it.title, tier: it.tier } }); }
  if (act === 'buy') return confirmCarBuy(it);
  if (act === 'cancel') return busy(btn, async () => { if (await cancelCarListing(it.id)) load(); });
}

/* ---------- Покупка ---------- */
function confirmCarBuy(it) {
  const bal = myLaurels(), lack = it.price - bal;
  const m = showModal('cm-buy', `<div class="mcard gold cm-buy t-${esc(it.tier)}"><button class="mx" data-x aria-label="Закрыть">×</button>
    <div class="mt">Покупка машины</div>
    <div class="cm-img"></div>
    <div class="cm-name"><b>${esc(it.title)}</b>${tierChip(it.tier)}</div>
    <p class="ask">Купить <b>${esc(it.title)}</b> у ${esc(it.seller_nickname)} за <b>${fmtNum(it.price)}</b> ${LAU}?</p>
    <p class="cm-note">Номера на машине нет: он остаётся у продавца.</p>
    <div class="bal-rows"><div class="brow">Ваш баланс<b>${LAU} ${fmtNum(bal)}</b></div>${lack <= 0
    ? `<div class="brow">После покупки останется<b>${LAU} ${fmtNum(bal - it.price)}</b></div>` : ''}</div>
    ${lack > 0 ? `<div class="lack">Не хватает ${fmtNum(lack)} лавров</div>` : ''}
    <div class="mb2"><button class="btn" id="cm-buy-ok" ${lack > 0 ? 'disabled' : ''}>Купить</button><button class="btn ghost" data-x>Отмена</button></div></div>`, false);
  if (it.car) m.querySelector('.cm-img').append(renderCar(it.car, null, { fit: 'content' }));
  else m.querySelector('.cm-img').remove();
  const ok = m.querySelector('#cm-buy-ok');
  ok.onclick = () => busy(ok, async () => {
    try {
      const r = await api('/api/market/cars/buy', { method: 'POST', body: { listing_id: it.id } });
      applySpin({ laurels: r.laurels }); syncBal();
      hideModal(m); sfx.play('car_buy'); carBurst(); haptic.ok();
      toast(`${r.car?.title ?? it.title} теперь в вашем гараже`);
      removeCard(it.id);
      carsChanged(); document.dispatchEvent(new Event('profilecar:changed'));   // первая машина встаёт в профиль
    } catch (e) {
      hideModal(m); sfx.play('fail'); haptic.err(); toast(carErr(e));
      if (e.code === 'gone') removeCard(it.id);
    }
  });
}

/* ---------- Снятие с продажи (рынок и окно машины) ---------- */
export async function cancelCarListing(listingId) {
  try {
    await api('/api/market/cars/cancel', { method: 'POST', body: { listing_id: listingId } });
    haptic.ok(); toast('Машина снята с продажи');
    carsChanged();
    return true;
  } catch (e) {
    sfx.play('fail'); haptic.err();
    toast(carErr(e));   // тост поверх окон (шаг 19), отдельный диалог не нужен
    carsChanged();   // состояние могло измениться (уже купили)
    return false;
  }
}

/* ---------- Выставление: 1) выбор машины, 2) цена, 3) подтверждение ----------
   preset — машина из окна гаража/профиля ({uid, car, title?, tier?, plate}); onDone — после успеха. */
const W = {};
export async function openCarSell(preset = null, { onDone } = {}) {
  Object.assign(W, { car: preset, step: preset ? 2 : 1, price: '', my: null, cars: [], onDone });
  W.m = showModal('cm-sell', '<div class="mcard gold big" id="cm-sell-card"><button class="mx" data-x aria-label="Закрыть">×</button><div class="loader">Загрузка…</div></div>');
  try {
    const [my, garage] = await Promise.all([api('/api/market/cars/my'), preset ? null : api('/api/garage')]);
    W.my = my;
    if (garage) W.cars = (garage.items || []).filter((c) => !c.on_market);
  } catch (e) { hideModal(W.m); toast(e.message); return; }
  if (W.my.active_count >= W.my.limit) {
    hideModal(W.m); infoDialog(`Достигнут лимит объявлений машин: ${W.my.limit}. Снимите что-нибудь с продажи.`); return;
  }
  render();
}
const R = () => ({ ...RULES, ...(W.my?.rules || {}) });
const sellCard = () => W.m.querySelector('#cm-sell-card');
const X = '<button class="mx" data-x aria-label="Закрыть">×</button>';
const steps = (n) => `<div class="steps">${[1, 2, 3].map((i) => `<i class="${i <= n ? 'on' : ''}"></i>`).join('')}</div>`;
const carTitle = (c) => c.car?.title ?? c.title;
const carTier = (c) => c.car?.tier ?? c.tier;
const priceNum = () => (/^\d+$/.test(W.price) ? Number(W.price) : NaN);
const priceOk = () => { const p = priceNum(), r = R(); return Number.isInteger(p) && p >= r.min_price && p <= r.max_price; };

function render() {
  const c = sellCard();
  if (W.step === 1) {
    c.innerHTML = `${X}${steps(1)}<div class="mt">Выберите машину</div>
      ${W.cars.length ? `<div class="cm-pick">${W.cars.map((g, i) => `<button class="cm-pi t-${esc(g.car.tier)}" data-i="${i}"><span class="cm-pimg"></span><b>${esc(g.car.title)}</b>${tierChip(g.car.tier)}</button>`).join('')}</div>`
    : '<div class="empty">Нет машин, которые можно выставить: в гараже пусто или всё уже на рынке.</div>'}`;
    c.querySelectorAll('.cm-pi').forEach((b) => b.querySelector('.cm-pimg').append(renderCar(W.cars[+b.dataset.i].car, null, { fit: 'content' })));
    c.querySelector('.cm-pick')?.addEventListener('click', (e) => {
      const b = e.target.closest('.cm-pi'); if (!b) return;
      W.car = W.cars[+b.dataset.i]; W.step = 2; render();
    });
  } else if (W.step === 2) {
    const r = R();
    c.innerHTML = `${X}${steps(2)}<div class="mt">Цена</div>
      <div class="cm-img"></div><div class="cm-name"><b>${esc(carTitle(W.car))}</b>${tierChip(carTier(W.car))}</div>
      <label class="cm-lbl" for="cm-price">Цена в лаврах</label>
      <input class="search" id="cm-price" inputmode="numeric" maxlength="6" autocomplete="off" placeholder="${r.min_price}–${fmtNum(r.max_price)}" value="${esc(W.price)}">
      <div class="cm-calc" id="cm-calc"></div>
      <p class="cm-note">Номер с машины покупатель не получит: после продажи он вернётся на ваш склад. Машина уйдёт из профиля и защиты дуэлей только после продажи.</p>
      <div class="mb2"><button class="btn" id="cm-next" disabled>Дальше</button>${W.cars.length ? '<button class="btn ghost" id="cm-back">Назад</button>' : '<button class="btn ghost" data-x>Отмена</button>'}</div>`;
    if (W.car.car) c.querySelector('.cm-img').append(renderCar(W.car.car, null, { fit: 'content' }));
    const inp = c.querySelector('#cm-price'), next = c.querySelector('#cm-next');
    const calc = () => {
      const ok = priceOk(), p = priceNum(), f = ok ? feeOf(p, r) : 0;
      c.querySelector('#cm-calc').innerHTML = ok
        ? `<div class="brow">Комиссия ${r.fee_percent}%<b>${LAU} ${fmtNum(f)}</b></div><div class="brow">Вы получите<b>${LAU} ${fmtNum(p - f)}</b></div>`
        : (W.price ? `<div class="cm-err">Цена — целое число от ${r.min_price} до ${fmtNum(r.max_price)} лавров</div>` : '');
      next.disabled = !ok;
    };
    inp.oninput = () => { inp.value = inp.value.replace(/\D/g, ''); W.price = inp.value; calc(); };
    inp.onkeydown = (e) => { if (e.key === 'Enter' && priceOk()) { W.step = 3; render(); } };
    next.onclick = () => { if (priceOk()) { W.step = 3; render(); } };
    c.querySelector('#cm-back')?.addEventListener('click', () => { W.step = 1; render(); });
    calc();
  } else {
    const p = priceNum(), r = R(), f = feeOf(p, r);
    c.innerHTML = `${X}${steps(3)}<div class="mt">Выставить на рынок?</div>
      <div class="cm-img"></div><div class="cm-name"><b>${esc(carTitle(W.car))}</b>${tierChip(carTier(W.car))}</div>
      <div class="bal-rows"><div class="brow">Цена<b>${LAU} ${fmtNum(p)}</b></div><div class="brow">Комиссия<b>${LAU} ${fmtNum(f)}</b></div><div class="brow">Вы получите<b>${LAU} ${fmtNum(p - f)}</b></div></div>
      <div class="mb2"><button class="btn" id="cm-go">Выставить за ${fmtNum(p)} ${LAU}</button><button class="btn ghost" id="cm-back">Изменить цену</button></div>`;
    if (W.car.car) c.querySelector('.cm-img').append(renderCar(W.car.car, null, { fit: 'content' }));
    c.querySelector('#cm-back').onclick = () => { W.step = 2; render(); };
    const go = c.querySelector('#cm-go');
    go.onclick = () => busy(go, async () => {
      try {
        const res = await api('/api/market/cars/list', { method: 'POST', body: { uid: W.car.uid, price: p } });
        hideModal(W.m); sfx.play('success'); haptic.ok();
        toast(`Машина ${esc(carTitle(W.car))} выставлена за ${esc(fmtNum(res.listing?.price ?? p))}\u00a0${LAU}`, { html: true });
        carsChanged();
        if (C.mounted) { C.tab = 'my'; C.dirty = true; paintTabs(); paintFilters(); if (C.shown && $('#tab-market')?.classList.contains('active')) { C.dirty = false; load(); } }
        W.onDone?.(res);
      } catch (e) {
        sfx.play('fail'); haptic.err(); infoDialog(carErr(e));
        if (e.code === 'already_listed') { hideModal(W.m); carsChanged(); }
      }
    });
  }
  c.scrollTop = 0;
}
