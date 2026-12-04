/* Апгрейдер (часть 5Б.3): цель, страна/регион результата, ставка, шанс с сервера, подтверждение,
   колесо и результат. Открывается как экран внутри «Ещё»: openUpgrader(box) / closeUpgrader().
   API: GET /api/upgrader/config, POST /api/upgrader/preview, POST /api/upgrader/run.
   Список своих номеров для ставки: GET /api/workshop/candidates (только свои, без выставленных на рынок).
   Шанс клиент НЕ считает: он приходит только от сервера. */
import { $, api, esc, toast, haptic } from './api.js';
import { COUNTRIES, RARITY, RARITY_ORDER, badge, flag, renderPlate } from './plate.js';
import { burst, emitChanged, hideModal, showModal } from './market.js';
import { setProfile } from './profile.js';

const PER_PAGE = 24;        // страница списка в окне выбора
const PV_DELAY = 300;       // задержка перед запросом шанса после изменения ставки
const CONFIRM_DELAY = 1500; // кнопка подтверждения активна через 1,5 секунды
const SPIN_MIN = 1600;      // колесо крутится не короче этого времени
const STOP_MS = 2800;       // остановка стрелки

const U = {
  box: null, cfg: null, target: '', country: '', region: '',
  bet: new Map(),           // id номера -> номер (порядок выбора сохраняется)
  busy: false,
  pv: { state: 'empty' },   // empty | wait | ok | err
  pvT: 0, pvReq: 0,
};
const P = {                 // окно выбора номеров
  el: null, sel: null, rar: '', country: '', q: '', items: [], queue: [],
  page: 0, pages: 1, loading: false, req: 0, obs: null,
};

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const pct = (x) => String(+Number(x).toFixed(2)).replace('.', ',');
const plural = (n, f) => { const a = Math.abs(n) % 100, b = a % 10; return a > 10 && a < 20 ? f[2] : b > 1 && b < 5 ? f[1] : b === 1 ? f[0] : f[2]; };
const nums = (n) => `${n} ${plural(n, ['номер', 'номера', 'номеров'])}`;
const idOf = (it) => it.id ?? it.plate_id;
const rname = (r) => RARITY[r]?.name ?? r;
const reduced = () => matchMedia('(prefers-reduced-motion: reduce)').matches;
const maxN = () => U.cfg?.max_plates ?? 50;
const minN = () => U.cfg?.min_plates ?? 1;
const tg = () => U.cfg.targets.find((t) => t.id === U.target);
const betKey = () => U.target + '|' + [...U.bet.keys()].map(String).sort().join(',');
const alive = () => !!(U.box && $('#up'));

/* ---------- Вход / выход ---------- */
export async function openUpgrader(box) {
  closeUpgrader();
  Object.assign(U, { box, cfg: null, target: '', country: '', region: '', bet: new Map(), busy: false, pv: { state: 'empty' }, pvReq: 0 });
  box.innerHTML = '<div class="loader">Загрузка…</div>';
  try {
    U.cfg = await api('/api/upgrader/config');
  } catch (e) {
    if (U.box !== box) return;
    box.innerHTML = `<div class="empty"><b>Апгрейдер недоступен</b>${esc(e.message)}<br><button class="btn" id="up-retry">Повторить</button></div>`;
    $('#up-retry', box).onclick = () => openUpgrader(box);
    return;
  }
  if (U.box !== box) return;   // экран закрыли, пока шла загрузка
  if (!U.cfg.targets?.length) { box.innerHTML = '<div class="empty"><b>Целей пока нет</b></div>'; return; }
  U.target = U.cfg.targets[0].id;
  U.country = U.cfg.countries.some((c) => c.code === 'RU') ? 'RU' : (U.cfg.countries[0]?.code || '');
  buildShell();
  paintAll();
}

export function closeUpgrader() {
  clearTimeout(U.pvT); U.pvReq++;
  closePicker(false);
  U.box = null; U.bet = new Map();
}

/* ---------- Каркас ---------- */
function buildShell() {
  U.box.innerHTML = `<div class="up" id="up">
    <div class="wk-head">
      <div><h1 class="h1">Апгрейдер</h1><p class="wk-sub">Положите ненужные номера и рискните: шанс растёт с очками ставки</p></div>
      <div class="wk-ico" aria-hidden="true"><svg viewBox="0 0 24 24"><path d="M12 19V5M6 11l6-6 6 6"/><path d="M5 21h14"/></svg></div>
    </div>
    <div class="wk-lab">Целевая редкость</div>
    <div class="chips up-tg" id="up-tg"></div>
    <div class="card wk-dest" id="up-dest"></div>
    <h2 class="wk-h2">Ваша ставка</h2>
    <div class="wk-count" id="up-count"></div>
    <div class="sgrid" id="up-bet"></div>
    <div id="up-bempty"></div>
    <div class="wk-acts"><button class="btn" id="up-add">+ Добавить номера</button><button class="btn ghost" id="up-clear">Очистить ставку</button></div>
    <div class="card up-chance" id="up-chance">
      <div class="up-ring" id="up-ring">
        <svg viewBox="0 0 200 200" aria-hidden="true"><circle class="up-trk" cx="100" cy="100" r="84"/><circle class="up-arc" id="up-arc" cx="100" cy="100" r="84" pathLength="100"/></svg>
        <div class="up-rc"><b id="up-pct">—</b></div>
      </div>
      <p class="up-line" id="up-l1"></p>
      <p class="up-line dim" id="up-l2"></p>
      <div class="up-reason" id="up-reason"></div>
    </div>
    <div class="wk-cta"><button class="btn up-go" id="up-go" disabled>Апгрейд</button></div>
    <h2 class="wk-h2">Как это работает</h2>
    <div class="card wk-info" id="up-info"></div>
  </div>`;

  $('#up-tg').onclick = (e) => {
    const b = e.target.closest('[data-t]'); if (b) setTarget(b.dataset.t);
  };
  $('#up-dest').onclick = (e) => {
    if (U.busy) return;
    const c = e.target.closest('[data-c]');
    if (c && c.dataset.c !== U.country) { haptic.sel(); U.country = c.dataset.c; U.region = ''; paintDest(); return; }
    if (e.target.closest('#up-rnd')) { U.region = ''; const i = $('#up-reg'); if (i) i.value = ''; paintRnd(); }
  };
  $('#up-dest').oninput = (e) => {
    if (e.target.id !== 'up-reg') return;
    U.region = e.target.value.trim(); paintRnd();
  };
  $('#up-bet').onclick = (e) => {   // нажатие на номер в ставке убирает его
    const b = e.target.closest('.up-mini'); if (!b || U.busy) return;
    const k = [...U.bet.keys()].find((x) => String(x) === b.dataset.id);
    if (k === undefined) return;
    U.bet.delete(k); haptic.tap(); betChanged();
  };
  $('#up-add').onclick = openPicker;
  $('#up-clear').onclick = () => { if (U.busy || !U.bet.size) return; U.bet.clear(); haptic.tap(); betChanged(); };
  $('#up-chance').onclick = (e) => { if (e.target.closest('#up-pvretry') && !U.busy) schedulePreview(0); };
  $('#up-go').onclick = openConfirm;
}

function paintAll() { paintTargets(); paintDest(); paintBet(); paintChance(); paintGo(); paintInfo(); }

/* ---------- Цель ---------- */
function paintTargets() {
  $('#up-tg').innerHTML = U.cfg.targets.map((t) =>
    `<button class="chip r-${esc(t.id)} ${t.id === U.target ? 'on' : ''}" data-t="${esc(t.id)}"><i class="dot"></i>${esc(t.name || rname(t.id))}</button>`).join('');
}
function setTarget(id) {
  if (U.busy || id === U.target) return;
  haptic.sel(); U.target = id;
  const allowed = new Set(tg().allowed_rarities);
  let dropped = 0;
  for (const [k, it] of U.bet) if (!allowed.has(it.rarity)) { U.bet.delete(k); dropped++; }
  if (dropped) toast(`Из ставки убрано: ${nums(dropped)}. Редкость не ниже цели`);
  paintTargets(); paintBet(); schedulePreview();
}

/* ---------- Страна и регион результата ---------- */
function paintDest() {
  const box = $('#up-dest');
  const c = U.cfg.countries.find((x) => x.code === U.country);
  const regs = c?.regions || [];
  box.innerHTML = `<div class="wk-lab">Страна результата</div>
    <div class="cflt" id="up-cs">${U.cfg.countries.map((x) =>
    `<button data-c="${esc(x.code)}" class="${x.code === U.country ? 'on' : ''}" title="${esc(x.name)}">${flag(x.code)}${esc(x.code)}</button>`).join('')}</div>
    <div class="wk-lab wk-lab2">Регион результата</div>
    ${regs.length
    ? `<div class="wk-regrow"><button class="wk-rnd" id="up-rnd">🎲 Случайный</button>
        <input id="up-reg" list="up-rl" placeholder="Код региона" maxlength="4" autocomplete="off" spellcheck="false" value="${esc(U.region)}"></div>
        <datalist id="up-rl">${regs.map((x) => `<option value="${esc(x)}"></option>`).join('')}</datalist>
        <div class="hint">Оставьте «Случайный», если регион не важен. Подходит ли регион, проверит сервер до сжигания.</div>`
    : `<div class="hint">В стране «${esc(COUNTRIES[U.country]?.name ?? U.country)}» нет регионов: номер выпадет случайный.</div>`}`;
  paintRnd();
}
function paintRnd() { $('#up-rnd')?.classList.toggle('on', !U.region); }
const regionText = () => (U.region.trim() ? 'регион ' + esc(U.region.trim()) : 'случайный регион');

/* ---------- Ставка ---------- */
function paintBet() {
  const n = U.bet.size;
  const cnt = $('#up-count');
  cnt.classList.toggle('full', n >= maxN());
  cnt.innerHTML = `Номеров: <b>${n} / ${maxN()}</b> · минимум ${minN()}`;
  $('#up-bet').innerHTML = [...U.bet.values()].map((it) =>
    `<button class="scell up-mini r-${esc(it.rarity)}" data-id="${esc(idOf(it))}" aria-label="Убрать номер ${esc(it.display)}">
      <span class="up-x" aria-hidden="true">×</span>
      <span class="pl-w">${renderPlate(it, 'sm')}</span>
      <span class="im"><span>${badge(it.rarity)}</span><span>${flag(it.country)}${esc(it.country)}</span></span></button>`).join('');
  const lows = (tg()?.allowed_rarities || []).slice().sort((a, b) => RARITY_ORDER.indexOf(a) - RARITY_ORDER.indexOf(b)).map(rname).join(', ');
  $('#up-bempty').innerHTML = n ? '' : `<div class="empty slim"><b>Ставка пуста</b>Подойдут ваши номера редкости: ${esc(lows)}. Нажмите на номер в ставке, чтобы убрать его</div>`;
  $('#up-clear').disabled = !n || U.busy;
  $('#up-add').disabled = U.busy;
}
function betChanged() { paintBet(); schedulePreview(); }

/* ---------- Шанс (только с сервера) ---------- */
function schedulePreview(delay = PV_DELAY) {
  clearTimeout(U.pvT);
  const my = ++U.pvReq;
  if (!U.bet.size) { U.pv = { state: 'empty' }; paintChance(); paintGo(); return; }
  U.pv = { state: 'wait' }; paintChance(); paintGo();
  U.pvT = setTimeout(() => doPreview(my), delay);
}
async function doPreview(my) {
  const key = betKey();
  try {
    const d = await api('/api/upgrader/preview', { method: 'POST', body: { target: U.target, plate_ids: [...U.bet.keys()] } });
    if (my !== U.pvReq || !alive()) return;
    U.pv = { state: 'ok', key, d };
  } catch (e) {
    if (my !== U.pvReq || !alive()) return;
    U.pv = { state: 'err', msg: e.message };
    toast(e.message); haptic.err();
  }
  paintChance(); paintGo();
}

function paintChance() {
  const ring = $('#up-ring'); if (!ring) return;
  const pv = U.pv, arc = $('#up-arc');
  ring.className = `up-ring r-${U.target}${pv.state === 'wait' ? ' wait' : ''}${pv.state === 'ok' && pv.d.chance > 0.5 ? ' hot' : ''}`;
  if (pv.state === 'wait') return;   // пока считаем: оставляем прежние цифры, кольцо притушено
  const l1 = $('#up-l1'), l2 = $('#up-l2'), rs = $('#up-reason');
  if (pv.state === 'ok') {
    const d = pv.d;
    arc.style.opacity = 1; arc.style.strokeDashoffset = 100 - d.chance_percent;
    $('#up-pct').textContent = pct(d.chance_percent) + '%';
    l1.innerHTML = `Шанс успеха: <b>${pct(d.chance_percent)}%</b>`;
    l2.innerHTML = `Очки ставки: <b>${d.points}</b> из <b>${d.target_points}</b> нужных`;
    rs.innerHTML = d.reason ? esc(d.reason) : '';
    return;
  }
  arc.style.opacity = 0; arc.style.strokeDashoffset = 100;
  $('#up-pct').textContent = '—';
  l1.innerHTML = 'Шанс успеха: <b>—</b>';
  l2.innerHTML = `Очки ставки: <b>0</b> из <b>${tg()?.points ?? '—'}</b> нужных`;
  rs.innerHTML = pv.state === 'err'
    ? `${esc(pv.msg)} <button class="up-link" id="up-pvretry">Повторить</button>`
    : 'Добавьте номера в ставку, чтобы узнать шанс';
}

function paintGo() {
  const b = $('#up-go'); if (!b) return;
  const pv = U.pv, ok = pv.state === 'ok' && pv.d.can_run && pv.key === betKey() && !U.busy;
  b.disabled = !ok;
  b.classList.toggle('pulse', ok && pv.d.chance > 0.5);   // лёгкая пульсация при шансе выше 50%
  b.innerHTML = ok ? `Апгрейд<small>${nums(pv.d.count)} → ${esc(rname(U.target))} · ${pct(pv.d.chance_percent)}%</small>` : 'Апгрейд';
}

function lock(on) {
  $('#up')?.classList.toggle('up-busy', on);
  document.querySelectorAll('#up button, #up input').forEach((el) => { el.disabled = on ? true : el.disabled; });
  if (!on && U.box) { document.querySelectorAll('#up button, #up input').forEach((el) => { el.disabled = false; }); paintBet(); paintGo(); }
}

/* ---------- «Как это работает» (всё из config) ---------- */
function paintInfo() {
  const c = U.cfg, f = c.formula || {};
  const pts = RARITY_ORDER.filter((r) => c.points?.[r] != null).map((r) => `${esc(rname(r))} — <b>${c.points[r]}</b>`).join(', ');
  const div = f.divisor && f.divisor !== 1 ? ` × ${f.divisor}` : '';
  const lim = f.min != null && f.max != null ? ` Он не бывает ниже ${pct(f.min * 100)}% и выше ${pct(f.max * 100)}%.` : '';
  $('#up-info').innerHTML = `<p><b>Очки.</b> Каждый номер даёт очки по редкости: ${pts}.</p>
    <p><b>Шанс.</b> Очки ставки делятся на очки цели${div}.${lim} Считает сервер, поэтому цифра на экране всегда настоящая.</p>
    <p><b>Ставка.</b> От ${minN()} до ${maxN()} номеров: только ваши, редкостью ниже цели и не выставленные на рынок. Все номера сгорают при любом исходе.</p>
    <p><b>Награда.</b> При успехе вы получите один номер целевой редкости выбранной страны и региона.${c.runs_per_hour ? ` Лимит: ${c.runs_per_hour} запусков в час.` : ''}</p>`;
}

/* ---------- Окно выбора номеров ---------- */
const CK = '<span class="wk-ck"><svg viewBox="0 0 24 24"><path d="M5 12.5l4.5 4.5L19 7.5"/></svg></span>';
const pkAllowed = () => RARITY_ORDER.filter((r) => tg().allowed_rarities.includes(r));
const pkCell = (it, i) => `<button class="scell wk-cell r-${esc(it.rarity)} ${P.sel.has(idOf(it)) ? 'sel' : ''}" data-i="${i}">${CK}
  <span class="pl-w">${renderPlate(it, 'sm')}</span>
  <span class="im"><span>${badge(it.rarity)}</span><span>${flag(it.country)}${esc(it.country)}</span></span></button>`;

function openPicker() {
  if (U.busy || !alive() || P.el) return;
  Object.assign(P, { sel: new Map(U.bet), rar: '', country: '', q: '', items: [], queue: [], page: 0, pages: 1, loading: false });
  const el = document.createElement('div');
  el.className = 'modal full show'; el.id = 'up-picker';
  el.innerHTML = `<div class="mcard big up-pk">
    <button class="mx" data-x aria-label="Закрыть без изменений">×</button>
    <div class="mt">Номера для ставки</div>
    <p class="hint up-pk-h">Цель: ${esc(rname(U.target))}. Здесь только ваши номера ниже этой редкости, не выставленные на рынок.</p>
    <div class="chips" id="up-pk-r"></div>
    <div class="cflt" id="up-pk-c"></div>
    <input class="search" id="up-pk-q" placeholder="Комбинация или регион" autocomplete="off" spellcheck="false">
    <div class="wk-acts"><button class="btn" id="up-pk-all">Выбрать все видимые</button><button class="btn ghost" id="up-pk-none">Снять весь выбор</button></div>
    <div class="wk-count" id="up-pk-count"></div>
    <div class="sgrid" id="up-pk-grid"></div>
    <div id="up-pk-empty"></div>
    <div id="up-pk-more"></div>
    <div class="up-pk-bar"><button class="btn" id="up-pk-done">Готово</button></div>
  </div>`;
  document.body.appendChild(el);
  document.body.classList.add('modal-open');
  P.el = el;

  el.onclick = (e) => { if (e.target.closest('[data-x]')) closePicker(false); };
  $('#up-pk-r', el).onclick = (e) => {
    const b = e.target.closest('[data-r]'); if (!b) return;
    P.rar = b.dataset.r; pkFilters(); pkLoad(true);
  };
  $('#up-pk-c', el).onclick = (e) => {
    const b = e.target.closest('[data-c]'); if (!b) return;
    P.country = P.country === b.dataset.c ? '' : b.dataset.c; pkFilters(); pkLoad(true);
  };
  let t;
  $('#up-pk-q', el).oninput = (e) => { clearTimeout(t); const v = e.target.value; t = setTimeout(() => { P.q = v; pkLoad(true); }, 400); };
  $('#up-pk-all', el).onclick = pkAll;
  $('#up-pk-none', el).onclick = () => { P.sel.clear(); pkSync(); pkCount(); haptic.tap(); };
  $('#up-pk-done', el).onclick = () => closePicker(true);
  $('#up-pk-grid', el).onclick = (e) => {
    const b = e.target.closest('.wk-cell'); if (!b) return;
    const it = P.items[+b.dataset.i]; if (!it) return;
    const id = idOf(it);
    if (id == null) return toast('Не удалось определить номер. Обновите окно.');
    if (P.sel.has(id)) { P.sel.delete(id); b.classList.remove('sel'); }
    else {
      if (P.sel.size >= maxN()) { haptic.err(); return toast(`В ставке не больше ${maxN()} номеров`); }
      P.sel.set(id, it); b.classList.add('sel');
    }
    haptic.sel(); pkCount();
  };
  pkFilters(); pkCount(); pkLoad(true);
}

function closePicker(apply) {
  if (!P.el) return;
  P.obs?.disconnect(); P.obs = null; P.req++;
  P.el.remove(); P.el = null;
  document.body.classList.remove('modal-open');
  const sel = P.sel; P.sel = null; P.items = []; P.queue = [];
  if (apply && sel && alive()) {
    const same = sel.size === U.bet.size && [...sel.keys()].every((k) => U.bet.has(k));
    if (!same) { U.bet = new Map(sel); betChanged(); }
  }
}

function pkFilters() {
  const el = P.el; if (!el) return;
  $('#up-pk-r', el).innerHTML = `<button class="chip ${P.rar === '' ? 'on' : ''}" data-r="">Все</button>` +
    pkAllowed().map((r) => `<button class="chip r-${r} ${P.rar === r ? 'on' : ''}" data-r="${r}"><i class="dot"></i>${esc(rname(r))}</button>`).join('');
  $('#up-pk-c', el).innerHTML = `<button data-c="" class="${P.country === '' ? 'on' : ''}">Все страны</button>` +
    U.cfg.countries.map((c) => `<button data-c="${esc(c.code)}" class="${P.country === c.code ? 'on' : ''}">${flag(c.code)}${esc(c.code)}</button>`).join('');
}
function pkCount() {
  if (!P.el) return;
  const n = P.sel.size, c = $('#up-pk-count', P.el);
  c.classList.toggle('full', n >= maxN());
  c.innerHTML = `Выбрано <b>${n} / ${maxN()}</b> · Показано: <b>${P.items.length}</b>`;
  $('#up-pk-done', P.el).textContent = `Готово · ${n}`;
}
function pkSync() {
  if (!P.el) return;
  P.el.querySelectorAll('#up-pk-grid .wk-cell').forEach((b) => {
    const it = P.items[+b.dataset.i];
    b.classList.toggle('sel', !!it && P.sel.has(idOf(it)));
  });
}
function pkAll() {
  let add = 0, limited = false;
  for (const it of P.items) {
    const id = idOf(it); if (id == null || P.sel.has(id)) continue;
    if (P.sel.size >= maxN()) { limited = true; break; }
    P.sel.set(id, it); add++;
  }
  pkSync(); pkCount(); haptic.ok();
  toast(limited ? `Лимит ${maxN()} номеров: добавлено ${add}` : add ? `Добавлено: ${add}` : 'Все показанные номера уже выбраны');
}

/* Загрузка: «Все» = по очереди все допустимые редкости (от низшей), каждая постранично */
async function pkLoad(reset) {
  const el = P.el; if (!el) return;
  const grid = $('#up-pk-grid', el);
  if (reset) {
    P.items = []; P.page = 0; P.pages = 1;
    P.queue = P.rar ? [P.rar] : pkAllowed();
    grid.innerHTML = '';
    $('#up-pk-empty', el).innerHTML = '<div class="loader">Загрузка…</div>';
    P.obs?.disconnect(); pkCount();
  } else if (P.loading || !P.queue.length) return;
  const my = ++P.req; P.loading = true;
  try {
    let got = 0;
    while (P.queue.length && got === 0) {   // идём дальше, пока не найдём номера или не кончатся редкости
      const rar = P.queue[0];
      const p = new URLSearchParams({ rarity: rar, page: P.page + 1, per_page: PER_PAGE });
      if (P.country) p.set('country', P.country);
      if (P.q.trim()) p.set('q', P.q.trim());
      let d;
      try { d = await api('/api/workshop/candidates?' + p); }
      catch (e) {
        if (my !== P.req || !P.el) return;
        if (String(e.message).startsWith('Для этой редкости')) { P.queue.shift(); P.page = 0; P.pages = 1; continue; }   // у редкости нет рецептов: пропускаем
        throw e;
      }
      if (my !== P.req || !P.el) return;
      const allowed = new Set(tg().allowed_rarities);
      const fresh = d.items.filter((it) => allowed.has(it.rarity));
      const from = P.items.length;
      P.items.push(...fresh); got += fresh.length;
      grid.insertAdjacentHTML('beforeend', fresh.map((it, k) => pkCell(it, from + k)).join(''));
      P.page = d.page; P.pages = d.pages;
      if (P.page >= P.pages) { P.queue.shift(); P.page = 0; P.pages = 1; }
    }
    $('#up-pk-empty', el).innerHTML = P.items.length ? '' : (P.q.trim()
      ? '<div class="empty slim"><b>Ничего не найдено</b>Измените запрос или фильтры</div>'
      : `<div class="empty slim"><b>Нет подходящих номеров</b>Здесь появятся ваши номера редкостью ниже «${esc(rname(U.target))}», не выставленные на рынок</div>`);
    pkCount(); pkArm();
  } catch (e) {
    if (my === P.req && P.el) { toast(e.message); $('#up-pk-empty', P.el).innerHTML = `<div class="error">${esc(e.message)}</div>`; }
  } finally { if (my === P.req) P.loading = false; }
}
function pkArm() {
  P.obs?.disconnect();
  const more = P.el && $('#up-pk-more', P.el);
  if (!more || !P.queue.length) return;
  P.obs = new IntersectionObserver((es) => { if (es.some((x) => x.isIntersecting)) pkLoad(false); }, { rootMargin: '400px' });
  P.obs.observe(more);
}

/* ---------- Подтверждение ---------- */
function openConfirm() {
  const pv = U.pv;
  if (U.busy || pv.state !== 'ok' || !pv.d.can_run || pv.key !== betKey()) return;
  const n = U.bet.size, first = [...U.bet.values()].slice(0, 3);
  const m = showModal('up-confirm', `<div class="mcard gold"><button class="mx" data-x aria-label="Закрыть">×</button>
    <div class="mt">Сжечь ${nums(n)} ради шанса ${pct(pv.d.chance_percent)}%?</div>
    <p class="ask"><b>Это нельзя отменить.</b> Номера сгорят при любом исходе.</p>
    <div class="wk-three">${first.map((it) => `<div>${renderPlate(it, 'sm')}</div>`).join('')}</div>
    ${n > first.length ? `<div class="wk-more dim">и ещё ${n - first.length}</div>` : ''}
    <div class="wk-dst dim">Цель: ${esc(rname(U.target))} номер · ${flag(U.country)}${esc(U.country)} · ${regionText()}</div>
    <div class="mb2"><button class="btn ghost" data-x>Отмена</button><button class="btn" id="up-do" disabled>Апгрейд</button></div></div>`, false);
  const go = $('#up-do', m);
  setTimeout(() => { if (go.isConnected && m.classList.contains('show')) go.disabled = false; }, CONFIRM_DELAY);
  go.onclick = () => { if (go.disabled) return; go.disabled = true; hideModal(m); run(); };
}

/* ---------- Запуск: колесо, запрос, результат ---------- */
const wheelHtml = (p) => `<div class="mcard gold up-res" id="up-card">
  <div class="up-wheel spin r-${esc(U.target)}" id="up-wheel">
    <svg viewBox="0 0 200 200" aria-hidden="true"><circle class="up-trk" cx="100" cy="100" r="84"/><circle class="up-arc" id="up-warc" cx="100" cy="100" r="84" pathLength="100" style="stroke-dashoffset:${100 - p}"/></svg>
    <div class="up-orbit"></div>
    <div class="up-needle" id="up-needle"><i></i></div>
    <div class="up-rc"><b>${pct(p)}%</b><small>шанс</small></div>
  </div>
  <div id="up-out"><div class="mt">Колесо вращается…</div><p class="dim">Ставка отправлена в апгрейдер</p></div></div>`;

async function run() {
  if (U.busy) return;                                   // защита от повторной отправки
  const pv = U.pv;
  if (pv.state !== 'ok' || !pv.d.can_run || pv.key !== betKey()) return;
  const body = { target: U.target, country: U.country, region: U.region.trim() || null, plate_ids: [...U.bet.keys()] };
  U.busy = true; lock(true); haptic.heavy();
  clearTimeout(U.pvT); U.pvReq++;                       // отменяем отложенные запросы шанса
  const rm = showModal('up-result', wheelHtml(pv.d.chance_percent), true);
  try {
    const [res] = await Promise.all([api('/api/upgrader/run', { method: 'POST', body }), sleep(SPIN_MIN)]);
    U.bet.clear();                                      // ставка сгорела при любом исходе
    emitChanged();                                      // склад и рынок помечаются на перезагрузку
    refreshProfile();                                   // профиль: очки коллекции, шапка
    await reveal(rm, res);
  } catch (e) {
    hideModal(rm); haptic.err(); toast(e.message);      // при ошибке сервер ничего не сжигает
  } finally {
    U.busy = false;
    if (U.box) { lock(false); paintBet(); schedulePreview(0); }   // синхронизируем ставку и шанс с сервером
  }
}

async function refreshProfile() {
  try {
    const d = await api('/api/me');
    const p = d.profile ?? (d.nickname ? d : null);
    if (p) setProfile(p);
  } catch { /* не критично: профиль обновится при следующем открытии */ }
}

async function reveal(rm, res) {
  const wheel = $('#up-wheel', rm), needle = $('#up-needle', rm), arc = $('#up-warc', rm), out = $('#up-out', rm), card = $('#up-card', rm);
  if (!wheel || !out) return;
  const ch = Math.min(1, Math.max(0, Number(res.chance) || 0)), seg = ch * 360;
  const ok = !!res.success && !!res.reward;
  const rnd = (a, b) => a + Math.random() * (b - a);
  const ang = ok ? seg * rnd(0.15, 0.85) : seg + (360 - seg) * rnd(0.1, 0.9);   // стрелка встаёт внутри дуги успеха или вне её
  arc.style.strokeDashoffset = 100 - ch * 100;
  wheel.classList.remove('spin'); wheel.classList.add('stop');
  const red = reduced();
  needle.style.transition = 'none'; needle.style.transform = 'rotate(0deg)'; void needle.offsetWidth;
  needle.style.transition = red ? 'transform .3s' : `transform ${STOP_MS}ms cubic-bezier(.12,.62,.08,1)`;
  needle.style.transform = `rotate(${(red ? 0 : 1800) + ang}deg)`;
  await sleep(red ? 400 : STOP_MS + 250);
  if (!rm.isConnected) return;

  if (!ok) {
    card.classList.remove('gold'); card.classList.add('fail'); wheel.classList.add('fail');
    out.innerHTML = `<div class="up-t fail">Не получилось, ставка сгорела</div>
      <p class="wk-meta">Сожжено: ${nums(res.burned_count)} · шанс был ${pct(res.chance_percent)}%</p>
      <div class="wk-rb"><button class="btn" id="up-again">Ещё раз</button><button class="btn ghost" data-x>Закрыть</button></div>`;
    haptic.err();
    $('#up-again', rm).onclick = () => { hideModal(rm); setTimeout(openPicker, 60); };   // ставка пуста: сразу открываем выбор
    return;
  }
  const p = res.reward.plate;
  card.classList.remove('gold'); card.classList.add('ok', `r-${p.rarity}`);
  wheel.classList.remove(`r-${U.target}`); wheel.classList.add('ok', `r-${p.rarity}`);
  out.innerHTML = `<div class="reel fx idle r-${esc(p.rarity)}"><i class="flash"></i><div class="row">${renderPlate(p, 'lg')}</div></div>
    <div class="cen up-bd">${badge(p.rarity, 'lg')}</div>
    <div class="up-t">Новый номер в коллекции!</div>
    <p class="wk-meta">${flag(p.country)}${esc(COUNTRIES[p.country]?.name ?? p.country)}${p.region ? ' · регион ' + esc(p.region) : ''} · шанс был ${pct(res.chance_percent)}%${res.reward.downgraded ? '<br>Выпал номер другой редкости, чем цель.' : ''}</p>
    <div class="wk-rb"><button class="btn" data-x>Отлично</button><button class="btn ghost" id="up-stash">На склад</button></div>`;
  setTimeout(() => burst(p.rarity), 120);   // конфетти и вспышка по редкости
  haptic.ok();
  $('#up-stash', rm).onclick = () => { hideModal(rm); document.dispatchEvent(new CustomEvent('nav', { detail: 'stash' })); };
}
