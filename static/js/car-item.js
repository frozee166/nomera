/* Машина как предмет (шаг 18В): карточка машины в списках и общее окно машины.
   Окно одно на гараж и профиль (openCarWindow): полноэкранное, в общем стеке окон (ключ car:UID),
   поэтому профиль → машина → история владения → профиль владельца → «Назад» возвращаются по порядку.
   Своя машина: профиль, номер, закрепление (лимит с сервера, 409 — диалог), история, продажа магазину
   (пока машина на рынке — нельзя, кнопка объясняет почему), «Продать на рынке» / «Снять с продажи» (фаза 3,
   car-market.js). Чужая: лайк и история.
   Номер на машине — общее правило renderCar / renderCarViewer (car-view.js), ничего своего здесь нет.
   API: GET /api/garage, POST /api/garage/pin, POST /api/likes (kind car), POST /api/profile/car,
        POST /api/garage/plate, POST /api/garage/plate/remove, POST /api/cars/sell.
   Косметика машины (шаг 20): блок «Спецсигнал» у своей машины — только если в каталоге (GET /api/cosmetics)
   есть предметы car_signal. Купленное лежит на машине (item.cosmetics.owned) и уходит с ней; пока машина
   на рынке, менять нельзя. POST /api/garage/cosmetic/buy {uid, item_id}, POST /api/garage/cosmetic {uid, slot, item_id|null}.
   После любого изменения — событие cars:changed (гараж и профиль перечитают списки). */
import { api, esc, haptic, laurel, toast } from './api.js';
import { applySpin } from './profile.js';
import { RARITY, RARITY_ORDER, renderPlate } from './plate.js';
import { emitChanged, fmtNum, LAU } from './market.js';
import { openPlatePicker } from './plate-picker.js';
import { renderCar, renderCarViewer, openModal, openStacked, specsHtml, catalogStats, carBurst, cid, TIER_ROMAN } from './car-view.js';
import { icon, infoDialog, likeBtn, likeCount, toggleLike } from './likes.js';
import { openCarHistory } from './plate-history.js';
import { openCarSell, cancelCarListing } from './car-market.js';
import { sfx } from './sound.js';

const WHY_LISTED = 'Машина выставлена на рынок. Чтобы продать её магазину, сначала снимите её с продажи.';
const WHY_LISTED_COS = 'Машина выставлена на рынок: спецсигнал сейчас менять нельзя. Снимите её с продажи, чтобы надеть, снять или купить сигнал.';

/* Косметика машины (шаг 20): тип каталога -> слот машины (как cosmetics_data.CAR_TYPES) */
const CAR_SLOTS = { car_signal: 'signal' };
let carCatalog = null;   // промис: предметы для машин из GET /api/cosmetics (for_car); на сессию
function carCosmetics() {
  if (!carCatalog) {
    carCatalog = api('/api/cosmetics').then((d) => (d.items || []).filter((x) => x.for_car && CAR_SLOTS[x.type]))
      .catch((e) => { carCatalog = null; throw e; });
  }
  return carCatalog;
}

export const carsChanged = () => document.dispatchEvent(new CustomEvent('cars:changed'));
const profileChanged = () => document.dispatchEvent(new CustomEvent('profilecar:changed'));

// Номер текстом не пишется (у моноширинного шрифта ноль перечёркнут): мелкий знак той же SVG-модели
export const plateLine = (p) => (p ? `<span>Номер:</span>${renderPlate(p, 'sm')}` : 'Номер не установлен');
export const tierChip = (tier) => `<span class="cw-tier">Класс ${esc(TIER_ROMAN[tier] ?? tier)}</span>`;
export const PROF_MARK = '<span class="g-prof"><svg viewBox="0 0 24 24"><path d="M12 3.5l2.6 5.3 5.9.9-4.3 4.1 1 5.8L12 16.9l-5.2 2.7 1-5.8-4.3-4.1 5.9-.9z"/></svg>В профиле</span>';
export const pinMark = () => `<span class="ci-pin" title="Закреплена" aria-label="Закреплена">${icon('i-pin')}</span>`;
export const marketMark = (price) => `<span class="onmk ci-onmk">На рынке${price != null ? ` · ${fmtNum(price)} ${LAU}` : ''}</span>`;
const likeAttr = (uid) => `data-like-car="${esc(uid)}"`;
// Все нарисованные кнопки лайка этой машины (карточка в списке и окно)
const likeBtns = (uid) => document.querySelectorAll(`[data-like-car="${CSS.escape(String(uid))}"]`);

/* ---------- Карточка машины в списке профиля (шаг 18В) ----------
   it — элемент GET /api/players/{id}/cars; like — {liked, likes} (общий с окном машины). */
export function carCard(it, { me, like }) {
  const c = it.car, el = document.createElement('article');
  el.className = `ci t-${esc(c.tier)}${it.pinned ? ' pinned' : ''}${it.in_profile ? ' in-prof' : ''}`;
  el.dataset.uid = it.uid;
  el.tabIndex = 0;
  el.setAttribute('role', 'button');
  el.innerHTML = `<div class="ci-top"><span class="ci-name"><b>${esc(c.title)}</b>${tierChip(c.tier)}</span>
      <span class="ci-marks">${it.in_profile ? PROF_MARK : ''}${it.pinned ? pinMark() : ''}</span></div>
    <div class="ci-img"></div>
    ${it.on_market ? `<div class="ci-mk">${marketMark(it.market_price)}</div>` : ''}
    <div class="ci-bot"><span class="g-plate${it.plate ? '' : ' none'}">${plateLine(it.plate)}</span>
      ${me ? likeCount(it.likes) : likeBtn(like, `data-like ${likeAttr(it.uid)}`)}</div>`;
  el.querySelector('.ci-img').append(renderCar(c, it.plate, { fit: 'content' }));
  return el;
}

/* ---------- Окно машины ----------
   uid — экземпляр; mine — своя машина. Для своей: item (элемент /api/garage) и profileId, если есть,
   иначе окно само читает /api/garage. Для чужой: item (элемент /api/players/{id}/cars), owner — карточка
   владельца (флаги блокировки для лайка), like — общий {liked, likes}. */
export function openCarWindow(opts) {
  return openStacked(`car:${opts.uid}`, () => build(opts));
}

async function loadMine(uid) {
  const d = await api('/api/garage');
  if (d.laurels !== undefined) applySpin({ laurels: d.laurels });
  return { item: (d.items || []).find((x) => x.uid === uid) || null, profileId: d.profile_car_id ?? null };
}

function build({ uid, mine, item, profileId = null, owner = null, like = null }) {
  const m = openModal(`<div class="mcard ph cwin"><div class="ph-head"><button class="ph-back" data-x>‹ Назад</button><div class="ph-title">${mine ? 'Моя машина' : 'Машина игрока'}</div></div>
    <div class="cwin-body"><div class="ph-sk"><i></i><i></i><i></i></div></div></div>`, { cls: 'full' });
  const body = m.el.querySelector('.cwin-body');
  const S = { item: mine && item?.sell_price != null ? item : null, profileId, busy: false, carEl: null };
  if (!mine) S.item = item;
  sfx.play('engine');

  const q = (s) => body.querySelector(s);
  const carId = () => cid(S.item.car);

  function paint() {
    const it = S.item, c = it.car;
    body.className = `cwin-body t-${esc(c.tier)}`;   // цвет класса машины (--rc) для плашки «Класс»
    body.innerHTML = `<div class="cw-img"></div>
      <div class="cw-title"><b>${esc(c.title)}</b>${c.subtitle ? `<small>${esc(c.subtitle)}</small>` : ''}</div>
      <div class="cw-meta">${tierChip(c.tier)}<span class="g-plate${it.plate ? '' : ' none'}" data-plate>${plateLine(it.plate)}</span></div>
      <div class="cwin-marks" data-marks></div>
      <div class="pp-acts cwin-acts" data-acts></div>
      ${mine ? '<div class="gw-btns" data-btns></div><section class="cw-cos" data-cos hidden></section>' : ''}
      <div class="cwin-specs" data-specs></div>`;
    S.carEl = renderCarViewer(c, it.plate || null, { view: !mine && it.in_profile ? it.profile_car_view || undefined : undefined });
    q('.cw-img').append(S.carEl);
    q('[data-specs]').innerHTML = c.specs ? specsHtml(c, null) : '';
    if (c.specs) catalogStats().then((st) => { if (st && m.el.isConnected && q('[data-specs]')) q('[data-specs]').innerHTML = specsHtml(c, st); });
    paintState();
  }

  function paintState() {
    const it = S.item;
    const inProfile = mine ? carId() === S.profileId : !!it.in_profile;
    q('[data-marks]').innerHTML = [inProfile ? PROF_MARK : '', it.pinned ? `<span class="ci-tag">${icon('i-pin')}Закреплена</span>` : '',
      it.on_market ? marketMark(it.market_price) : ''].join('');
    q('[data-marks]').hidden = !(inProfile || it.pinned || it.on_market);
    const hist = it.uid ? `<button class="pp-act" data-hist>${icon('i-history')}<span>История владения</span></button>` : '';
    if (mine) {
      paintCos();
      const pin = it.uid ? `<button class="pp-act${it.pinned ? ' on' : ''}" data-pin aria-pressed="${!!it.pinned}">${icon('i-pin')}<span>${it.pinned ? 'Открепить' : 'Закрепить'}</span></button>` : '';
      q('[data-acts]').innerHTML = `${likeCount(it.likes)}${hist}${pin}`;
      paintBtns();
    } else {
      q('[data-acts]').innerHTML = `${likeBtn(like, `data-like ${likeAttr(it.uid)}`)}${hist}`;
    }
    const plate = q('[data-plate]');
    plate.className = `g-plate${it.plate ? '' : ' none'}`;
    plate.innerHTML = plateLine(it.plate);
  }

  function paintBtns() {
    const it = S.item, inProfile = carId() === S.profileId;
    q('[data-btns]').innerHTML = `${inProfile
      ? '<button class="btn ghost" data-unprof>Снять с профиля</button>'
      : '<button class="btn gw-toprof" data-prof>Поставить в профиль</button>'}
      <button class="btn" data-set>${it.plate ? 'Сменить номер' : 'Поставить номер'}</button>
      ${it.plate ? '<button class="btn ghost" data-rm>Снять номер</button>' : ''}
      ${it.on_market
    ? `<button class="btn ghost" data-mkcancel>Снять с продажи · ${fmtNum(it.market_price)} ${LAU}</button>`
    : '<button class="btn gw-mk" data-mksell>Продать на рынке</button>'}
      <button class="btn ghost dng${it.on_market ? ' off' : ''}" data-sell aria-disabled="${!!it.on_market}">Продать магазину за ${esc(it.sell_price)} лавров</button>
      ${it.on_market ? `<p class="cwin-why">${esc(WHY_LISTED)}</p>` : ''}`;
  }

  /* ---------- Спецсигнал (шаг 20): секция есть, только если в каталоге есть сигналы ---------- */
  function paintCos() {
    const box = q('[data-cos]'); if (!box) return;
    if (!S.signals) {
      carCosmetics().then((list) => { S.signals = list; if (m.el.isConnected) paintCos(); }).catch(() => {});
      return;
    }
    const it = S.item, cos = it.cosmetics || {}, owned = new Set(cos.owned || []);
    const on = cos.equipped?.signal?.id ?? null;
    const list = S.signals.filter((x) => x.type === 'car_signal' && (x.available || owned.has(x.id) || x.id === on));
    box.hidden = !list.length;
    if (!list.length) { box.innerHTML = ''; return; }
    const listed = !!it.on_market;
    const row = (x) => {
      const p = x.price || {}, mineItem = owned.has(x.id) || p.kind === 'free';
      const st = x.id === on ? '<span class="lk-st on">Надето</span>'
        : owned.has(x.id) ? '<span class="lk-st own">Куплено</span>'
          : p.kind === 'laurels' ? `<span class="lk-st price">${laurel()} ${fmtNum(p.amount)}</span>` : '<span class="lk-st">Бесплатно</span>';
      const btn = x.id === on ? `<button class="btn ghost lk-btn${listed ? ' lk-off' : ''}" data-cos-off="${esc(x.id)}">Снять</button>`
        : mineItem ? `<button class="btn lk-btn${listed ? ' lk-off' : ''}" data-cos-on="${esc(x.id)}">Надеть</button>`
          : p.kind === 'laurels' ? `<button class="btn lk-btn${listed ? ' lk-off' : ''}" data-cos-buy="${esc(x.id)}">Купить</button>` : '';
      return `<div class="cw-cos-row r-${esc(x.rarity)}"><span class="cw-cos-info"><b>${esc(x.title)}</b><small>${esc(RARITY[x.rarity]?.name ?? x.rarity)}</small></span>${st}${btn}</div>`;
    };
    box.innerHTML = `<h3 class="cw-cos-h">Спецсигнал</h3>
      <p class="cw-cos-p">Сигнал остаётся на машине: при продаже он перейдёт новому владельцу.</p>
      ${list.map(row).join('')}${listed ? `<p class="cwin-why">${esc(WHY_LISTED_COS)}</p>` : ''}`;
  }

  async function cosEquip(itemId) {
    lock(true);
    try {
      const r = await api('/api/garage/cosmetic', { method: 'POST', body: { uid, slot: 'signal', item_id: itemId } });
      if (r.item) S.item = r.item;
      haptic.ok(); toast(itemId ? 'Спецсигнал надет' : 'Спецсигнал снят');
      carsChanged();
    } catch (e) { cosFail(e); }
    finally { lock(false); if (m.el.isConnected) paintState(); }
  }

  function cosFail(e) {
    if (e.code === 'car_listed') { sfx.play('fail'); haptic.err(); infoDialog(WHY_LISTED_COS); refreshMine().catch(() => {}); return; }
    fail(e);
    refreshMine().catch(() => {});
  }

  function cosBuy(x) {
    const price = Number(x.price?.amount) || 0;
    const cm = openModal(`<div class="mcard gold"><button class="mx" data-x aria-label="Закрыть">×</button>
      <div class="mt">Купить «${esc(x.title)}»?</div>
      <p class="ask">Спецсигнал для ${esc(S.item.car.title)} за <b>${fmtNum(price)}</b> ${LAU}<br><small class="cw-cos-p">Он останется на этой машине и перейдёт к новому владельцу при продаже.</small></p>
      <div class="mb2"><button class="btn ghost" data-x>Отмена</button><button class="btn" data-go>Купить</button></div></div>`, { top: true });
    const go = cm.el.querySelector('[data-go]');
    go.onclick = async () => {
      if (go.disabled || S.busy) return;
      go.disabled = true; lock(true);
      try {
        const r = await api('/api/garage/cosmetic/buy', { method: 'POST', body: { uid, item_id: x.id } });
        cm.close();
        if (r.item) S.item = r.item;
        if (r.laurels !== undefined) applySpin({ laurels: r.laurels });
        sfx.play('coins'); haptic.ok(); toast(`Куплено: «${esc(x.title)}»`, { html: true });
        carsChanged();
      } catch (e) { cm.close(); cosFail(e); }
      finally { lock(false); if (m.el.isConnected) paintState(); }
    };
  }

  const lock = (on) => {
    S.busy = on;
    body.querySelectorAll('[data-btns] button, [data-acts] button, [data-cos] button').forEach((b) => { b.disabled = on; });
  };
  const fail = (e) => { sfx.play('fail'); haptic.err(); infoDialog(e.message); };

  async function refreshMine() {   // свежие данные своей машины после действия
    const d = await loadMine(uid);
    if (!m.el.isConnected) return;
    if (!d.item) { m.close(); return; }
    S.item = d.item; S.profileId = d.profileId;
    paintState();
  }

  body.addEventListener('click', (e) => {
    if (e.target.closest('[data-retry]')) { start(); return; }
    if (!S.item || S.busy) return;
    const it = S.item;
    if (e.target.closest('[data-hist]')) { openCarHistory({ uid: it.uid, car: it.car, plate: it.plate }); return; }
    if (!mine) {
      if (e.target.closest('[data-like]')) toggleLike(owner, 'car', it.uid, like, () => likeBtns(it.uid));
      return;
    }
    const cosBtn = e.target.closest('[data-cos-on],[data-cos-off],[data-cos-buy]');
    if (cosBtn) {
      if (it.on_market) { infoDialog(WHY_LISTED_COS); return; }   // пока машина на рынке — менять нельзя
      if (cosBtn.dataset.cosOn) cosEquip(cosBtn.dataset.cosOn);
      else if (cosBtn.dataset.cosOff) cosEquip(null);
      else { const x = S.signals?.find((y) => y.id === cosBtn.dataset.cosBuy); if (x) cosBuy(x); }
      return;
    }
    if (e.target.closest('[data-pin]')) togglePin();
    else if (e.target.closest('[data-prof]')) setProfile(true);
    else if (e.target.closest('[data-unprof]')) setProfile(false);
    else if (e.target.closest('[data-set]')) pickPlate();
    else if (e.target.closest('[data-rm]')) removePlate();
    else if (e.target.closest('[data-mksell]')) openCarSell(it, { onDone: () => refreshMine().catch(() => {}) });
    else if (e.target.closest('[data-mkcancel]')) cancelMarket();
    else if (e.target.closest('[data-sell]')) { if (it.on_market) infoDialog(WHY_LISTED); else confirmSell(); }
  });

  async function togglePin() {
    lock(true);
    try {
      const r = await api('/api/garage/pin', { method: 'POST', body: { uid, pinned: !S.item.pinned } });
      S.item = { ...S.item, pinned: r.pinned };
      haptic.tap?.();
      carsChanged();
    } catch (e) { fail(e); }   // в том числе лимит закреплённых (409)
    finally { lock(false); if (m.el.isConnected) paintState(); }
  }

  // Поставить в профиль: с тем ракурсом, который сейчас открыт в окне
  async function setProfile(on) {
    lock(true);
    try {
      const reqBody = on ? { car_id: carId(), view: S.carEl.view() } : { car_id: null };
      await api('/api/profile/car', { method: 'POST', body: reqBody });
      S.profileId = on ? carId() : null;
      profileChanged(); carsChanged();
      haptic.ok(); toast(on ? 'Машина в профиле и в топе' : 'Машина снята с профиля');
    } catch (e) { fail(e); }
    finally { lock(false); if (m.el.isConnected) paintState(); }
  }

  const applyFresh = (r) => {
    if (r.item) S.item = r.item;
    S.carEl.setPlate(S.item.plate, true);   // номер на картинке меняется сразу, с вспышкой
    paintState();
    emitChanged(); carsChanged();           // склад, рынок, гараж и профиль перечитаются
  };

  async function pickPlate() {
    const res = await openPlatePicker({
      title: S.item.plate ? 'Сменить номер' : 'Поставить номер',
      hint: 'Выберите один номер. Здесь только ваши свободные номера: не на рынке и не на другой машине.',
      rarities: RARITY_ORDER, allRarities: true, rarityFilter: false, countries: [],
      url: '/api/garage/plate-candidates',
      limit: 1, min: 1, single: true, selectAll: false,
      confirmText: (n) => (n ? 'Поставить номер' : 'Выберите номер'),
    });
    if (!res || !res.size || !m.el.isConnected) return;
    const [pid] = [...res.entries()][0];
    lock(true);
    try {
      const r = await api('/api/garage/plate', { method: 'POST', body: { car_id: carId(), plate_id: String(pid) } });
      applyFresh(r); sfx.play('engine'); haptic.ok(); toast('Номер установлен');
    } catch (e) { fail(e); }
    finally { lock(false); }
  }

  async function removePlate() {
    lock(true);
    try {
      const r = await api('/api/garage/plate/remove', { method: 'POST', body: { car_id: carId() } });
      applyFresh(r); haptic.ok(); toast('Номер снят и вернулся на склад');
    } catch (e) { fail(e); }
    finally { lock(false); }
  }

  async function cancelMarket() {
    lock(true);
    try {
      await cancelCarListing(S.item.market_listing_id);
      await refreshMine();
    } catch (e) { fail(e); }
    finally { lock(false); }
  }

  function confirmSell() {
    const it = S.item, c = it.car;
    const cm = openModal(`<div class="mcard gold"><button class="mx" data-x aria-label="Закрыть">×</button>
      <div class="mt">Продать ${esc(c.title)} магазину?</div>
      <p class="ask">${it.plate ? 'Установленный номер вернётся на склад.<br>' : ''}Вы получите <b>${esc(it.sell_price)}</b> ${LAU}</p>
      <div class="mb2"><button class="btn ghost" data-x>Отмена</button><button class="btn" data-go>Продать</button></div></div>`, { top: true });
    const go = cm.el.querySelector('[data-go]');
    go.onclick = async () => {
      if (go.disabled || S.busy) return;
      S.busy = true; go.disabled = true;
      try {
        const r = await api('/api/cars/sell', { method: 'POST', body: { car_id: carId() } });
        cm.close(); m.close();
        applySpin({ laurels: r.laurels });
        if (S.profileId === carId()) profileChanged();   // сервер снял выбор при продаже
        emitChanged(); carsChanged();                     // освобождённый номер появится на складе
        sfx.play('coins'); carBurst(); haptic.ok(); toast(`Машина продана: +${r.payout} лавров`);
      } catch (e) {
        cm.close(); fail(e);
        refreshMine().catch(() => {});   // состояние могло измениться (уже продана, выставлена на рынок)
      } finally { S.busy = false; }
    };
  }

  async function start() {
    if (S.item) { paint(); return; }
    body.innerHTML = '<div class="ph-sk"><i></i><i></i><i></i></div>';
    try {
      const d = await loadMine(uid);
      if (!m.el.isConnected) return;
      if (!d.item) { body.innerHTML = '<div class="tr-empty">Этой машины больше нет в вашем гараже.</div>'; return; }
      S.item = d.item; S.profileId = d.profileId;
      paint();
    } catch (e) {
      if (m.el.isConnected) body.innerHTML = `<div class="tr-empty">${esc(e.message)}<button class="btn ghost" data-retry>Повторить</button></div>`;
    }
  }
  start();
  return m;
}
