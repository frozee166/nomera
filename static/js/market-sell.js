/* Окно «Продать номер»: 1) выбор номера, 2) цена, 3) подтверждение.
   openSell(plate) — если передан номер со склада, окно сразу открывается на шаге 2. */
import { $, api, esc, toast, haptic } from './api.js';
import { RARITY, RARITY_ORDER, badge, flag } from './plate.js';
import { LAU, busy, calcFee, emitChanged, fmtNum, getMy, hideModal, pkey, plateHtml, showModal } from './market.js';
import { applySpin } from './profile.js';
import { sfx } from './sound.js';

// Быстрые цены по редкости (если по продажам нет средней)
const BASE = { common: 5, rare: 20, epic: 100, legendary: 500, mythic: 2000 };
const PER = 24;
const W = {};            // состояние окна
const avgCache = {};     // редкость -> средняя цена последних продаж

let timer;
const R = () => W.my?.rules ?? { fee_percent: 5, min_fee: 0, min_price: 1, max_price: 100000 };
const priceNum = () => (/^\d+$/.test(W.price) ? Number(W.price) : NaN);
const priceOk = () => { const p = priceNum(), r = R(); return Number.isInteger(p) && p >= r.min_price && p <= r.max_price; };

export async function openSell(plate) {
  Object.assign(W, { plate: plate || null, step: plate ? 2 : 1, price: '', q: '', rarity: '', items: [], page: 0, pages: 1, loading: false, req: 0, my: null, listed: new Set() });
  W.m = showModal('mk-sell', '<div class="mcard gold big" id="sell-card"><button class="mx" data-x aria-label="Закрыть">×</button><div class="loader">Загрузка…</div></div>');
  try {
    W.my = await getMy(true);   // свежий лимит и список уже выставленных
  } catch (e) {
    hideModal(W.m); toast(e.message); return;
  }
  W.listed = new Set(W.my.listings.map((l) => pkey(l.country, l.display)));
  if (W.my.active_count >= W.my.limit) {
    hideModal(W.m); toast(`Достигнут лимит объявлений: ${W.my.limit}. Снимите что-нибудь с продажи.`); return;
  }
  if (W.plate && W.listed.has(pkey(W.plate.country, W.plate.display))) {
    hideModal(W.m); toast('Этот номер уже на рынке'); return;
  }
  render();
}

const steps = (n) => `<div class="steps">${[1, 2, 3].map((i) => `<i class="${i <= n ? 'on' : ''}"></i>`).join('')}</div>`;
const card = () => $('#sell-card', W.m);
const X = '<button class="mx" data-x aria-label="Закрыть">×</button>';

function render() {
  if (W.step === 1) renderPick();
  else if (W.step === 2) renderPrice();
  else renderConfirm();
  card().scrollTop = 0;
}

/* ---------- Шаг 1: выбор номера ---------- */
function renderPick() {
  const c = card();
  c.onscroll = () => { if (c.scrollTop + c.clientHeight >= c.scrollHeight - 300) loadPlates(false); };
  c.innerHTML = `${X}${steps(1)}<div class="mt">Выберите номер</div>
    <input class="search" id="s-q" placeholder="Поиск по номеру" autocomplete="off" spellcheck="false" value="${esc(W.q)}">
    <div class="chips" id="s-chips"></div>
    <div id="s-body"></div>`;
  paintChips();
  $('#s-q', c).oninput = (e) => { clearTimeout(timer); const v = e.target.value; timer = setTimeout(() => { W.q = v; loadPlates(true); }, 400); };
  $('#s-chips', c).onclick = (e) => {
    const b = e.target.closest('[data-r]'); if (!b) return;
    W.rarity = W.rarity === b.dataset.r ? '' : b.dataset.r; paintChips(); loadPlates(true);
  };
  $('#s-body', c).onclick = (e) => {
    const b = e.target.closest('.scell'); if (!b || b.disabled) return;
    W.plate = W.items[+b.dataset.i]; W.step = 2; render();
  };
  loadPlates(true);
}
function paintChips() {
  $('#s-chips').innerHTML = `<button class="chip ${W.rarity === '' ? 'on' : ''}" data-r="">Все</button>` +
    [...RARITY_ORDER].reverse().map((r) => `<button class="chip r-${r} ${W.rarity === r ? 'on' : ''}" data-r="${r}"><i class="dot"></i>${RARITY[r].name}</button>`).join('');
}
async function loadPlates(reset) {
  const body = $('#s-body'); if (!body) return;
  if (reset) {
    W.page = 0; W.pages = 1; W.items = [];
    body.innerHTML = '<div class="sgrid" id="s-grid"></div><div id="s-empty"></div><div class="loader" id="s-loader">Загрузка…</div>';
  } else if (W.loading || W.page >= W.pages) return;
  const id = ++W.req;
  W.loading = true;
  try {
    const p = new URLSearchParams({ page: W.page + 1, per_page: PER });
    if (W.rarity) p.set('rarity', W.rarity);
    if (W.q.trim()) p.set('q', W.q.trim());
    const d = await api('/api/inventory?' + p);
    if (id !== W.req || !$('#s-grid')) return;
    const from = W.items.length;
    W.page = d.page; W.pages = d.pages; W.items.push(...d.items);
    $('#s-grid').insertAdjacentHTML('beforeend', d.items.map((it, k) => {
      const off = W.listed.has(pkey(it.country, it.display));
      return `<button class="scell r-${esc(it.rarity)} ${off ? 'off' : ''}" data-i="${from + k}" ${off ? 'disabled' : ''}>${plateHtml(it, 'sm')}
        <div class="im">${badge(it.rarity)}<span>${flag(it.country)}${esc(it.country)}</span></div>${off ? '<small class="onm">На рынке</small>' : ''}</button>`;
    }).join(''));
    $('#s-empty').innerHTML = W.items.length ? '' : ((d.counts?.total ?? 0) === 0
      ? '<div class="empty slim"><b>Склад пуст</b>Сначала выбейте номера в прокрутках</div>'
      : '<div class="empty slim"><b>Ничего не найдено</b>Измените запрос</div>');
  } catch (e) { if (id === W.req) { toast(e.message); $('#s-empty') && ($('#s-empty').innerHTML = `<div class="error">${esc(e.message)}</div>`); } }
  finally { if (id === W.req) { W.loading = false; $('#s-loader')?.setAttribute('hidden', ''); } }
}

/* ---------- Шаг 2: цена ---------- */
function quick() {
  const b = BASE[W.plate.rarity] ?? 10, out = [];
  const avg = avgCache[W.plate.rarity];
  if (avg) out.push({ v: avg, label: `Средняя ${fmtNum(avg)}` });
  [b, b * 2].forEach((v) => { if (!out.some((o) => o.v === v)) out.push({ v, label: fmtNum(v) }); });
  return out;
}
function paintQuick() {
  const el = $('#s-quick'); if (!el) return;
  el.innerHTML = quick().map((q) => `<button class="qp" data-v="${q.v}">${LAU} ${q.label}</button>`).join('');
}
function paintCalc() {
  const el = $('#s-calc'), next = $('#s-next'); if (!el) return;
  const r = R();
  if (!priceOk()) {
    el.innerHTML = `Укажите целую цену от ${fmtNum(r.min_price)} до ${fmtNum(r.max_price)} лавров.`;
    next.disabled = true; return;
  }
  const p = priceNum(), fee = calcFee(p, r);
  el.innerHTML = `Комиссия ${r.fee_percent}%: <b>−${fmtNum(fee)}</b><br>Вы получите <b class="g">${LAU} ${fmtNum(Math.max(0, p - fee))}</b> лавров`;
  next.disabled = false;
}
function renderPrice() {
  const c = card(), p = W.plate;
  c.onscroll = null;
  c.innerHTML = `${X}${steps(2)}<div class="mt">Цена</div>
    <div class="mplate">${plateHtml(p, 'lg')}</div><div class="cen">${badge(p.rarity, 'lg')}</div>
    <label for="s-price">Цена в лаврах</label>
    <input id="s-price" inputmode="numeric" maxlength="6" autocomplete="off" placeholder="От ${R().min_price} до ${fmtNum(R().max_price)}" value="${esc(W.price)}">
    <div class="qprices" id="s-quick"></div>
    <div class="calc" id="s-calc"></div>
    <div class="mb2"><button class="btn ghost" id="s-back">Назад</button><button class="btn" id="s-next" disabled>Далее</button></div>`;
  paintQuick(); paintCalc();
  const inp = $('#s-price', c);
  inp.oninput = () => { inp.value = inp.value.replace(/\D/g, ''); W.price = inp.value; paintCalc(); };
  $('#s-quick', c).onclick = (e) => {
    const b = e.target.closest('[data-v]'); if (!b) return;
    inp.value = W.price = b.dataset.v; paintCalc(); haptic.sel();
  };
  $('#s-back', c).onclick = () => { W.step = 1; render(); };
  $('#s-next', c).onclick = () => { if (priceOk()) { W.step = 3; render(); } };
  loadAvg(p.rarity);
}
async function loadAvg(rarity) {   // средняя цена последних продаж этой редкости (если они были)
  if (rarity in avgCache) { return; }
  try {
    const d = await api('/api/market/history?' + new URLSearchParams({ rarity, per_page: 20 }));
    avgCache[rarity] = d.items.length ? Math.max(1, Math.round(d.items.reduce((s, x) => s + x.price, 0) / d.items.length)) : 0;
    if (W.step === 2 && W.plate?.rarity === rarity) paintQuick();
  } catch { avgCache[rarity] = 0; }   // не критично: останутся фиксированные цены
}

/* ---------- Шаг 3: подтверждение ---------- */
function renderConfirm() {
  const c = card(), p = W.plate, price = priceNum(), fee = calcFee(price, R());
  c.onscroll = null;
  c.innerHTML = `${X}${steps(3)}<div class="mt">Подтверждение</div>
    <div class="mplate">${plateHtml(p, 'lg')}</div><div class="cen">${badge(p.rarity, 'lg')}</div>
    <p class="ask">Выставить номер <b>${esc(p.display)}</b> за <b>${LAU} ${fmtNum(price)}</b> лавров?</p>
    <div class="bal-rows"><div class="brow">Комиссия ${R().fee_percent}%<b>−${fmtNum(fee)}</b></div>
      <div class="brow">Вы получите<b>${LAU} ${fmtNum(Math.max(0, price - fee))}</b></div></div>
    <div class="error" id="s-err"></div>
    <div class="mb2"><button class="btn ghost" id="s-back">Назад</button><button class="btn" id="s-ok">Выставить</button></div>`;
  $('#s-back', c).onclick = () => { W.step = 2; render(); };
  const ok = $('#s-ok', c);
  ok.onclick = () => busy(ok, async () => {   // антидубль: кнопка заблокирована на время запроса
    $('#s-err').textContent = '';
    try {
      const r = await api('/api/market/list', { method: 'POST', body: { plate_display: p.display, country: p.country, price } });
      applySpin({ laurels: r.laurels });
      haptic.ok();
      toast(`Номер ${p.display} выставлен за ${fmtNum(price)} лавров`);
      hideModal(W.m);
      emitChanged();
      document.dispatchEvent(new CustomEvent('market:tab', { detail: 'my' }));   // сначала вкладка, потом переход
      document.dispatchEvent(new CustomEvent('nav', { detail: 'market' }));
    } catch (e) {
      sfx.play('fail'); haptic.err(); $('#s-err').textContent = e.message; toast(e.message);
    }
  });
}
