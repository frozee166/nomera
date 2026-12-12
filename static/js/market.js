/* Вкладка «Рынок»: лента, фильтры, история, мои объявления, избранное, покупка.
   Здесь же общие функции рынка, которые импортируют market-sell.js, lookup.js и inventory.js.
   Сам market.js ничего не импортирует из них: открытие окон идёт через события
   'sell' и 'lookup' (их слушает app.js), поэтому циклических импортов нет. */
import { $, api, esc, laurel, nickLink, tagChip, toast, haptic, soon } from './api.js';
import { COUNTRIES, RARITY, RARITY_ORDER, badge, flag, plateNote, renderPlate } from './plate.js';
import { state, applySpin } from './profile.js';
import { selectRowMarkup, bindSelectRows } from './select-row.js';
import { sfx } from './sound.js';
import { liveFeed, normPlate } from './market-live.js';
import { onSync, keepScroll } from './live.js';
import { setWsTopics } from './realtime.js';

/* ---------- Общие мелочи ---------- */
export const LAU = laurel();        // значок для HTML (шаг 18Д)
export const fmtNum = (n) => Number(n).toLocaleString('ru-RU');
export const fmtDate = (iso) => iso
  ? new Date(iso).toLocaleString('ru-RU', { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' }) : '';
export const pkey = (country, display) => `${country}|${display}`;
export const myLaurels = () => state.profile?.laurels ?? 0;

// Регион из текста номера (история продаж и поиск владельца не отдают поле region)
export function regionOf(country, display) {
  const d = String(display || '').trim();
  if (country === 'RU' || country === 'KZ') return d.split(' ').pop();
  if (country === 'BY') return d.split('-').pop();
  if (country === 'UA') return d.split(' ')[0];
  return null;
}
export const plateHtml = (it, size = 'md') =>
  renderPlate({ ...it, region: it.region ?? regionOf(it.country, it.display) }, size);

// Комиссия для подсказки в окне продажи. ПРОВЕРЬТЕ округление по market_rules.calc_fee:
// точная сумма всё равно считается на сервере и приходит в ответе.
export function calcFee(price, rules) {
  const pct = rules?.fee_percent ?? 5, min = rules?.min_fee ?? 0;
  return Math.max(min, Math.round((price * pct) / 100));
}

// Антидубль: кнопка заблокирована на время запроса
export async function busy(btn, fn) {
  if (!btn || btn.disabled) return undefined;
  btn.disabled = true;
  try { return await fn(); } finally { btn.disabled = false; }
}

// Одно событие «рынок изменился»: сбрасывает кэши и помечает склад/рынок на перезагрузку
export function emitChanged() {
  document.dispatchEvent(new Event('market:changed'));
  document.dispatchEvent(new Event('plates:changed'));
}

/* ---------- Окна ---------- */
// full = true: окно на весь экран (продажа, поиск, история); false: компактное окно по центру (подтверждение покупки)
const MODALS = new Map();
export function showModal(id, html, full = true) {
  // Окна хранятся в своём реестре с префиксом в id: раньше getElementById('mk-sell') находил КНОПКУ «+ Продать номер»
  // на вкладке рынка (тот же id), превращал её в окно, и любой тап внутри окна (в т.ч. ×) заново открывал продажу.
  let m = MODALS.get(id);
  if (!m) {
    m = document.createElement('div'); m.id = 'modal-' + id;
    m.onclick = (e) => { if (e.target === m || e.target.closest('[data-x]')) hideModal(m); };
    MODALS.set(id, m);
  }
  m.className = 'modal ' + (full ? 'full' : 'top');
  m.innerHTML = html;
  document.body.appendChild(m);   // последним в DOM: окно оказывается поверх других
  m.classList.add('show');
  document.body.classList.add('modal-open');   // страница под окном не прокручивается
  return m;
}
export function hideModal(m) {
  m.classList.remove('show');
  if (!document.querySelector('.modal.show')) document.body.classList.remove('modal-open');
}

/* ---------- Мои объявления (кэш на один запрос; сбрасывается событием market:changed) ---------- */
let myP = null;
let myReq = 0, knownSaleKeys = null;
const saleKey = (sale) => `${sale.sold_at}|${sale.country}|${sale.display}|${sale.payout}`;
export function getMy(force = false) {
  if (!myP || force) {
    const request = ++myReq;
    myP = api('/api/market/my').then((data) => {
      if (request === myReq) {
        const keys = new Set((Array.isArray(data?.sales) ? data.sales : []).map(saleKey));
        if (knownSaleKeys && [...keys].some((key) => !knownSaleKeys.has(key))) sfx.play('coins');
        knownSaleKeys = keys;
      }
      return data;
    }).catch((e) => { myP = null; throw e; });
  }
  return myP;
}
document.addEventListener('market:changed', () => { myP = null; });

export async function cancelListing(id) {
  try {
    const r = await api('/api/market/cancel', { method: 'POST', body: { listing_id: id } });
    haptic.ok(); toast(`Номер ${r.plate?.display ?? ''} снят с продажи`.replace('  ', ' '));
    emitChanged();
    return true;
  } catch (e) {
    sfx.play('fail'); haptic.err(); toast(e.message); emitChanged();   // состояние могло измениться (уже продан): обновим кэши
    return false;
  }
}

/* ---------- Конфетти / вспышка по редкости ---------- */
export function burst(rarity) {
  if (matchMedia('(prefers-reduced-motion: reduce)').matches) return;
  const r = RARITY[rarity] ? rarity : 'common', rk = RARITY_ORDER.indexOf(r), n = 14 + rk * 8;
  const pal = {
    common: ['#e8c07a', '#f2efe6'], rare: ['#4da3ff', '#e8c07a'], epic: ['#b67dff', '#e8c07a'],
    legendary: ['#ffc64d', '#fff1c4'], mythic: ['#ff6a4d', '#ffc64d', '#fff1c4'],
  }[r];
  let h = rk >= 2 ? '<i class="bf"></i>' : '';   // вспышка: от epic и выше
  for (let i = 0; i < n; i++) {
    const a = Math.random() * 6.283, d = 90 + Math.random() * 170;
    h += `<i class="cf" style="--x:${(Math.cos(a) * d).toFixed(0)}px;--y:${(Math.sin(a) * d + 60).toFixed(0)}px;` +
      `--r:${Math.floor(Math.random() * 720 - 360)}deg;--c:${pal[i % pal.length]};--dl:${(Math.random() * 0.15).toFixed(2)}s"></i>`;
  }
  const el = document.createElement('div');
  el.className = `burst r-${r}`; el.innerHTML = h;
  document.body.appendChild(el);
  setTimeout(() => el.remove(), 1600);
}

/* ---------- Разметка карточек ---------- */
const skCards = (n = 3) => Array.from({ length: n }, () =>
  '<div class="lcard sk"><i style="height:14px;width:45%"></i><i style="height:64px"></i><i style="height:38px"></i></div>').join('');
const skRows = (n = 4) => Array.from({ length: n }, () => '<div class="hrow sk"><i style="height:44px;width:100%"></i></div>').join('');

function card(it, note = '') {
  const mine = it.is_mine;
  return `<article class="lcard r-${esc(it.rarity)}" data-id="${esc(it.id)}">
    <div class="l-top"><span class="l-seller l-who"><span class="l-snm">${mine ? esc(it.seller_nickname) : nickLink(it.seller_id, it.seller_nickname)}</span>${tagChip(it.seller_look)}${mine ? '<em class="mine">Ваше</em>' : ''}</span>
      <button class="l-clock" data-act="clock" aria-label="Последние продажи"><svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/></svg></button></div>
    <div class="l-plate">${plateHtml(it, 'md')}</div>
    <div class="l-meta">${badge(it.rarity)}<span>${flag(it.country)}${esc(COUNTRIES[it.country]?.name ?? it.country)}${it.region ? ' · ' + esc(it.region) : ''}</span></div>
    ${plateNote(it.note)}
    <div class="l-buy"><span class="price">${LAU} ${fmtNum(it.price)}</span>${mine
    ? '<button class="btn ghost lb" data-act="cancel">Снять</button>'
    : '<button class="btn lb" data-act="buy">Купить</button>'}</div>
    ${note ? `<div class="l-note">${note}</div>` : ''}
    ${mine ? '' : `<div class="l-sub"><button class="fav ${it.is_favorite ? 'on' : ''}" data-act="fav" aria-label="Избранное"><svg viewBox="0 0 24 24"><path d="M12 20s-7-4.6-9-9.2A5 5 0 0112 7.5a5 5 0 019 3.3C19 15.4 12 20 12 20z"/></svg></button><button class="lx" data-act="trade">Предложить обмен</button></div>`}
  </article>`;
}

const histRow = (it, right) => `<div class="hrow r-${esc(it.rarity)}"><div class="hr-l"><span class="pl-w">${plateHtml(it, 'sm')}</span>${badge(it.rarity)}</div><div class="hr-i">${right}</div></div>`;
const saleRow = (it) => histRow(it, `<b>${LAU} ${fmtNum(it.price)}</b><small>${fmtDate(it.sold_at)}</small>`);

/* ---------- Окно «Последние продажи этой редкости» (часы на карточке) ---------- */
export async function openSales(rarity) {
  const m = showModal('mk-sales', `<div class="mcard big r-${esc(rarity)}"><button class="mx" data-x aria-label="Закрыть">×</button>
    <div class="mt">Последние продажи · ${esc(RARITY[rarity]?.name ?? rarity)}</div><div id="mk-sales-body">${skRows(4)}</div></div>`);
  try {
    const d = await api('/api/market/history?' + new URLSearchParams({ rarity, per_page: 8 }));
    m.querySelector('#mk-sales-body').innerHTML = d.items.length
      ? d.items.map(saleRow).join('') : '<div class="empty">Продаж этой редкости ещё не было</div>';
  } catch (e) {
    m.querySelector('#mk-sales-body').innerHTML = `<div class="error">${esc(e.message)}</div>`;
  }
}

/* ---------- Покупка (окно подтверждения). Используется и лентой, и поиском владельца ---------- */
export function confirmBuy(it, { onDone, onFail } = {}) {
  const bal = myLaurels(), lack = it.price - bal;
  const m = showModal('mk-buy', `<div class="mcard r-${esc(it.rarity)}"><button class="mx" data-x aria-label="Закрыть">×</button>
    <div class="mt">Покупка номера</div>
    <div class="mplate">${plateHtml(it, 'lg')}</div>${badge(it.rarity, 'lg')}${plateNote(it.note, true)}
    <p class="ask">Купить номер <b>${esc(it.display)}</b> за <b>${LAU} ${fmtNum(it.price)}</b> лавров?</p>
    <div class="bal-rows"><div class="brow">Ваш баланс<b>${LAU} ${fmtNum(bal)}</b></div>${lack <= 0
    ? `<div class="brow">После покупки останется<b>${LAU} ${fmtNum(bal - it.price)}</b></div>` : ''}</div>
    ${lack > 0 ? `<div class="lack">Не хватает ${fmtNum(lack)} лавров<a data-topup>Пополнить</a></div>` : ''}
    <div class="mb2"><button class="btn" id="buy-ok" ${lack > 0 ? 'disabled' : ''}>Купить</button><button class="btn ghost" data-x>Отмена</button></div></div>`, false);
  m.querySelector('[data-topup]')?.addEventListener('click', () => { hideModal(m); soon(); });   // магазин пока заглушка
  const ok = m.querySelector('#buy-ok');
  ok.onclick = () => busy(ok, async () => {
    try {
      const r = await api('/api/market/buy', { method: 'POST', body: { listing_id: it.id } });
      applySpin({ laurels: r.laurels });
      hideModal(m); sfx.play('coins'); haptic.ok();
      toast(`Номер ${r.plate?.display ?? it.display} теперь ваш`);
      burst(r.plate?.rarity ?? it.rarity);
      emitChanged(); syncBal();
      onDone?.(r);
    } catch (e) {
      hideModal(m); sfx.play('fail'); haptic.err(); toast(e.message);   // например «уже продан»
      emitChanged();
      onFail?.(e);
    }
  });
}

/* =====================================================================
   Вкладка «Рынок»
   ===================================================================== */
const PER = 20;
const DEF = { q: '', region: '', country: '', rarity: '', sort: 'new', min: '', max: '' };
const TABS = [['all', 'Все объявления'], ['hist', 'История продаж'], ['my', 'Мои объявления'], ['fav', 'Избранное']];
const S = {
  kind: 'plates',   // шаг 18В: раздел рынка — номера или машины (машины рисует car-market.js в #mk-cars)
  tab: 'all', f: { ...DEF }, hf: { country: '', rarity: '' }, fopen: false,
  items: [], byId: new Map(), page: 0, pages: 1, total: 0, loading: false, req: 0, dirty: true, mounted: false,
};
let ft;   // таймер задержки перед автозапросом при вводе

/* ---------- Живая лента (шаг 24): пачки market_batch темы market:plates ---------- */
const tabOpen = () => !!$('#tab-market')?.classList.contains('active');
const plOpen = () => S.mounted && S.kind === 'plates' && tabOpen();
function plMatches(it) {   // те же условия, что фильтр GET /api/market/listings
  const f = S.f;
  if (S.tab !== 'all') return false;
  if (f.country && it.country !== f.country) return false;
  if (f.rarity && it.rarity !== f.rarity) return false;
  const region = f.region.trim().toUpperCase().slice(0, 8);
  if (region && String(it.region ?? '').toUpperCase() !== region) return false;
  const q = normPlate(f.q.slice(0, 32));
  if (q && !String(it.key ?? '').includes(q)) return false;
  if (f.min && it.price < Number(f.min)) return false;
  if (f.max && it.price > Number(f.max)) return false;
  return true;
}
const live = liveFeed('plates', {
  host: () => $('#mk-plates'), list: () => $('#mk-list'), byId: S.byId,
  isOpen: plOpen, canInsert: () => S.tab === 'all' && S.f.sort === 'new' && !S.loading,
  matches: plMatches,
  insert(items) {
    const list = $('#mk-list'); if (!list) return;
    items.forEach((it) => S.byId.set(it.id, it));
    S.items.unshift(...items); S.total += items.length;
    list.insertAdjacentHTML('afterbegin', items.map((it) => card(it).replace('<article class="lcard', '<article class="lcard lc-in')).join(''));
    paintCount(); paintEmpty();
  },
  removed() { if (S.tab === 'all') { S.total = Math.max(0, S.total - 1); paintCount(); } },
  reload: () => loadTab(),
});
let leftAt = 0;   // когда ушли с ленты (отписались): вернулись позже STALE_AFTER — лента могла устареть
const STALE_AFTER = 30000;
function paintSub() {
  const on = S.mounted && tabOpen();
  setWsTopics('market', on ? [S.kind === 'cars' ? 'market:cars' : 'market:plates'] : []);
  if (!on) { if (!leftAt) leftAt = Date.now(); return; }
  if (leftAt && Date.now() - leftAt > STALE_AFTER && !S.dirty) {
    if (S.kind === 'plates' && S.tab === 'all') live.stale();
    else document.dispatchEvent(new CustomEvent('carmarket', { detail: { action: 'stale' } }));
  }
  leftAt = 0;
}
document.addEventListener('tab:shown', paintSub);
document.addEventListener('ws:resync', () => {   // после разрыва пачки могли пропасть
  if (S.mounted && S.tab === 'all' && !S.dirty) live.stale();
});
// Мои лоты и номера изменились на другом устройстве или лот купили: «Мои объявления» перечитываются
onSync(['plates'], () => {
  myP = null;
  if (!S.mounted || S.tab === 'all') return;
  if (plOpen() && S.tab === 'my') keepScroll(loadMy); else S.dirty = true;
});

document.addEventListener('market:changed', () => { S.dirty = true; });
document.addEventListener('market:tab', (e) => {   // например, после выставления номера: «Мои объявления»
  if (!S.mounted) return;
  setKind('plates');
  S.tab = e.detail; renderTabs(); renderFilters();
  if ($('#tab-market').classList.contains('active')) { S.dirty = false; loadTab(); } else S.dirty = true;
});

export function syncBal(n) {
  if (n !== undefined) applySpin({ laurels: n });
}

export function mountMarket() {
  $('#tab-market').innerHTML = `<h1 class="h1">Рынок</h1>
    <div class="pp-seg mk-kind" id="mk-kind" role="tablist"></div>
    <div class="mk-intro"><p class="sub-p" id="mk-intro"></p>
      <button class="btn" id="mk-sell"></button></div>
    <div class="mk-summary"><div class="card mk-find"><b>Ищете владельца конкретного номера?</b><button class="btn ghost" id="mk-find">Поиск</button></div>
    </div>
    <div id="mk-plates">
      <div class="chips" id="mk-tabs"></div>
      <div id="mk-filters"></div>
      <div id="mk-body"></div>
    </div>
    <div id="mk-cars" hidden></div>`;
  renderTabs(); renderFilters(); syncBal(); paintKind();
  $('#mk-kind').onclick = (e) => {
    const b = e.target.closest('[data-kind]'); if (!b || b.dataset.kind === S.kind) return;
    haptic.sel(); setKind(b.dataset.kind); showMarket();
  };
  $('#mk-sell').onclick = () => (S.kind === 'cars'
    ? document.dispatchEvent(new CustomEvent('carmarket', { detail: { action: 'sell' } }))
    : document.dispatchEvent(new CustomEvent('sell')));
  $('#mk-find').onclick = () => document.dispatchEvent(new CustomEvent('lookup'));
  $('#mk-tabs').onclick = (e) => {
    if (e.target.closest('[data-open-trades]')) {
      return document.dispatchEvent(new CustomEvent('screen', { detail: { name: 'trades', source: 'market' } }));
    }
    const b = e.target.closest('[data-t]'); if (!b || b.dataset.t === S.tab) return;
    S.tab = b.dataset.t; renderTabs(); renderFilters(); loadTab();
  };
  bindFilters();
  bindSelectRows($('#mk-filters'), ({ id, value }) => {
    if (id === 'f-country') S.f.country = value;
    else if (id === 'f-rarity') S.f.rarity = value;
    else if (id === 'f-sort') S.f.sort = value;
    else if (id === 'h-country') S.hf.country = value;
    else if (id === 'h-rarity') S.hf.rarity = value;
    else return;
    paintFcount(); clearTimeout(ft); loadTab();
  });
  $('#mk-body').onclick = onBodyClick;
  addEventListener('scroll', checkMore, { passive: true });
  S.mounted = true;
}
export function showMarket() {
  syncBal();
  if (S.kind === 'cars') { document.dispatchEvent(new CustomEvent('carmarket', { detail: { action: 'show' } })); return; }
  if (S.dirty) { S.dirty = false; loadTab(); }
}

/* ---------- Раздел: номера или машины (шаг 18В) ---------- */
function paintKind() {
  const seg = (k, label) => `<button class="pp-tab${S.kind === k ? ' on' : ''}" role="tab" aria-selected="${S.kind === k}" data-kind="${k}">${label}</button>`;
  $('#mk-kind').innerHTML = seg('plates', 'Номера') + seg('cars', 'Машины');
  const cars = S.kind === 'cars';
  $('#mk-intro').textContent = cars ? 'Купите машину у другого игрока или выставьте свою на продажу.'
    : 'Найдите нужный номер или выставьте свой на продажу.';
  $('#mk-sell').textContent = cars ? '+ Продать машину' : '+ Продать номер';
  $('#mk-plates').hidden = cars; $('#mk-cars').hidden = !cars;
  $('.mk-summary').hidden = cars;
}
function setKind(kind) {
  if (S.kind === kind) return;
  S.kind = kind; paintKind(); paintSub();
  if (kind === 'plates') document.dispatchEvent(new CustomEvent('carmarket', { detail: { action: 'hide' } }));
}

/* ---------- Вкладки ---------- */
function renderTabs() {
  $('#mk-tabs').innerHTML = TABS.map(([id, n]) => `<button class="chip ${S.tab === id ? 'on' : ''}" data-t="${id}">${n}</button>`).join('') +
    '<button class="chip" data-open-trades>Обмены</button>';
}

/* ---------- Фильтры (сворачиваемая панель) ---------- */
const SORTS = [['new', 'Новые сначала'], ['price_asc', 'Дешевле'], ['price_desc', 'Дороже'], ['rarity', 'Редкие сначала']];
const countryOptions = () => [{ value: '', label: 'Все страны' }, ...Object.entries(COUNTRIES)
  .map(([code, value]) => ({ value: code, label: value.name, leadingHtml: flag(code) }))];
const rarityOptions = () => [{ value: '', label: 'Любая редкость' }, ...RARITY_ORDER
  .map((id) => ({ value: id, label: RARITY[id].name }))];
const filterSelect = (id, label, value, options, icon = false) => {
  const selected = options.find((option) => option.value === value) || options[0];
  const valueHtml = `${icon && value ? flag(value) : ''}<span>${esc(selected?.label ?? value)}</span>`;
  return selectRowMarkup({ id, label, value, valueHtml, options });
};

function activeCount() {
  const f = S.f;
  return [f.q.trim(), f.region.trim(), f.country, f.rarity, f.sort !== 'new' ? 1 : '', f.min, f.max].filter(Boolean).length;
}
function paintFcount() {
  const n = activeCount(), el = $('#f-n'); if (!el) return;
  el.hidden = !n; el.textContent = n;
}

function renderFilters() {
  const box = $('#mk-filters');
  if (S.tab === 'all') {
    const f = S.f;
    box.innerHTML = `<div class="fbar"><button class="fbtn ${S.fopen ? 'open' : ''}" id="f-toggle">Фильтры <i id="f-n" hidden></i><svg viewBox="0 0 24 24"><path d="M6 9l6 6 6-6"/></svg></button></div>
      <div class="card fpanel" id="f-panel" ${S.fopen ? '' : 'hidden'}>
        <label for="f-q">Поиск</label>
        <div class="frow"><input id="f-q" maxlength="32" autocomplete="off" spellcheck="false" placeholder="Серия, цифры или номер" value="${esc(f.q)}"><button class="btn" id="f-find">Найти</button></div>
        <div class="hint">Кириллица и латиница равнозначны: A777AA и А777АА найдутся вместе</div>
        <label for="f-region">Регион</label>
        <input id="f-region" maxlength="8" autocomplete="off" spellcheck="false" placeholder="77, 997, AA, NY" value="${esc(f.region)}">
        <div class="hint">Точное совпадение кода региона или штата</div>
        <div class="mk-select-grid">${filterSelect('f-country', 'Страна', f.country, countryOptions(), true)}
          ${filterSelect('f-rarity', 'Редкость', f.rarity, rarityOptions())}</div>
        ${filterSelect('f-sort', 'Порядок', f.sort, SORTS.map(([value, label]) => ({ value, label })))}
        <div class="f2"><div><label for="f-min">Цена от</label><input id="f-min" inputmode="numeric" maxlength="6" placeholder="1" value="${esc(f.min)}"></div>
          <div><label for="f-max">Цена до</label><input id="f-max" inputmode="numeric" maxlength="6" placeholder="100000" value="${esc(f.max)}"></div></div>
        <button class="btn ghost" id="f-reset">Сбросить</button>
      </div>`;
    paintFcount();
  } else if (S.tab === 'hist') {
    box.innerHTML = `<div class="card fpanel hf"><div class="mk-select-grid">${filterSelect('h-country', 'Страна', S.hf.country, countryOptions(), true)}
      ${filterSelect('h-rarity', 'Редкость', S.hf.rarity, rarityOptions())}</div></div>`;
  } else box.innerHTML = '';
}

function bindFilters() {
  const box = $('#mk-filters');
  const reload = () => { clearTimeout(ft); loadTab(); };
  const FIELD = { 'f-q': 'q', 'f-region': 'region', 'f-min': 'min', 'f-max': 'max' };
  box.addEventListener('input', (e) => {
    const k = FIELD[e.target.id]; if (!k) return;
    if (k === 'min' || k === 'max') e.target.value = e.target.value.replace(/\D/g, '');   // только цифры
    S.f[k] = e.target.value; paintFcount();
    clearTimeout(ft); ft = setTimeout(loadTab, 400);   // задержка 400 мс перед автозапросом
  });
  box.addEventListener('keydown', (e) => { if (e.key === 'Enter' && e.target.tagName === 'INPUT') { e.target.blur(); reload(); } });
  box.addEventListener('click', (e) => {
    const t = e.target.closest('#f-toggle');
    if (t) { S.fopen = !S.fopen; t.classList.toggle('open', S.fopen); $('#f-panel').hidden = !S.fopen; return; }
    if (e.target.closest('#f-find')) return reload();
    if (e.target.closest('#f-reset')) resetFilters();
  });
}
function resetFilters() { S.f = { ...DEF }; renderFilters(); loadTab(); }

/* ---------- Загрузка вкладок ---------- */
function loadTab() {
  clearTimeout(ft);
  live.reset();
  if (S.tab === 'all' || S.tab === 'hist') loadPaged(true);
  else if (S.tab === 'my') loadMy();
  else loadFav();
}

function query() {
  const p = new URLSearchParams({ page: S.page + 1, per_page: PER });
  if (S.tab === 'all') {
    const f = S.f;
    if (f.q.trim()) p.set('q', f.q.trim());
    if (f.region.trim()) p.set('region', f.region.trim().toUpperCase());
    if (f.country) p.set('country', f.country);
    if (f.rarity) p.set('rarity', f.rarity);
    p.set('sort', f.sort);
    if (f.min) p.set('min_price', f.min);
    if (f.max) p.set('max_price', f.max);
  } else {
    if (S.hf.country) p.set('country', S.hf.country);
    if (S.hf.rarity) p.set('rarity', S.hf.rarity);
  }
  return p;
}

function fail(e) {
  toast(e.message);
  $('#mk-body').innerHTML = `<div class="empty"><b>Не удалось загрузить</b>${esc(e.message)}<button class="btn" data-retry>Повторить</button></div>`;
}

async function loadPaged(reset) {
  const body = $('#mk-body');
  if (reset) {
    S.page = 0; S.pages = 1; S.items = []; S.byId.clear(); S.total = 0;
    body.innerHTML = `<div class="mk-count" id="mk-count"></div><div id="mk-list">${S.tab === 'all' ? skCards(3) : skRows(5)}</div><div id="mk-empty"></div><div class="loader" id="mk-loader" hidden>Загрузка…</div>`;
  } else if (S.loading || S.page >= S.pages) return;
  const id = ++S.req;   // ответы на устаревшие запросы (фильтр уже сменился) игнорируем
  S.loading = true;
  const first = S.page === 0, tab = S.tab;
  if (!first) $('#mk-loader').hidden = false;
  try {
    const d = await api(`/api/market/${tab === 'all' ? 'listings' : 'history'}?` + query());
    if (id !== S.req) return;
    S.page = d.page; S.pages = d.pages; S.total = d.total;
    const list = $('#mk-list');
    if (first) list.innerHTML = '';
    // Живые вставки и закрытия сдвигают страницы на сервере: уже показанные лоты не дублируем
    const items = tab === 'all' && !first ? d.items.filter((it) => !S.byId.has(it.id) && !$('#mk-list')?.querySelector(`[data-id="${CSS.escape(it.id)}"]`)) : d.items;
    if (tab === 'all') items.forEach((it) => S.byId.set(it.id, it));
    S.items.push(...items);
    list.insertAdjacentHTML('beforeend', items.map((it) => (tab === 'all' ? card(it) : saleRow(it))).join(''));
    if (d.laurels !== undefined) syncBal(d.laurels);
    paintCount(); paintEmpty();
  } catch (e) {
    if (id === S.req) {
      S.pages = S.page;   // ошибка: автоподгрузка останавливается, иначе checkMore повторял бы запрос без конца
      if (first) fail(e); else toast(e.message);
    }
  } finally {
    if (id === S.req) { S.loading = false; const l = $('#mk-loader'); if (l) l.hidden = true; setTimeout(checkMore, 0); }
  }
}

function paintCount() {
  const el = $('#mk-count'); if (!el) return;
  el.innerHTML = S.tab === 'hist' ? `Продаж: <b>${fmtNum(S.total)}</b>` : S.tab === 'all' ? `Объявлений: <b>${fmtNum(S.total)}</b>` : '';
}
function paintEmpty() {
  const el = $('#mk-empty'); if (!el) return;
  if (S.items.length) { el.innerHTML = ''; return; }
  if (S.tab === 'hist') el.innerHTML = '<div class="empty"><b>Продаж пока не было</b>Первые сделки появятся здесь</div>';
  else if (S.tab === 'fav') el.innerHTML = '<div class="empty"><b>Избранное пусто</b>Нажмите сердечко на объявлении, чтобы следить за номером</div>';
  else if (activeCount()) el.innerHTML = '<div class="empty"><b>Ничего не найдено</b>Измените фильтры или запрос<button class="btn ghost" data-reset>Сбросить фильтры</button></div>';
  else el.innerHTML = '<div class="empty"><b>Объявлений пока нет</b>Станьте первым: выставьте свой номер<button class="btn" data-sell>Продать номер</button></div>';
}

async function loadMy() {
  const body = $('#mk-body'), id = ++S.req;
  S.byId.clear(); S.loading = false;
  body.innerHTML = skCards(2) + skRows(3);
  try {
    const d = await getMy(true);
    if (id !== S.req) return;
    const listings = Array.isArray(d?.listings) ? d.listings : [];
    const sales = Array.isArray(d?.sales) ? d.sales : [];
    const purchases = Array.isArray(d?.purchases) ? d.purchases : [];
    const activeCount = Number.isFinite(Number(d?.active_count)) ? Number(d.active_count) : listings.length;
    const limit = d?.limit != null && Number.isFinite(Number(d.limit)) ? Number(d.limit) : '—';
    syncBal(d?.laurels);
    listings.forEach((l) => S.byId.set(l.id, l));
    body.innerHTML = `<div class="card mk-lim"><b>Сейчас на продаже</b><span>${activeCount} / ${limit}</span></div>` +
      (listings.length
        ? listings.map((l) => card(l, `Комиссия ${fmtNum(l.fee)} · вы получите <b>${LAU} ${fmtNum(l.payout)}</b>`)).join('')
        : '<div class="empty slim">Пока ничего не выставлено<button class="btn" data-sell>+ Продать номер</button></div>') +
      '<h2 class="sec">Мои продажи</h2>' +
      (sales.length
        ? sales.map((s) => histRow(s, `<b>+${fmtNum(s.payout)}</b><small>цена ${fmtNum(s.price)}, комиссия ${fmtNum(s.fee)}</small><small>${esc(s.buyer_nickname ?? 'Игрок')} · ${fmtDate(s.sold_at)}</small>`)).join('')
        : '<div class="empty slim">Продаж пока нет</div>') +
      '<h2 class="sec">Мои покупки</h2>' +
      (purchases.length
        ? purchases.map((s) => histRow(s, `<b>−${fmtNum(s.price)}</b><small>${esc(s.seller_nickname ?? 'Игрок')} · ${fmtDate(s.sold_at)}</small>`)).join('')
        : '<div class="empty slim">Покупок пока нет</div>');
  } catch (e) { if (id === S.req) fail(e); }
}

async function loadFav() {
  const body = $('#mk-body'), id = ++S.req;
  S.byId.clear(); S.items = []; S.loading = false;
  body.innerHTML = skCards(2);
  try {
    const d = await api('/api/market/favorites');
    if (id !== S.req) return;
    syncBal(d.laurels);
    S.items = d.items; d.items.forEach((it) => S.byId.set(it.id, it));
    const hidden = d.total_favorites - d.items.length;
    body.innerHTML = `<div class="mk-count">В избранном: <b>${d.total_favorites}</b>${hidden > 0 ? ` · сейчас не продаётся: ${hidden}` : ''}</div>` +
      `<div id="mk-list">${d.items.map((it) => card(it)).join('')}</div><div id="mk-empty"></div>`;
    paintEmpty();
  } catch (e) { if (id === S.req) fail(e); }
}

function checkMore() {   // подгрузка следующей страницы, когда низ страницы близко
  if (!S.mounted || S.kind !== 'plates' || S.loading || S.page >= S.pages || !$('#tab-market').classList.contains('active')) return;
  if (S.tab !== 'all' && S.tab !== 'hist') return;
  if (innerHeight + scrollY >= document.documentElement.scrollHeight - 500) loadPaged(false);
}

/* ---------- Действия в ленте ---------- */
function removeCard(id) {
  $('#mk-list')?.querySelector(`[data-id="${CSS.escape(id)}"]`)?.remove();
  S.items = S.items.filter((x) => x.id !== id); S.byId.delete(id);
  if (S.tab === 'all') S.total = Math.max(0, S.total - 1);
  paintCount(); paintEmpty();
}

async function onBodyClick(e) {
  if (e.target.closest('[data-sell]')) return document.dispatchEvent(new CustomEvent('sell'));
  if (e.target.closest('[data-reset]')) return resetFilters();
  if (e.target.closest('[data-retry]')) return loadTab();
  const btn = e.target.closest('[data-act]'); if (!btn) return;
  const it = S.byId.get(btn.closest('.lcard')?.dataset.id); if (!it) return;
  const act = btn.dataset.act;
  if (act === 'trade') return document.dispatchEvent(new CustomEvent('screen', { detail: { name: 'trades', player: { id: it.seller_id, nickname: it.seller_nickname }, source: 'market' } }));
  if (act === 'soon') return soon();
  if (act === 'clock') { haptic.tap(); return openSales(it.rarity); }
  if (act === 'buy') return confirmBuy(it, { onDone: () => removeCard(it.id), onFail: loadTab });
  if (act === 'cancel') {
    return busy(btn, async () => { await cancelListing(it.id); loadTab(); });
  }
  if (act === 'fav') {
    return busy(btn, async () => {
      try {
        const r = await api('/api/market/favorite', { method: 'POST', body: { listing_id: it.id } });
        it.is_favorite = r.is_favorite;
        btn.classList.toggle('on', r.is_favorite); haptic.sel();
        if (!r.is_favorite && S.tab === 'fav') removeCard(it.id);
      } catch (err) { haptic.err(); toast(err.message); }
    });
  }
}
