/* Тестовая админка. Экран внутри «Ещё»: openAdmin(box) / closeAdmin(). Только для владельца (ADMIN_TG_IDS).
   API: GET /api/admin/me, POST /api/admin/laurels, POST /api/admin/car/grant, POST /api/admin/car/remove,
        POST /api/admin/duels/reset, GET /api/cars?page=,
        косметика (шаг 20): GET /api/cosmetics (список предметов), POST /api/admin/cosmetic/grant|remove
        {user_id, item_id, uid?} — игроку по id (пусто — себе); для косметики машины нужен uid машины игрока.
   Чат (шаг 23): GET|POST /api/admin/chat/settings {read_only?, slow_seconds?} — применяется сразу, всем приходит
        событие chat_settings; каждое изменение пишется в журнал админа на сервере. */
import { $, api, esc, laurel, toast, haptic } from './api.js';
import { applySpin, setAdmin, state } from './profile.js';
import { emitChanged } from './market.js';
import { openModal, closeAllModals, cid, TIER_ROMAN } from './car-view.js';

const LAU = laurel();
const fmt = (n) => Number(n || 0).toLocaleString('ru-RU');
const A = { box: null, items: [], page: 0, pages: 1, loading: false, busy: false, req: 0, obs: null };

/* ---------- Проверка при старте приложения: 404 игнорируем молча ---------- */
export async function initAdmin() {
  try {
    const d = await api('/api/admin/me');
    if (d?.is_admin) setAdmin(true);
  } catch { /* не админ */ }
}

/* ---------- Вход / выход ---------- */
export function openAdmin(box) {
  A.obs?.disconnect();
  Object.assign(A, { box, items: [], page: 0, pages: 1, loading: false, busy: false, obs: null });
  const my = ++A.req;
  box.innerHTML = `<div class="ad">
    <h1 class="h1 sm">Тестовая админка</h1>
    <p class="sub-p ad-warn">Действия только для вашего аккаунта</p>

    <div class="card ad-sec">
      <div class="sec-head">Лавры <small id="ad-bal"></small></div>
      <div class="ad-grid">
        <button class="btn" data-act data-lau="1000">+1 000</button>
        <button class="btn" data-act data-lau="100000">+100 000</button>
        <button class="btn" data-act data-lau="1000000">+1 000 000</button>
        <button class="btn ghost ad-dng" data-act data-zero>Обнулить</button>
      </div>
    </div>

    <div class="card ad-sec">
      <div class="sec-head">Машины <small id="ad-cnt"></small></div>
      <div class="ad-grid">
        <button class="btn" data-act data-all="grant">Выдать все</button>
        <button class="btn ghost ad-dng" data-act data-all="remove">Забрать все</button>
      </div>
      <div id="ad-list"></div>
      <div id="ad-more"></div>
    </div>

    <div class="card ad-sec">
      <div class="sec-head">Косметика</div>
      <div class="ad-form">
        <label for="ad-cos-user">ID игрока <small>(пусто — вы)</small></label>
        <input id="ad-cos-user" inputmode="numeric" autocomplete="off" placeholder="${esc(state.profile?.telegram_id ?? '')}">
        <label for="ad-cos-item">Предмет</label>
        <select id="ad-cos-item"><option value="">Загрузка…</option></select>
        <div id="ad-cos-car" hidden><label for="ad-cos-uid">UID машины игрока</label>
          <input id="ad-cos-uid" autocomplete="off" spellcheck="false"></div>
      </div>
      <div class="ad-grid ad-cos-btns">
        <button class="btn" data-act data-cos="grant">Выдать</button>
        <button class="btn ghost ad-dng" data-act data-cos="remove">Изъять</button>
      </div>
      <p class="sub-p ad-note">Изъятие не возвращает лавры; надетый предмет снимается.</p>
    </div>

    <div class="card ad-sec" id="ad-chat">
      <div class="sec-head">Чат</div>
      <div class="ad-chat-row"><span><b>Только чтение</b><small>Игроки читают, но не пишут</small></span>
        <label class="tr-switch"><input id="ad-chat-ro" type="checkbox" disabled aria-label="Только чтение"><i></i></label></div>
      <div class="ad-chat-row"><label for="ad-chat-slow"><b>Пауза, секунды</b><small id="ad-chat-hint">Между сообщениями одного игрока</small></label>
        <input id="ad-chat-slow" type="number" inputmode="numeric" min="0" step="1" disabled>
        <button class="btn ad-btn" type="button" data-act data-chat-slow disabled>Сохранить</button></div>
      <p class="sub-p ad-note" id="ad-chat-err" hidden></p>
    </div>

    <div class="card ad-sec">
      <div class="sec-head">Дуэли</div>
      <button class="btn" data-act data-reset>Сбросить лимит атак</button>
    </div>
  </div>`;
  paintBal();
  $('#ad-list', box).innerHTML = '<div class="loader">Загрузка…</div>';
  box.onclick = onClick;
  $('#ad-cos-item', box).onchange = paintCosCar;
  $('#ad-chat-ro', box).onchange = (e) => chatSettings({ read_only: e.target.checked });
  $('#ad-chat-slow', box).onkeydown = (e) => { if (e.key === 'Enter') { e.preventDefault(); saveSlow(); } };
  loadCars(true, my);
  loadCosmetics(my);
  loadChat(my);
}

/* ---------- Чат (шаг 23): «только чтение» и пауза ---------- */
function paintChat(d) {
  const box = A.box; if (!box) return;
  const ro = $('#ad-chat-ro', box), slow = $('#ad-chat-slow', box);
  ro.checked = !!d.read_only; ro.disabled = false;
  slow.value = String(d.slow_seconds ?? 0); slow.disabled = false;
  $('[data-chat-slow]', box).disabled = false;
  $('#ad-chat-err', box).hidden = true;
}
async function loadChat(my) {
  const box = A.box; if (!box) return;
  try {
    const d = await api('/api/admin/chat/settings');
    if (my !== A.req || A.box !== box) return;
    paintChat(d);
  } catch (e) {
    if (my !== A.req || A.box !== box) return;
    const err = $('#ad-chat-err', box); err.textContent = e.message; err.hidden = false;
  }
}
async function chatSettings(body) {
  const box = A.box; if (!box) return;
  const ro = $('#ad-chat-ro', box);
  ro.disabled = true;
  try {
    const d = await api('/api/admin/chat/settings', { method: 'POST', body });
    if (A.box !== box) return;
    paintChat(d); haptic.ok();
    toast('read_only' in body ? (d.read_only ? 'Чат только для чтения' : 'Писать в чат снова можно') : `Пауза: ${d.slow_seconds} с`);
  } catch (e) {
    haptic.err(); toast(e.message);
    if (A.box === box) loadChat(A.req);   // вернуть то, что на сервере
  }
}
function saveSlow() {
  const raw = $('#ad-chat-slow', A.box).value.trim();
  if (!/^\d{1,4}$/.test(raw)) return toast('Пауза — целое число секунд');
  chatSettings({ slow_seconds: Number(raw) });
}

/* ---------- Косметика (шаг 20): выдать / изъять у игрока ---------- */
async function loadCosmetics(my) {
  const box = A.box; if (!box) return;
  try {
    const d = await api('/api/cosmetics');
    if (my !== A.req || A.box !== box) return;
    // бесплатное и так есть у всех — его не выдают и не забирают
    const items = (d.items || []).filter((x) => x.price?.kind !== 'free');
    $('#ad-cos-item', box).innerHTML = items.length
      ? items.map((x) => `<option value="${esc(x.id)}" data-car="${x.for_car ? 1 : ''}">${esc(x.title)} · ${esc(x.type)} · ${esc(x.price?.kind)}</option>`).join('')
      : '<option value="">Нет предметов</option>';
    paintCosCar();
  } catch (e) {
    if (my !== A.req || A.box !== box) return;
    $('#ad-cos-item', box).innerHTML = `<option value="">${esc(e.message)}</option>`;
  }
}

function paintCosCar() {
  const sel = A.box && $('#ad-cos-item', A.box); if (!sel) return;
  $('#ad-cos-car', A.box).hidden = !sel.selectedOptions[0]?.dataset.car;
}

async function cosmetic(kind) {
  const box = A.box;
  const raw = $('#ad-cos-user', box).value.trim(), itemId = $('#ad-cos-item', box).value;
  if (raw && !/^\d{1,15}$/.test(raw)) return toast('ID игрока — только цифры');
  if (!itemId) return toast('Выберите предмет');
  const car = !!$('#ad-cos-item', box).selectedOptions[0]?.dataset.car;
  const uid = $('#ad-cos-uid', box).value.trim();
  if (car && !uid) return toast('Укажите UID машины игрока');
  const body = { item_id: itemId, ...(raw ? { user_id: Number(raw) } : {}), ...(car ? { uid } : {}) };
  if (kind === 'remove' && !(await confirmBox('Изъять предмет?', `Предмет «${$('#ad-cos-item', box).selectedOptions[0].textContent}» будет забран у ${raw ? `игрока ${raw}` : 'вас'}. Лавры не возвращаются.`, 'Изъять'))) return;
  await act(() => api(`/api/admin/cosmetic/${kind}`, { method: 'POST', body }));
}

export function closeAdmin() {
  A.obs?.disconnect(); A.obs = null;
  A.box = null; A.req++; A.loading = false;
  closeAllModals();
}

/* ---------- Отрисовка ---------- */
function paintBal() {
  const el = A.box && $('#ad-bal', A.box);
  if (el) el.innerHTML = `${LAU} ${esc(fmt(state.profile?.laurels))}`;
}

function paintList() {
  const el = A.box && $('#ad-list', A.box); if (!el) return;
  const owned = A.items.filter((c) => c.owned).length;
  $('#ad-cnt', A.box).textContent = `В гараже: ${owned} из ${A.items.length}${A.page < A.pages ? '+' : ''}`;
  el.innerHTML = A.items.map((c) => `<div class="ad-row">
    <div class="ad-info"><b>${esc(c.title)}</b><small>${esc(c.subtitle || '')} · Класс ${esc(TIER_ROMAN[c.tier] ?? c.tier)}</small></div>
    <button class="btn ad-btn ${c.owned ? 'ghost ad-dng' : ''}" data-act data-car="${esc(cid(c))}">${c.owned ? 'Забрать' : 'Выдать'}</button></div>`).join('');
}

async function loadCars(reset, my = A.req) {
  const box = A.box; if (!box) return;
  if (reset) { A.items = []; A.page = 0; A.pages = 1; }
  else if (A.loading || A.page >= A.pages) return;
  A.loading = true;
  try {
    const d = await api('/api/cars?' + new URLSearchParams({ sort: 'price', page: A.page + 1, per_page: 30 }));
    if (my !== A.req || A.box !== box) return;
    A.page = d.page; A.pages = d.pages; A.items.push(...(d.items || []));
    paintList();
    A.obs?.disconnect(); A.obs = null;
    if (A.page < A.pages) {
      A.obs = new IntersectionObserver((es) => { if (es.some((x) => x.isIntersecting)) loadCars(false); }, { rootMargin: '400px' });
      A.obs.observe($('#ad-more', box));
    }
  } catch (e) {
    if (my !== A.req || A.box !== box) return;
    toast(e.message);
    if (!A.items.length) {
      $('#ad-list', box).innerHTML = `<div class="empty slim"><b>Не удалось загрузить</b>${esc(e.message)}<br><button class="btn" data-retry>Повторить</button></div>`;
    }
  } finally { A.loading = false; }
}

/* ---------- Действия ---------- */
function lockAll(on) {
  A.box?.querySelectorAll('button[data-act]').forEach((b) => { b.disabled = on; });
}

// Выполнить запрос: блокировка кнопок, тост «Готово» или текст ошибки
async function act(fn) {
  if (A.busy) return null;
  A.busy = true; lockAll(true);
  try {
    const r = await fn();
    haptic.ok(); toast('Готово');
    return r;
  } catch (e) { haptic.err(); toast(e.message); return null; }
  finally { A.busy = false; lockAll(false); }
}

function confirmBox(title, text, okText) {
  return new Promise((resolve) => {
    let done = false;
    const m = openModal(`<div class="mcard gold"><button class="mx" data-x aria-label="Закрыть">×</button>
      <div class="mt">${esc(title)}</div><p class="ask">${esc(text)}</p>
      <div class="mb2"><button class="btn ghost" data-x>Отмена</button><button class="btn" id="ad-ok">${esc(okText)}</button></div></div>`,
      { top: true, onClose: () => { if (!done) resolve(false); } });
    m.el.querySelector('#ad-ok').onclick = () => { done = true; m.close(); resolve(true); };
  });
}

const setLaurels = (r) => { applySpin({ laurels: r.laurels }); paintBal(); };

async function addLaurels(amount) {
  const r = await act(() => api('/api/admin/laurels', { method: 'POST', body: { amount } }));
  if (r) setLaurels(r);
}

async function zeroLaurels() {
  let have;
  try { have = (await api('/api/me')).profile?.laurels ?? 0; }   // свежий баланс с сервера
  catch (e) { return toast(e.message); }
  if (have <= 0) return toast('Баланс уже 0');
  if (!(await confirmBox('Обнулить баланс?', `Будет списано ${fmt(have)} лавров.`, 'Обнулить'))) return;
  const r = await act(() => api('/api/admin/laurels', { method: 'POST', body: { amount: -have } }));
  if (r) setLaurels(r);
}

async function oneCar(id, remove) {
  const r = await act(() => api(`/api/admin/car/${remove ? 'remove' : 'grant'}`, { method: 'POST', body: { car_id: id } }));
  if (!r) return;
  const it = A.items.find((c) => String(cid(c)) === String(id));
  if (it) it.owned = !remove;
  paintList();
  if (remove) emitChanged();   // освобождённые номера появятся на складе
}

async function allCars(remove) {
  const ok = await confirmBox(remove ? 'Забрать все машины?' : 'Выдать все машины?',
    remove ? 'Все машины уйдут из гаража, установленные номера вернутся на склад. Лавры не начисляются.' : 'Все машины каталога будут выданы бесплатно.',
    remove ? 'Забрать' : 'Выдать');
  if (!ok) return;
  const r = await act(() => api(`/api/admin/car/${remove ? 'remove' : 'grant'}`, { method: 'POST', body: { car_id: 'all' } }));
  if (!r) return;
  A.items.forEach((c) => { c.owned = !remove; });
  paintList();
  if (remove) emitChanged();
}

function onClick(e) {
  const t = e.target;
  if (t.closest('[data-retry]')) return loadCars(true);
  const b = t.closest('button[data-act]'); if (!b || b.disabled) return;
  haptic.tap();
  if (b.dataset.lau) return addLaurels(+b.dataset.lau);
  if (b.dataset.zero !== undefined) return zeroLaurels();
  if (b.dataset.all) return allCars(b.dataset.all === 'remove');
  if (b.dataset.car) {
    const it = A.items.find((c) => String(cid(c)) === b.dataset.car);
    return oneCar(+b.dataset.car, !!it?.owned);
  }
  if (b.dataset.cos) return cosmetic(b.dataset.cos);
  if (b.dataset.reset !== undefined) return act(() => api('/api/admin/duels/reset', { method: 'POST', body: {} }));
  if (b.dataset.chatSlow !== undefined) return saveSlow();
}
