/* Экран «Дуэли» (шаг 7Б.1). Открывается внутри «Ещё»: openDuels(box) / closeDuels().
   API: GET /api/duels/config, GET /api/duels/state, GET /api/garage, POST /api/duels/preview,
        POST /api/duels/defense, POST /api/duels/start, GET /api/duels/history?page= */
import { $, api, esc, laurel, nickLink, toast, haptic } from './api.js';
import { applySpin, avatarSvg } from './profile.js';
import { RARITY } from './plate.js';
import { renderCar, openModal, closeAllModals, cid } from './car-view.js';
import { showDuelResult, pick, sec, kmh, hp, K_T100, K_SPEED, K_TIME, K_POWER } from './duel-result.js';
import { sfx } from './sound.js';
import { keepScroll } from './live.js';

const LS_CAR = 'duel_car';
const goScreen = (name) => document.dispatchEvent(new CustomEvent('screen', { detail: name }));

const D = { box: null, req: 0, tab: 'race', cfg: null, st: null, items: [], carId: null, pv: null, pvReq: 0, busy: false, defBusy: false, obs: null,
  h: { page: 0, pages: 1, loading: false, count: 0, dirty: false } };
const itemOf = (id) => D.items.find((x) => cid(x.car) === id);
const left = () => D.st?.attacks_left ?? 0;

/* ---------- Вход / выход ---------- */
export function openDuels(box) {
  D.obs?.disconnect();
  Object.assign(D, { box, tab: 'race', cfg: null, st: null, items: [], carId: null, pv: null, busy: false, defBusy: false, obs: null });
  D.h = { page: 0, pages: 1, loading: false, count: 0, dirty: false };
  const my = ++D.req;
  box.innerHTML = `<div class="dl">
    <h1 class="h1 sm">Дуэли</h1><p class="sub-p">Заезд на 402 метра. Побеждает быстрейший.</p>
    <div class="card dl-stats" id="dl-stats"><div class="dl-sk"><i></i><i></i><i></i></div></div>
    <div class="dl-tabs" id="dl-tabs"><button class="on" data-t="race">Гонка</button><button data-t="hist">История</button></div>
    <div id="dl-body"><div class="dl-sk big"><i></i><i></i></div></div></div>`;
  $('#dl-tabs', box).onclick = (e) => {
    const b = e.target.closest('[data-t]'); if (!b || b.dataset.t === D.tab) return;
    haptic.sel(); D.tab = b.dataset.t; paintTabs(); paintBody();
  };
  load(my);
}

// Шаг 24: на игрока напали (duel_defended) — открытая история дуэлей перечитывается, иначе — при открытии
document.addEventListener('duels:defended', () => {
  if (D.box && D.tab === 'hist') keepScroll(buildHist); else D.h.dirty = true;
});

export function closeDuels() {
  D.obs?.disconnect(); D.obs = null;
  D.box = null; D.req++; D.pvReq++;
  closeAllModals();
}

async function load(my) {
  const box = D.box;
  try {
    const [cfg, st, gar] = await Promise.all([api('/api/duels/config'), api('/api/duels/state'), api('/api/garage')]);
    if (my !== D.req || D.box !== box) return;
    D.cfg = cfg; D.st = st; D.items = gar.items || [];
    const saved = +localStorage.getItem(LS_CAR);
    D.carId = itemOf(saved) ? saved : (D.items[0] ? cid(D.items[0].car) : null);
    paintStats(); paintBody();
    if (D.carId != null) loadPreview();
  } catch (e) {
    if (my !== D.req || D.box !== box) return;
    $('#dl-stats', box).innerHTML = '';
    $('#dl-body', box).innerHTML = `<div class="empty"><b>Дуэли недоступны</b>${esc(e.message)}<br><button class="btn" id="dl-retry">Повторить</button></div>`;
    $('#dl-retry', box).onclick = () => openDuels(box);
  }
}

/* ---------- Плашка статистики ---------- */
function paintStats() {
  const el = D.box && $('#dl-stats', D.box); if (!el || !D.st) return;
  const s = D.st, M = D.cfg?.daily_limit ?? s.daily_limit;
  el.innerHTML = `<div class="dl-st"><b>${esc(s.wins)}</b><small>Победы</small></div>
    <div class="dl-st"><b>${esc(s.losses)}</b><small>Поражения</small></div>
    <div class="dl-st"><b>${esc(s.winrate)}%</b><small>Винрейт</small></div>
    <div class="dl-att">Осталось атак сегодня: <b>${esc(s.attacks_left)}</b> из <b>${esc(M)}</b></div>`;
}
function paintTabs() {
  D.box?.querySelectorAll('#dl-tabs [data-t]').forEach((b) => b.classList.toggle('on', b.dataset.t === D.tab));
}
function paintBody() {
  if (!D.box) return;
  D.obs?.disconnect(); D.obs = null;
  if (D.tab === 'race') buildRace(); else buildHist();
}

/* =====================================================================
   Вкладка «Гонка»
   ===================================================================== */
function buildRace() {
  const body = $('#dl-body', D.box);
  if (!D.items.length) {
    body.innerHTML = '<div class="empty"><b>Нужна машина</b>Загляните в Магазин авто<br><button class="btn" id="dl-shop">Магазин авто</button></div>';
    $('#dl-shop', body).onclick = () => goScreen('carshop');
    return;
  }
  body.innerHTML = `<div class="dl-lab">Ваша машина</div>
    <div class="dl-cars" id="dl-cars"></div>
    <div id="dl-pv"></div>
    <div id="dl-go"></div>
    <div class="dl-lab">Защита</div>
    <div id="dl-def"></div>`;
  const list = $('#dl-cars', body), frag = document.createDocumentFragment();
  for (const it of D.items) {
    const c = it.car, b = document.createElement('button');
    b.className = 'dl-car' + (cid(c) === D.carId ? ' sel' : '');
    b.dataset.id = cid(c);
    b.innerHTML = `<span class="dl-car-img"></span><b>${esc(c.title)}</b><small>${esc(c.specs?.power_hp ?? '—')} л.с.</small>`;
    b.querySelector('.dl-car-img').append(renderCar(c, it.plate));
    frag.append(b);
  }
  list.append(frag);
  list.onclick = (e) => {
    const b = e.target.closest('.dl-car'); if (!b) return;
    const id = +b.dataset.id; if (id === D.carId || D.busy) return;
    haptic.sel(); D.carId = id; localStorage.setItem(LS_CAR, String(id));
    list.querySelectorAll('.dl-car').forEach((x) => x.classList.toggle('sel', +x.dataset.id === id));
    loadPreview();
  };
  $('#dl-go', body).onclick = (e) => { if (e.target.closest('#dl-find')) startDuel(); else if (e.target.closest('#dl-defbtn')) openDefense(); };
  $('#dl-def', body).onclick = (e) => { if (e.target.closest('#dl-defbtn')) openDefense(); };
  $('#dl-pv', body).onclick = (e) => { if (e.target.closest('[data-garage]')) goScreen('garage'); };
  paintPreview(); paintFind(); paintDefense();
}

/* ---------- Превью ---------- */
async function loadPreview() {
  const my = ++D.pvReq, id = D.carId; D.pv = null;
  paintPreview(true);
  try {
    const r = await api('/api/duels/preview', { method: 'POST', body: { car_id: id } });
    if (my !== D.pvReq || !D.box) return;
    D.pv = r; paintPreview();
  } catch (e) {
    if (my !== D.pvReq || !D.box) return;
    toast(e.message); paintPreview();
  }
}

function paintPreview(loading = false) {
  const el = D.box && $('#dl-pv', D.box); if (!el) return;
  const item = itemOf(D.carId); if (!item) { el.innerHTML = ''; return; }
  const pv = D.pv, d = pv?.preview;
  const tile = (label, val) => `<div class="dl-t"><small>${esc(label)}</small>${loading ? '<i class="dl-tsk"></i>' : `<b>${esc(val)}</b>`}</div>`;
  const plate = pv?.mine?.plate ?? item.plate;
  const bonusPct = pv?.mine?.bonus_pct ?? (plate ? Math.round((D.cfg?.plate_bonus?.[plate.rarity] ?? 0) * 1000) / 10 : 0);
  const maxPct = Math.round(Math.max(0, ...Object.values(D.cfg?.plate_bonus || {})) * 100) || 7;
  const power = pick(d, K_POWER) ?? (item.car.specs?.power_hp != null ? item.car.specs.power_hp * (1 + bonusPct / 100) : null);
  const note = plate
    ? `<div class="dl-pn on">Номер ${esc((RARITY[plate.rarity]?.name || plate.rarity || '').toLowerCase())}: <b>+${esc(bonusPct)}%</b> к мощности</div>`
    : `<div class="dl-pn">Номер не установлен: поставьте его в гараже, это даёт до +${esc(maxPct)}% мощности. <a data-garage>В гараж</a></div>`;
  el.innerHTML = `<div class="dl-tiles">
    ${tile('Мощность с номером', hp(power))}
    ${tile('Разгон 0–100', sec(pick(d, K_T100), 1))}
    ${tile(`Заезд на ${esc(D.cfg?.distance_m ?? 402)} м`, sec(pick(d, K_TIME), 2))}
    ${tile('Скорость на финише', kmh(pick(d, K_SPEED)))}</div>${note}`;
}

/* ---------- Кнопка «Найти соперника» ---------- */
function paintFind() {
  const el = D.box && $('#dl-go', D.box); if (!el) return;
  const out = left() <= 0, can = D.carId != null && !out && !D.busy;
  el.innerHTML = `<button class="btn dl-find" id="dl-find" ${can ? '' : 'disabled'}>⚔️ Найти соперника</button>
    ${out ? '<div class="dl-out">Атаки закончились, приходите завтра</div>' : ''}`;
}

/* ---------- Защитная машина ---------- */
function paintDefense() {
  const el = D.box && $('#dl-def', D.box); if (!el) return;
  const df = D.st?.defense, car = df?.side?.car;
  el.innerHTML = `<div class="card dl-defc">
    <div class="dl-defi"><small>Сейчас защищает</small>
      <b>${car ? esc(car.title) : 'Нет машин'}${car && df.is_auto ? '<i class="dl-auto">авто</i>' : ''}</b></div>
    <button class="btn ghost" id="dl-defbtn">Защитная машина</button></div>`;
}

function openDefense() {
  if (!D.items.length) return;
  let sel = D.st?.defense?.car_id ?? D.carId;
  const m = openModal(`<div class="mcard big"><button class="mx" data-x aria-label="Закрыть">×</button>
    <div class="mt">Защитная машина</div>
    <p class="dl-p">Против неё играют другие игроки. Вы ничего не теряете при проигрыше защиты.</p>
    <div class="dl-pick" id="dp-list"></div>
    <button class="btn" id="dp-ok">Подтвердить</button></div>`);
  const list = m.el.querySelector('#dp-list'), ok = m.el.querySelector('#dp-ok');
  for (const it of D.items) {
    const c = it.car, b = document.createElement('button');
    b.className = 'dl-car' + (cid(c) === sel ? ' sel' : '');
    b.dataset.id = cid(c);
    b.innerHTML = `<span class="dl-car-img"></span><b>${esc(c.title)}</b><small>${esc(c.specs?.power_hp ?? '—')} л.с.</small>`;
    b.querySelector('.dl-car-img').append(renderCar(c, it.plate));
    list.append(b);
  }
  list.onclick = (e) => {
    const b = e.target.closest('.dl-car'); if (!b) return;
    sel = +b.dataset.id; haptic.sel();
    list.querySelectorAll('.dl-car').forEach((x) => x.classList.toggle('sel', +x.dataset.id === sel));
  };
  ok.onclick = async () => {
    if (D.defBusy || sel == null) return;
    D.defBusy = true; ok.disabled = true;
    try {
      const r = await api('/api/duels/defense', { method: 'POST', body: { car_id: sel } });
      if (D.st) D.st.defense = r.defense;
      m.close(); paintDefense(); haptic.ok(); toast('Защитная машина выбрана');
    } catch (e) { haptic.err(); toast(e.message); ok.disabled = false; }
    finally { D.defBusy = false; }
  };
}

/* ---------- Поиск соперника и дуэль ---------- */
function searchOverlay() {
  const el = document.createElement('div');
  el.className = 'dl-search';
  el.innerHTML = '<div class="dl-radar"><i></i><i></i><i></i><span>⚔️</span></div><b>Ищем соперника…</b>';
  document.body.append(el);
  return el;
}

async function startDuel() {
  if (D.busy || D.carId == null || left() <= 0) return;
  D.busy = true; paintFind(); haptic.tap();
  const box = D.box, ov = searchOverlay();
  try {
    const data = await api('/api/duels/start', { method: 'POST', body: { car_id: D.carId } });
    if (data.error) throw new Error(data.error);
    ov.remove();
    applyResult(data);
    showDuelResult(data, { onAgain: () => { if (D.box) startDuel(); }, onBack: () => {} });
    sfx.play(data.result?.won ? 'success' : 'fail');
  } catch (e) {
    ov.remove(); haptic.err(); toast(e.message);
    // лимит мог измениться: подтягиваем актуальный счётчик
    api('/api/duels/state').then((s) => { if (D.box === box) { D.st = s; paintStats(); paintFind(); paintDefense(); } }).catch(() => {});
  } finally { D.busy = false; if (D.box === box) paintFind(); }
}

// Обновляем шапку и плашку без перезагрузки
function applyResult(data) {
  applySpin(data);   // лавры, XP, уровень, победы/поражения
  if (!D.st) return;
  const w = data.duel_wins ?? D.st.wins, l = data.duel_losses ?? D.st.losses;
  D.st.wins = w; D.st.losses = l;
  D.st.winrate = w + l ? Math.round((w / (w + l)) * 1000) / 10 : 0;
  D.st.attacks_left = data.attacks_left;
  D.h.dirty = true;   // история перечитается при открытии вкладки
  if (D.box) { paintStats(); paintFind(); }
}

/* =====================================================================
   Вкладка «История»
   ===================================================================== */
function buildHist() {
  const body = $('#dl-body', D.box);
  body.innerHTML = '<div id="dl-hl"></div><div id="dl-hm"></div>';
  D.h = { page: 0, pages: 1, loading: false, count: 0, dirty: false };
  loadHist(true);
}

const when = (iso) => { try { return new Date(iso).toLocaleString('ru-RU', { day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit' }); } catch { return ''; } };

function histRow(it) {
  const att = it.role === 'attacker', o = it.opponent, win = it.result === 'win';
  const winner = win ? 'вы' : o.nickname;
  return `<div class="dl-h ${att ? '' : 'def'} ${win ? 'w' : 'l'}">
    <div class="dl-h-top"><span class="dl-role ${att ? 'a' : 'd'}">${att ? 'Вы атаковали' : 'Вас вызвали'}</span><small>${esc(when(it.created_at))}</small></div>
    <div class="dl-h-opp"><span class="dl-ava">${avatarSvg(o.avatar)}</span><b>${o.is_bot ? esc(o.nickname) : nickLink(o.id, o.nickname)}</b>${o.is_bot ? '<i class="dl-bot">Бот</i>' : ''}</div>
    <div class="dl-h-cars">${esc(it.my_car?.title || '—')} <span>vs</span> ${esc(it.opponent_car?.title || '—')}</div>
    <div class="dl-h-res"><b class="${win ? 'ok' : 'bad'}">Победитель: ${esc(winner)}</b>
      <small>Вы ${esc(sec(it.my_time))} · соперник ${esc(sec(it.opponent_time))}</small></div>
    ${att ? `<div class="dl-h-rw">+${esc(it.laurels)} ${laurel()} · +${esc(it.xp)} XP</div>` : ''}</div>`;
}

async function loadHist(reset) {
  const box = D.box; if (!box || D.tab !== 'hist') return;
  const h = D.h, list = $('#dl-hl', box), more = $('#dl-hm', box);
  if (!list) return;
  if (reset) list.innerHTML = '<div class="dl-sk big"><i></i><i></i><i></i></div>';
  else if (h.loading || h.page >= h.pages) return;
  const my = D.req, tab = D.tab; h.loading = true;
  try {
    const d = await api(`/api/duels/history?page=${h.page + 1}`);
    if (my !== D.req || D.box !== box || D.tab !== tab) return;
    if (h.page === 0) list.innerHTML = '';
    h.page = d.page; h.pages = d.pages; h.count += d.items.length;
    list.insertAdjacentHTML('beforeend', d.items.map(histRow).join(''));
    if (!h.count) list.innerHTML = '<div class="empty slim"><b>Дуэлей пока не было</b>Найдите первого соперника</div>';
    D.obs?.disconnect(); D.obs = null;
    if (h.page < h.pages) {
      D.obs = new IntersectionObserver((es) => { if (es.some((x) => x.isIntersecting)) loadHist(false); }, { rootMargin: '400px' });
      D.obs.observe(more);
    }
  } catch (e) {
    if (my !== D.req || D.box !== box) return;
    toast(e.message);
    if (!h.count) { list.innerHTML = `<div class="empty slim"><b>Не удалось загрузить</b>${esc(e.message)}<br><button class="btn" id="dl-hr">Повторить</button></div>`; $('#dl-hr', box).onclick = () => loadHist(true); }
  } finally { h.loading = false; }
}
