/* Вкладка «Крутить»: только ручной claim, одна прокрутка, состояние сервера — источник истины. */
import { $, api, esc, laurel, toast, haptic } from './api.js';
import { COUNTRIES, RARITY, RARITY_ORDER, flag, rank, renderLargePlate, updatePlateSnow, randomPlate } from './plate.js';
import { state, applySpin } from './profile.js';
import { selectRowMarkup, bindSelectRows } from './select-row.js';
import { regionMarkup, bindRegion, loadRegions, setRegionCountry, getRegion, resetRegion, setRegionDisabled } from './region.js';
import { firGarlandSVG } from './festive.js';
import { sfx } from './sound.js';
import { openModal } from './car-view.js';
import { openAntiskip } from './antiskip.js';
import { onSync } from './live.js';

const st = { free: 0, max: 10, regen: 360, deadline: 0, busy: false, warned: false,
  pending: null, pendingDeadline: 0, interval: 0 };
let holdUntil = 0;
let statusRequest = 0;
let country = 'RU';
try { const saved = localStorage.getItem('country'); if (COUNTRIES[saved]) country = saved; } catch { /* без памяти выбора */ }
let oddsRequest = 0;
let oddsCache = null;
const motionReduced = () => matchMedia('(prefers-reduced-motion: reduce)').matches;
const rarityClass = (value) => RARITY_ORDER.includes(value) ? `r-${value}` : '';
const lockIcon = '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="5" y="10" width="14" height="11" rx="2"/><path d="M8 10V7a4 4 0 0 1 8 0v3M12 14v3"/></svg>';
const stashIcon = '<svg viewBox="0 0 24 24" aria-hidden="true"><use href="#i-stash"/></svg>';
const spinIcon = '<svg viewBox="0 0 24 24" aria-hidden="true"><use href="#i-spin"/></svg>';

// Идёт запрос, вращение или коротко показывается его результат.
export const spinBusy = () => st.busy || Date.now() < holdUntil;

export function mountSpin() {
  $('#tab-spin').innerHTML = `${selectRowMarkup({ id: 'dd', className: 'dd', label: 'Страна:', value: country,
      valueHtml: countryValue(), animated: true,
      options: Object.entries(COUNTRIES).map(([code, item]) => ({ value: code, label: item.name, leadingHtml: flag(code) })) })}
    ${regionMarkup()}
    <div class="stage" id="spin-stage">
      ${firGarlandSVG()}
      <div class="spin-result-title">Ваш новый номер</div>
      <div class="reel idle" id="reel"><div class="track" id="track"></div><div class="flash"></div></div>
      <div class="res" id="res"></div>
      <div class="spin-actions" id="spin-actions"></div>
      <div class="spin-free-line" id="free-line">Бесплатных осталось: <b id="free-txt">0 / 10</b><span id="free-timer"></span></div>
    </div>
    <section class="spin-odds card" id="spin-odds" aria-label="Комбинации гражданских номеров"></section>`;

  bindSelectRows($('#tab-spin'), ({ id, value }) => {
    if (id !== 'dd') return;
    country = value;
    try { localStorage.setItem('country', country); } catch { /* без памяти выбора */ }
    updateCountry(); setRegionCountry(country); haptic.sel();
    if (!st.busy && !st.pending) idle();
  }, (open) => {
    void sfx.unlock().then(() => sfx.play(open ? 'unroll' : 'roll_up')).catch(() => {});
  });
  bindRegion(); setRegionCountry(country); loadRegions();
  renderStats(); idle(); loadOdds();
  $('#tab-spin').addEventListener('click', handleSpinClick);
  if (st.interval) clearInterval(st.interval);
  st.interval = setInterval(tick, 250);
  loadStatus();
}

// Шаг 24: прокрутка или получение номера на другом устройстве — статус (бесплатные, ожидающий номер) перечитывается,
// но не во время своей прокрутки
onSync(['profile', 'plates'], () => { if ($('#tab-spin')?.classList.contains('active') && !spinBusy()) loadStatus(); });
export const showSpin = () => { loadRegions(); return loadStatus(); };  // повторная проверка при каждом возврате на вкладку

const countryValue = () => `${flag(country)}<span>${esc(COUNTRIES[country].name)}</span>`;

// Обновляем строку на месте: замена разметки оборвала бы анимацию сворачивания.
function updateCountry() {
  const root = $('#dd');
  if (!root) return;
  root.querySelector('.select-row-value').innerHTML = countryValue();
  root.querySelectorAll('[data-select-option]').forEach((option) => {
    option.classList.toggle('sel', option.dataset.selectOption === country);
  });
}

// Сначала используется бесплатный запас, затем лавры — по серверным значениям статуса.
const cost = () => (st.free > 0 ? 'Бесплатно' : `−1 ${laurel()}`);   // HTML: значок лавра
function renderStats() {
  $('#free-txt').textContent = `${st.free} / ${st.max}`;
  renderTimer(); renderPendingActions();
}

async function loadOdds() {
  const request = ++oddsRequest;
  try {
    if (!oddsCache) oddsCache = await api('/api/info/odds');
    if (request !== oddsRequest || !$('#spin-odds')) return;
    const rarities = oddsCache.rarities || [];
    const valid = rarities.filter((item) => RARITY_ORDER.includes(item.id));
    const segments = valid.map((item) => `<i class="rarity-segment r-${esc(item.id)}" style="--segment:${Math.min(100, Math.max(0, Number(item.weight_percent) || 0))}" title="${esc(item.name)}: ${esc(item.weight_percent)}%"></i>`).join('');
    const labels = valid.map((item) => `<span><i class="rarity-dot r-${esc(item.id)}"></i>${esc(item.name)} <b>${esc(item.weight_percent)}%</b></span>`).join('');
    $('#spin-odds').innerHTML = `<div class="spin-odds-head"><b>Комбинации гражданских номеров</b><a href="#" data-odds>Все типы и шансы выпадения <span>›</span></a></div>
      <div class="rarity-strip" role="img" aria-label="Шансы выпадения по редкости">${segments}</div><div class="rarity-legend">${labels}</div>`;
    $('#spin-odds').onclick = (event) => { if (event.target.closest('[data-odds]')) { event.preventDefault(); document.dispatchEvent(new CustomEvent('screen', { detail: 'odds' })); } };
  } catch { /* Плашка шансов необязательна при временной ошибке API. */ }
}

function renderTimer() {
  const el = $('#free-timer');
  if (!el) return;
  if (st.free >= st.max || !st.deadline) { el.textContent = ''; return; }
  const s = Math.max(0, Math.ceil((st.deadline - Date.now()) / 1000));
  el.textContent = ` · следующая через ${String(Math.floor(s / 60)).padStart(2, '0')}:${String(s % 60).padStart(2, '0')}`;
}

function setPending(pending) {
  st.pending = pending || null;
  const left = Math.max(0, Number(st.pending?.lock_seconds_left) || 0);
  st.pendingDeadline = st.pending?.protected && left ? performance.now() + left * 1000 : 0;
  setPendingDot(Boolean(st.pending));
}

function setStatus(data) {
  st.free = Number(data.free_spins ?? st.free);
  st.max = Number(data.free_spins_max ?? st.max);
  st.regen = Number(data.regen_seconds ?? st.regen);
  st.deadline = st.free < st.max && Number(data.next_free_in) > 0
    ? Date.now() + Number(data.next_free_in) * 1000 : 0;
  if (Object.hasOwn(data, 'pending')) setPending(data.pending);
}

function setPendingDot(on) {
  document.querySelector('#nav button[data-tab="spin"]')?.classList.toggle('has-dot', on);
}

function remainingLock() {
  return st.pendingDeadline ? Math.max(0, Math.ceil((st.pendingDeadline - performance.now()) / 1000)) : 0;
}

/* Шаг 18Ж: экран «Крутить» устроен одинаково до и после прокрутки — над карточкой ничего не появляется
   и не исчезает, поэтому номер не сдвигается при остановке барабана. Строка кнопок в карточке есть всегда:
   «На склад» неактивна, пока нет выпавшего номера; «Крутить» / «Крутить дальше»; антискип. */
function renderPendingActions() {
  const actions = $('#spin-actions');
  if (!actions) return;
  // Кнопки создаются один раз и дальше меняются на месте: пересоздание каждые 250 мс (таймер)
  // перезапускало переход и анимацию — кнопка «На склад» моргала.
  if (!actions.firstElementChild) {
    actions.innerHTML = `<button class="btn spin-claim" data-action="claim" disabled>${stashIcon}<span>На склад</span></button>
    <button class="btn ghost spin-next" data-action="spin">${spinIcon}<span><b class="spin-next-t"></b><small class="spin-next-c"></small></span></button>
    <button class="spin-lock" data-action="antiskip" aria-label="Антискип" title="Антискип">${lockIcon}</button>`;
  }
  const pending = st.pending;
  // пока барабан крутится, отсчёт защиты нового номера не показываем: он выдал бы редкость до остановки
  const lockLeft = !st.busy && pending?.protected ? remainingLock() : 0;
  const set = (el, prop, value) => { if (el && el[prop] !== value) el[prop] = value; };
  set(actions.querySelector('.spin-claim'), 'disabled', st.busy || !pending);
  set(actions.querySelector('.spin-next'), 'disabled', st.busy || lockLeft > 0);
  set(actions.querySelector('.spin-lock'), 'disabled', st.busy);
  set(actions.querySelector('.spin-next-t'), 'textContent', `${pending ? 'Крутить дальше' : 'Крутить'}${lockLeft ? ` · ${lockLeft}` : ''}`);
  const c = actions.querySelector('.spin-next-c'), html = cost();
  if (c && c.dataset.v !== html) { c.dataset.v = html; c.innerHTML = html; }
}

function renderPending(pending, fadeIn = false) {
  if (!$('#spin-actions')) return;
  if (!pending) { idle(); return; }
  const plate = pending.plate;
  const reason = pending.matched === 'auto_rarity'
    ? `Автозащита: ${esc((RARITY[plate.rarity]?.name || plate.rarity || '').toLowerCase())}`
    : 'Защита: антискип';
  const protect = pending.protected
    ? `<div class="spin-protection">${lockIcon}<span>${reason}</span><b id="spin-lock-count">${remainingLock() ? `${remainingLock()} сек` : 'Подтверждение при пропуске'}</b></div>`
    : '';
  $('#reel').className = `reel pending fx ${rarityClass(plate.rarity)}`;
  $('#track').style.cssText = '';
  $('#track').innerHTML = `<div class="row">${renderLargePlate(plate)}</div>`;
  updatePlateSnow($('#track'));
  $('#res').innerHTML = `<div class="spin-result-line"><span class="spin-result-rarity ${rarityClass(plate.rarity)}"><i></i>${esc(RARITY[plate.rarity]?.name || plate.rarity)}</span>
    <span class="spin-result-caption">Забрать или испытать удачу ещё раз?</span></div>${protect}`;
  renderPendingActions();
  if (fadeIn) spinFadeIn();
}

// Строка редкости после остановки появляется плавно, без смещения (только opacity); «На склад» — переходом opacity в CSS.
let fadeTimer = 0;
function spinFadeIn() {
  const els = [$('#res')].filter(Boolean);
  els.forEach((el) => { el.classList.remove('spin-in'); void el.offsetWidth; el.classList.add('spin-in'); });
  clearTimeout(fadeTimer);
  fadeTimer = setTimeout(() => els.forEach((el) => el.classList.remove('spin-in')), 400);
}

function idle() {
  const reel = $('#reel'), track = $('#track'), result = $('#res');
  if (!reel || !track || !result) return;
  reel.className = 'reel idle';
  track.style.cssText = '';
  track.innerHTML = `<div class="row">${renderLargePlate(randomPlate(country))}</div>`;
  updatePlateSnow(track);
  // та же разметка, что у строки редкости: высота блока под номером одинакова до и после прокрутки
  result.innerHTML = `<div class="spin-result-line spin-result-idle"><span class="spin-result-rarity" aria-hidden="true"><i></i>Обычный</span>
    <span class="spin-result-caption">Выбери страну и нажми «Крутить»</span></div>`;
  renderPendingActions();
}

function tick() {
  if (st.deadline && st.free < st.max && Date.now() >= st.deadline) {
    while (st.deadline && st.free < st.max && Date.now() >= st.deadline) {
      st.free++; st.deadline += st.regen * 1000;
    }
    if (st.free >= st.max) st.deadline = 0;
    renderStats();
  } else renderTimer();
  if (st.pending) {
    renderPendingActions();
    const counter = $('#spin-lock-count');
    if (counter) counter.textContent = remainingLock() ? `${remainingLock()} сек` : 'Подтверждение при пропуске';
  }
}

async function loadStatus(force = false) {
  if (st.busy && !force) return;
  const request = ++statusRequest;
  try {
    const data = await api('/api/spin/status');
    if (request !== statusRequest) return;
    setStatus(data); applySpin({ laurels: data.laurels }); renderStats(); renderPending(st.pending);
  } catch (error) {
    if (error.name === 'AbortError') return;
    if (force || !st.warned) { st.warned = true; toast(error.message); }
  }
}

function setBusy(value) {
  st.busy = value;
  const dropdown = $('#dd-btn'); if (dropdown) dropdown.disabled = value;
  const locks = document.querySelectorAll('#tab-spin .spin-lock');
  locks.forEach((button) => { button.disabled = value; });
  setRegionDisabled(value);
  renderPendingActions();
}

function handleSpinClick(event) {
  const action = event.target.closest('[data-action]')?.dataset.action;
  if (!action) return;
  if (action === 'antiskip') { sfx.play('tap'); openAntiskip(); }
  else if (action === 'claim') { sfx.play('tap'); claimPending(); }
  else if (action === 'spin') { sfx.play('tap'); advanceSpin(); }
}

function advanceSpin() {
  if (st.busy) return;
  if (st.pending?.protected) {
    if (remainingLock() > 0) return;
    showSkipConfirmation();
    return;
  }
  spinOne(false);
}

function showSkipConfirmation() {
  const modal = openModal(`<div class="mcard gold spin-confirm-card">
    <h2>Пропустить этот номер?</h2><p>Он будет потерян, если вы продолжите прокрутку.</p>
    <div class="spin-confirm-actions"><button class="btn ghost" data-stay>Оставить</button><button class="btn" data-skip>Пропустить</button></div>
  </div>`, { top: true });
  modal.el.querySelector('[data-stay]').onclick = () => { sfx.play('tap'); modal.close(); };
  modal.el.querySelector('[data-skip]').onclick = () => { sfx.play('tap'); modal.close(); spinOne(true); };
}

function setServerLock(seconds) {
  if (!st.pending) return;
  st.pending = { ...st.pending, protected: true };
  st.pendingDeadline = performance.now() + Math.max(0, Number(seconds) || 0) * 1000;
  renderPending(st.pending);
}

async function spinOne(confirmSkip) {
  if (st.busy) return;
  st.busy = true; statusRequest++;
  setBusy(true);
  const previousLevel = state.profile?.level ?? 1;
  // Шаг 18Г: барабан крутится сразу по нажатию, пока сервер решает результат
  sfx.play('spin_start');
  startPrespin();
  try {
    const body = { country, count: 1, manual_claim: true };
    const region = getRegion();
    if (region) body.region = region;
    if (confirmSkip) body.confirm_skip = true;
    const result = await api('/api/spin', { method: 'POST', body });
    if (!result.pending?.plate) {
      applySpin(result); await loadStatus(true);
      throw new Error('В ответе сервера отсутствует новый номер.');
    }
    setStatus(result); applySpin(result); renderStats();   // карточку номера — после остановки барабана
    await playSymbols(result.pending.plate);
    holdUntil = Date.now() + 2600;
    sfx.play(`spin_result_${RARITY_ORDER.includes(result.pending.plate.rarity) ? result.pending.plate.rarity : 'common'}`);
    const rarityRank = rank(result.pending.plate.rarity);
    rarityRank >= 4 ? haptic.heavy() : rarityRank >= 2 ? haptic.ok() : haptic.tap();
    renderPending(st.pending, true);
    if (region && result.region_applied === false) toast(`Регион ${region} не подходит этой редкости, выдан случайный`);
    if (result.level > previousLevel) setTimeout(() => toast(`Новый уровень: ${result.level} 🎉`), 900);
  } catch (error) {
    if (cancelReel()) renderPending(st.pending);   // барабан останавливается: прежний номер или заставка
    sfx.play('fail'); haptic.err();
    if (error.code === 'spin_locked') {
      setServerLock(error.retry_after); toast(error.message || 'Подождите перед следующей прокруткой.');
      await loadStatus(true);  // уточняем причину защиты и оставшееся время по серверному статусу
    } else if (error.code === 'skip_confirm_required') {
      if (!st.pending) await loadStatus(true);
      if (st.pending) { st.pending = { ...st.pending, protected: true }; renderPending(st.pending); }
      showSkipConfirmation();
    } else if (error.code === 'pending_conflict' || error.code === 'no_pending') {
      toast(error.message); await loadStatus(true);
    } else {
      if (error.code === 'invalid_region') resetRegion();
      toast(error.message);
    }
  } finally { setBusy(false); }
}

/* Барабан (шаг 18Д): одна непрерывная анимация на requestAnimationFrame.
   По нажатию крутится случайный номер страны (результат он не определяет). Положение каждой ленты
   считается от общего времени старта: x = SPEED·t + фаза, в «знаках» ленты. Когда приходит ответ,
   на месте случайного номера рисуется настоящий, и его ленты продолжают с той же долей шага
   (дробной частью x), то есть без скачка; затем каждая лента, слева направо со сдвигом, тормозит
   ease-out (кубическая) до своего настоящего символа. Начальная скорость торможения равна скорости
   вращения: путь D подбирается так, что 3·D/T = SPEED, T около SPIN_DECEL_MS.
   Ответ быстрее SPIN_MIN_MS — барабан всё равно крутится не меньше SPIN_MIN_MS; ответ поздно —
   крутится с той же скоростью, пока не придёт. При ошибке — cancelReel и прежний номер.
   При prefers-reduced-motion анимации нет. */
const SPIN_SPEED = 13;            // знаков ленты в секунду
const SPIN_MIN_MS = 500;
const SPIN_DECEL_MS = 1220;
const SPIN_STAGGER_MS = 45;       // сдвиг начала торможения соседних символов (слева направо)
const SPIN_STAGGER_MAX = 320;
let reelRun = null;

/* Ленты барабана. Символ нарисован тремя слоями (светлое и тёмное тиснение со сдвигом и сам знак),
   у каждого слоя своя копия ленты в окне с теми же x, y. Копии одного символа — одна лента: одна фаза,
   одно торможение и одно положение, иначе слой тиснения тормозит отдельно и виден «призраком». */
function reelStrips(track) {
  const lanes = new Map();
  for (const g of track.querySelectorAll('.pgs')) {
    const win = g.parentElement, key = `${win?.getAttribute('x')},${win?.getAttribute('y')}`;
    const lane = lanes.get(key);
    if (lane) { lane.gs.push(g); continue; }
    const n = g.children.length;
    const roll = Number.parseFloat(g.style.getPropertyValue('--roll')) || 0;
    lanes.set(key, { gs: [g], k: lanes.size, n, roll, pitch: n > 1 ? -roll / (n - 1) : 0, stop: null });
  }
  // единица смещения в координатах знака на 1 физический пиксель экрана (для движения по целым пикселям)
  const pl = track.querySelector('.pl'), w = pl?.getBoundingClientRect().width || 0;
  const unit = w > 0 ? 520 / (w * (window.devicePixelRatio || 1)) : 0;
  return [...lanes.values()].map((s) => Object.assign(s, { unit }));
}

function reelMount(track, plate) {
  track.style.cssText = '';
  track.innerHTML = `<div class="row">${renderLargePlate(plate, { rolling: true })}</div>`;
  updatePlateSnow(track);
  track.querySelector('.pl')?.classList.add('jsroll');
  return reelStrips(track);
}

const reelX = (run, s, now) => SPIN_SPEED * (now - run.t0) / 1000 + s.k * 0.37;

function reelStop(s, x, now) {
  const span = s.n - 1, frac = x - Math.floor(x);
  const ideal = SPIN_SPEED * SPIN_DECEL_MS / 1000 / 3;
  const j = Math.max(0, Math.round(span - frac - ideal));
  const D = Math.max(0, span - frac - j);
  s.stop = { t: now, o0: span - D, D, T: D > 0 ? 3 * D / SPIN_SPEED * 1000 : 0 };
}

function reelFrame(now) {
  const run = reelRun;
  if (!run) return;
  run.last = now;
  let moving = false;
  for (const s of run.strips) {
    if (s.n < 2) continue;
    if (!s.stop && run.landAt != null && now >= run.landAt + Math.min(s.k * SPIN_STAGGER_MS, SPIN_STAGGER_MAX)) {
      reelStop(s, reelX(run, s, now), now);
    }
    let y;
    if (s.stop && now - s.stop.t >= s.stop.T) {
      y = s.roll;   // ровно положение настоящего символа, как в неподвижном знаке
    } else {
      let off;
      if (s.stop) {
        const u = (now - s.stop.t) / s.stop.T;
        off = s.stop.o0 + s.stop.D * (1 - (1 - u) ** 3);
      } else {
        off = reelX(run, s, now) % (s.n - 1);
      }
      moving = true;
      y = -off * s.pitch;
      // в движении — целыми физическими пикселями от финального положения: последний шаг приходит точно в него
      if (s.unit) y = s.roll + Math.round((y - s.roll) / s.unit) * s.unit;
    }
    const tf = `translateY(${y.toFixed(3)}px)`;
    for (const g of s.gs) g.style.transform = tf;
  }
  if (run.landAt != null && !moving) { reelFinish(); return; }
  run.raf = requestAnimationFrame(reelFrame);
}

function reelTicks(on) {
  clearInterval(prespinTicks); prespinTicks = 0;
  if (on) { sfx.play('spin_tick'); prespinTicks = setInterval(() => sfx.play('spin_tick'), 180); }
}
let prespinTicks = 0;

function reelFinish() {
  const run = reelRun;
  if (!run) return;
  cancelAnimationFrame(run.raf); reelRun = null;
  reelTicks(false);
  $('#res')?.classList.remove('spin-res-wait');
  run.resolve?.();
}

// Барабан крутится сразу по нажатию, пока сервер решает результат
function startPrespin() {
  if (motionReduced()) return;
  const reel = $('#reel'), track = $('#track');
  if (!reel || !track) return;
  cancelReel();
  reel.className = 'reel spinning';
  const plate = randomPlate(country);
  const region = getRegion();   // выбранный регион РФ — та же длина, что у будущего номера
  if (country === 'RU' && region && /^\d{2,3}$/.test(region)) plate.display = plate.display.replace(/\d+$/, region);
  const now = performance.now();
  reelRun = { t0: now, strips: reelMount(track, plate), landAt: null, raf: 0, resolve: null };
  $('#res')?.classList.add('spin-res-wait');   // прежняя строка редкости не должна выглядеть как результат
  reelTicks(true);
  reelRun.raf = requestAnimationFrame(reelFrame);
}

// Останавливает барабан без результата (ошибка); true — если он крутился.
function cancelReel() {
  const run = reelRun;
  if (!run) return false;
  cancelAnimationFrame(run.raf); reelRun = null;
  reelTicks(false);
  $('#res')?.classList.remove('spin-res-wait');
  run.resolve?.();
  return true;
}

// Настоящий номер: ленты продолжают с текущей фазы и тормозят до своих символов.
function playSymbols(plate) {
  const reel = $('#reel'), track = $('#track');
  if (motionReduced() || !reel || !track) {
    cancelReel();
    if (reel) reel.className = `reel ${rarityClass(plate.rarity)} pending`;
    if (track) { track.style.cssText = ''; track.innerHTML = `<div class="row">${renderLargePlate(plate)}</div>`; updatePlateSnow(track); }
    return Promise.resolve();
  }
  const now = performance.now();
  if (!reelRun) {   // перебора не было (например, он отменён): крутим с этого момента
    reelRun = { t0: now, strips: [], landAt: null, raf: 0, resolve: null };
    reelTicks(true);
  }
  const run = reelRun;
  reel.className = `reel ${rarityClass(plate.rarity)} spinning`;
  run.strips = reelMount(track, plate);
  run.landAt = Math.max(now, run.t0 + SPIN_MIN_MS);
  // новый номер ставится ровно в положение, показанное в последнем кадре (по его времени), без пустого кадра
  cancelAnimationFrame(run.raf);
  reelFrame(run.last ?? now);
  return new Promise((resolve) => { run.resolve = resolve; });
}

async function claimPending() {
  if (st.busy || !st.pending) return;
  st.busy = true; statusRequest++;
  setBusy(true);
  try {
    const result = await api('/api/spin/claim', { method: 'POST' });
    sfx.play('success'); haptic.ok(); applySpin(result);
    await animateToStash();
    st.pending = null; st.pendingDeadline = 0; setPendingDot(false);
    document.dispatchEvent(new Event('plates:changed'));
    renderStats(); renderPending(null); toast('Номер добавлен на склад');
  } catch (error) {
    sfx.play('fail'); haptic.err(); toast(error.message);
    if (error.code === 'no_pending' || error.code === 'pending_conflict') await loadStatus(true);
  } finally { setBusy(false); }
}

async function animateToStash() {
  if (motionReduced()) return;
  const card = $('#spin-stage'), stash = document.querySelector('#nav button[data-tab="stash"]');
  if (!card || !stash || typeof card.animate !== 'function') return;
  const a = card.getBoundingClientRect(), b = stash.getBoundingClientRect();
  const dx = b.left + b.width / 2 - (a.left + a.width / 2);
  const dy = b.top + b.height / 2 - (a.top + a.height / 2);
  try {
    await card.animate([
      { transform: 'translate(0,0) scale(1)', opacity: 1 },
      { transform: `translate(${dx}px,${dy}px) scale(.14)`, opacity: .14 },
    ], { duration: 420, easing: 'cubic-bezier(.2,.8,.25,1)' }).finished;
  } catch { /* отменённая анимация не меняет результат claim */ }
}
