/* Мой гараж (шаг 6Б). Экран внутри «Ещё»: openGarage(box) / closeGarage().
   API: GET /api/garage, GET /api/garage/plate-candidates (через plate-picker.js), POST /api/garage/plate,
        POST /api/garage/plate/remove, POST /api/cars/sell, POST /api/profile/car (шаг 13А: машина в профиле). */
import { $, api, esc, toast, haptic } from './api.js';
import { applySpin } from './profile.js';
import { RARITY_ORDER, renderPlate } from './plate.js';
import { emitChanged } from './market.js';
import { openPlatePicker } from './plate-picker.js';
import { renderCar, renderCarViewer, openModal, closeAllModals, specsHtml, catalogStats, carBurst, keyStatsHtml, cid, TIER_ROMAN } from './car-view.js';
import { sfx } from './sound.js';

const CONFIRM_DELAY = 1500;
const LAU = '🌿';
const G = { box: null, items: [], busy: false, req: 0, profileId: null };
const idOf = (it) => it.id ?? it.plate_id;
const find = (id) => G.items.find((x) => cid(x.car) === id);

/* ---------- Вход / выход ---------- */
export async function openGarage(box) {
  Object.assign(G, { box, items: [], busy: false, profileId: null });
  const my = ++G.req;
  box.innerHTML = `<div class="gg">
    <h1 class="h1 sm">Мой гараж</h1><p class="sub-p">Ваши машины и номера.</p>
    <div class="card g-sum" id="g-sum"></div>
    <div id="g-list"></div>
    <p class="g-note">Номера на машинах нельзя продавать и сжигать, пока они установлены.</p></div>`;
  $('#g-list', box).innerHTML = skeleton();
  $('#g-list', box).onclick = (e) => {
    const c = e.target.closest('.g-card'); if (!c) return;
    haptic.tap(); openItem(+c.dataset.id);
  };
  await reload(my);
}

export function closeGarage() {
  G.box = null; G.req++;
  closeAllModals();
}

async function reload(my = G.req) {
  const box = G.box;
  try {
    const d = await api('/api/garage');
    if (my !== G.req || G.box !== box) return;
    G.items = d.items || [];
    G.profileId = d.profile_car_id ?? null;
    if (d.laurels !== undefined) applySpin({ laurels: d.laurels });
    paintList();
  } catch (e) {
    if (my !== G.req || G.box !== box) return;
    $('#g-sum', box).innerHTML = '';
    $('#g-list', box).innerHTML = `<div class="empty"><b>Гараж недоступен</b>${esc(e.message)}<br><button class="btn" id="g-retry">Повторить</button></div>`;
    $('#g-retry', box).onclick = () => { $('#g-list', box).innerHTML = skeleton(); reload(my); };
  }
}

/* ---------- Список ---------- */
const skeleton = () => Array.from({ length: 2 }, () =>
  '<div class="g-card sk t-1"><i style="width:100%;aspect-ratio:1"></i><i style="height:18px;width:60%;margin-top:10px"></i><i style="height:13px;width:80%;margin-top:8px"></i></div>').join('');

// Номер текстом не пишется (у моноширинного шрифта ноль перечёркнут): мелкий знак той же SVG-модели
const plateLine = (p) => (p ? `<span>Номер:</span>${renderPlate(p, 'sm')}` : 'Номер не установлен');

function card(item) {
  const c = item.car, b = document.createElement('button');
  b.className = `g-card t-${esc(c.tier)}`;
  b.dataset.id = cid(c);
  const inProfile = cid(c) === G.profileId;
  if (inProfile) b.classList.add('in-prof');
  b.innerHTML = `<span class="g-img"></span>${inProfile ? PROF_MARK : ''}
    <span class="g-name"><b>${esc(c.title)}</b><small>${esc(c.subtitle)}</small></span>
    <span class="g-stats">${keyStatsHtml(c)}</span>
    <span class="g-plate ${item.plate ? '' : 'none'}">${plateLine(item.plate)}</span>`;
  b.querySelector('.g-img').append(renderCar(c, item.plate));
  return b;
}

// Отметка машины, выбранной для профиля и топа
const PROF_MARK = '<span class="g-prof"><svg viewBox="0 0 24 24"><path d="M12 3.5l2.6 5.3 5.9.9-4.3 4.1 1 5.8L12 16.9l-5.2 2.7 1-5.8-4.3-4.1 5.9-.9z"/></svg>В профиле</span>';

// Машина профиля сменилась: топ и «Моя машина» перечитают данные
const profileChanged = () => document.dispatchEvent(new CustomEvent('profilecar:changed'));

function repaintCard(id) {
  const it = find(id), old = G.box?.querySelector(`.g-card[data-id="${id}"]`);
  if (it && old) old.replaceWith(card(it));
}

function paintSum() {
  const value = G.items.reduce((s, x) => s + (x.car.price || 0), 0);   // сумма текущих цен каталога, как считает сервер
  $('#g-sum', G.box).innerHTML = `Машин: <b>${esc(G.items.length)}</b> · Стоимость коллекции: <b>${esc(value)}</b> ${LAU}`;
}

function paintList() {
  const box = $('#g-list', G.box);
  paintSum();
  if (!G.items.length) {
    box.innerHTML = '<div class="empty"><b>Гараж пуст</b>Загляните в Магазин авто<br><button class="btn" id="g-go">Магазин авто</button></div>';
    $('#g-go', box).onclick = () => document.dispatchEvent(new CustomEvent('screen', { detail: 'carshop' }));
    return;
  }
  box.innerHTML = '';
  const frag = document.createDocumentFragment();
  for (const it of G.items) frag.append(card(it));
  box.append(frag);
}

function replaceItem(fresh) {   // свежая карточка из ответа API (установка/снятие номера)
  const id = cid(fresh.car);
  const i = G.items.findIndex((x) => cid(x.car) === id);
  if (i < 0) return null;
  G.items[i] = fresh;
  const old = G.box?.querySelector(`.g-card[data-id="${id}"]`);
  if (old) old.replaceWith(card(fresh));
  return fresh;
}

/* ---------- Окно машины ---------- */
function openItem(carId) {
  let item = find(carId); if (!item) return;
  const c0 = item.car;
  const m = openModal(`<div class="mcard big cw t-${esc(c0.tier)}">
    <button class="mx" data-x aria-label="Закрыть">×</button>
    <div class="cw-img"></div>
    <div class="cw-title"><b>${esc(c0.title)}</b><small>${esc(c0.subtitle)}</small></div>
    <div class="cw-meta"><span class="cw-tier">Класс ${esc(TIER_ROMAN[c0.tier] ?? c0.tier)}</span><span class="g-plate" id="gw-plate"></span></div>
    <div id="gw-specs"></div>
    <div class="gw-btns" id="gw-btns"></div></div>`);
  sfx.play('engine');
  const q = (s) => m.el.querySelector(s);
  const carEl = renderCarViewer(c0, item.plate);
  q('.cw-img').append(carEl);
  q('#gw-specs').innerHTML = specsHtml(c0, null);
  catalogStats().then((st) => { if (st && m.el.isConnected) q('#gw-specs').innerHTML = specsHtml(c0, st); });

  const paintPlate = () => { const e = q('#gw-plate'); e.className = 'g-plate' + (item.plate ? '' : ' none'); e.innerHTML = plateLine(item.plate); };
  const paintBtns = () => {
    const inProfile = carId === G.profileId;
    q('#gw-btns').innerHTML = `${inProfile
      ? `<div class="gw-prof">${PROF_MARK}<button class="btn ghost" id="gw-unprof">Снять с профиля</button></div>`
      : '<button class="btn gw-toprof" id="gw-prof">Поставить в профиль</button>'}
      <button class="btn" id="gw-set">${item.plate ? 'Сменить номер' : 'Поставить номер'}</button>
      ${item.plate ? '<button class="btn ghost" id="gw-rm">Снять номер</button>' : ''}
      <button class="btn ghost dng" id="gw-sell">Продать машину за ${esc(item.sell_price)} лавров</button>`;
  };
  const lock = (on) => {
    G.busy = on;
    if (on) q('#gw-btns').querySelectorAll('button').forEach((b) => { b.disabled = true; });
    else if (m.el.isConnected) paintBtns();
  };
  paintPlate(); paintBtns();

  q('#gw-btns').onclick = (e) => {
    if (G.busy) return;
    if (e.target.closest('#gw-set')) pickPlate();
    else if (e.target.closest('#gw-rm')) removePlate();
    else if (e.target.closest('#gw-sell')) confirmSell();
    else if (e.target.closest('#gw-prof')) setProfile(true);
    else if (e.target.closest('#gw-unprof')) setProfile(false);
  };

  // Поставить в профиль: с тем ракурсом, который сейчас открыт в окне
  async function setProfile(on) {
    lock(true);
    try {
      const body = on ? { car_id: carId, view: carEl.view() } : { car_id: null };
      await api('/api/profile/car', { method: 'POST', body });
      const prev = G.profileId;
      G.profileId = on ? carId : null;
      if (prev != null) repaintCard(prev);
      repaintCard(carId);
      profileChanged();
      haptic.ok(); toast(on ? 'Машина в профиле и в топе' : 'Машина снята с профиля');
    } catch (e) { sfx.play('fail'); haptic.err(); toast(e.message); }
    finally { lock(false); }
  }

  const applyFresh = (r) => {
    const fresh = replaceItem(r.item);
    if (fresh) item = fresh;
    carEl.setPlate(item.plate, true);   // номер на картинке меняется сразу, с вспышкой
    paintPlate();
    emitChanged();                      // склад и рынок перечитаются
  };

  async function pickPlate() {
    const res = await openPlatePicker({
      title: item.plate ? 'Сменить номер' : 'Поставить номер',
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
      const r = await api('/api/garage/plate', { method: 'POST', body: { car_id: carId, plate_id: String(pid) } });
      applyFresh(r); sfx.play('engine'); haptic.ok(); toast('Номер установлен');
    } catch (e) { sfx.play('fail'); haptic.err(); toast(e.message); }
    finally { lock(false); }
  }

  async function removePlate() {
    lock(true);
    try {
      const r = await api('/api/garage/plate/remove', { method: 'POST', body: { car_id: carId } });
      applyFresh(r); haptic.ok(); toast('Номер снят и вернулся на склад');
    } catch (e) { sfx.play('fail'); haptic.err(); toast(e.message); }
    finally { lock(false); }
  }

  function confirmSell() {
    const cm = openModal(`<div class="mcard gold"><button class="mx" data-x aria-label="Закрыть">×</button>
      <div class="mt">Продать ${esc(c0.title)}?</div>
      <p class="ask">${item.plate ? 'Установленный номер вернётся на склад.<br>' : ''}Вы получите <b>${esc(item.sell_price)}</b> ${LAU}</p>
      <div class="mb2"><button class="btn ghost" data-x>Отмена</button><button class="btn" id="gw-go" disabled>Продать</button></div></div>`, { top: true });
    const go = cm.el.querySelector('#gw-go');
    setTimeout(() => { if (go.isConnected && !G.busy) go.disabled = false; }, CONFIRM_DELAY);
    go.onclick = async () => {
      if (go.disabled || G.busy) return;
      G.busy = true; go.disabled = true;
      try {
        const r = await api('/api/cars/sell', { method: 'POST', body: { car_id: carId } });
        cm.close(); m.close();
        applySpin({ laurels: r.laurels });
        G.items = G.items.filter((x) => cid(x.car) !== carId);
        if (G.profileId === carId) { G.profileId = null; profileChanged(); }   // сервер снял выбор при продаже
        if (G.box) paintList();
        emitChanged();   // освобождённый номер появится на складе
        sfx.play('coins'); carBurst(); haptic.ok(); toast(`Машина продана: +${r.payout} лавров`);
      } catch (e) {
        cm.close(); sfx.play('fail'); haptic.err(); toast(e.message);
        reload();        // состояние могло измениться (уже продана и т. п.)
      } finally { G.busy = false; }
    };
  }
}
