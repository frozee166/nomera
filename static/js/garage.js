/* Мой гараж (шаг 6Б). Экран внутри «Ещё»: openGarage(box) / closeGarage().
   API: GET /api/garage. Окно машины (профиль, номер, закрепление, история, продажа магазину) — общее
   с профилем игрока: car-item.js openCarWindow (шаг 18В). Карточка: лайки числом, закрепление, «На рынке». */
import { $, api, esc, haptic, laurel } from './api.js';
import { applySpin } from './profile.js';
import { renderCar, closeAllModals, keyStatsHtml, cid } from './car-view.js';
import { openCarWindow, plateLine, PROF_MARK, pinMark, marketMark } from './car-item.js';
import { likeCount } from './likes.js';
import { onSync, keepScroll } from './live.js';

const LAU = laurel();
const G = { box: null, items: [], busy: false, req: 0, profileId: null };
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

// Окно машины что-то изменило (номер, профиль, закрепление, продажа): список перечитывается
document.addEventListener('cars:changed', () => { if (G.box) reload(); });
// Шаг 24: гараж изменился на другом устройстве (машина, номер на ней, закрепление) — открытый гараж перечитывается
onSync(['cars', 'plates'], () => { if (G.box && !G.busy) keepScroll(() => reload()); });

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

function card(item) {
  const c = item.car, b = document.createElement('button');
  b.className = `g-card t-${esc(c.tier)}`;
  b.dataset.id = cid(c);
  const inProfile = cid(c) === G.profileId;
  if (inProfile) b.classList.add('in-prof');
  if (item.pinned) b.classList.add('pinned');
  b.innerHTML = `<span class="g-img"></span>${inProfile ? PROF_MARK : ''}${item.pinned ? pinMark() : ''}
    <span class="g-name"><b>${esc(c.title)}</b><small>${esc(c.subtitle)}</small></span>
    <span class="g-stats">${keyStatsHtml(c)}</span>
    <span class="g-plate ${item.plate ? '' : 'none'}">${plateLine(item.plate)}</span>
    <span class="g-foot">${likeCount(item.likes)}${item.on_market ? marketMark(item.market_price) : ''}</span>`;
  b.querySelector('.g-img').append(renderCar(c, item.plate));
  return b;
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

/* ---------- Окно машины: общее с профилем (car-item.js, шаг 18В) ---------- */
function openItem(carId) {
  const item = find(carId); if (!item) return;
  openCarWindow({ uid: item.uid ?? `car-${carId}`, mine: true, item, profileId: G.profileId });
}
