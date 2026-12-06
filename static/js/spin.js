/* Вкладка «Крутить»: выбор страны, бесплатный запас, анимация ленты, результат */
import { $, api, esc, toast, haptic } from './api.js';
import { COUNTRIES, RARITY_ORDER, badge, flag, rank, renderPlate, renderLargePlate, updatePlateSnow, randomPlate } from './plate.js';
import { state, applySpin } from './profile.js';
import { selectRowMarkup, bindSelectRows } from './select-row.js';
import { firGarlandSVG } from './festive.js';
import { sfx } from './sound.js';

const st = { free: 0, max: 10, regen: 360, deadline: 0, busy: false, warned: false };
let holdUntil = 0;
// Идёт прокрутка или только что показан результат (золотая снежинка в это время не появляется)
export const spinBusy = () => st.busy || Date.now() < holdUntil;
const rarityClass = (value) => RARITY_ORDER.includes(value) ? `r-${value}` : '';
let country = localStorage.getItem('country');
if (!COUNTRIES[country]) country = 'RU';
let oddsRequest = 0;
let oddsCache = null;

export function mountSpin() {
  $('#tab-spin').innerHTML = `<h1 class="h1">Крутить</h1>
    <div class="card spin-top">
      ${selectRowMarkup({ id: 'dd', className: 'dd', label: 'Страна', value: country,
        valueHtml: `${flag(country)}<span>${esc(COUNTRIES[country].name)}</span>`,
        options: Object.entries(COUNTRIES).map(([code, item]) => ({ value: code, label: item.name, leadingHtml: flag(code) })) })}
      <div class="spin-stats">
        <div class="spin-free"><small>Бесплатные прокрутки</small><b id="free-txt">0/10</b><span id="free-timer"></span>
          <div class="spin-stock-track" aria-hidden="true"><i id="free-progress"></i></div></div>
        <div class="lau"><small>Ваш запас</small><b id="lau-txt">🌿 0</b><span>лавров</span></div>
      </div>
    </div>
    <div class="spin-btns"><button class="btn" id="spin1"></button><button class="btn ghost" id="spin10"></button></div>
    <div class="stage">
      ${firGarlandSVG()}
      <div class="spin-result-title">Ваш новый номер</div>
      <div class="reel" id="reel"><div class="track" id="track"></div><div class="flash"></div></div>
      <div class="res" id="res"></div>
    </div>
    <section class="spin-odds card" id="spin-odds" aria-label="Комбинации гражданских номеров"></section>`;
  bindSelectRows($('#tab-spin'), ({ id, value }) => {
    if (id !== 'dd') return;
    country = value; localStorage.setItem('country', country); renderDd(); haptic.sel();
    if (!st.busy) idle();
  });
  renderDd(); renderStats(); idle(); loadOdds();
  $('#spin1').onclick = () => doSpin(1);
  $('#spin10').onclick = () => doSpin(10);
  setInterval(tick, 1000);
  loadStatus();
}
export const showSpin = () => loadStatus();   // при возврате на вкладку сверяемся с сервером

/* ---------- Состояние и подписи ---------- */
function renderDd() {
  const root = $('#dd');
  if (!root) return;
  root.outerHTML = selectRowMarkup({ id: 'dd', className: 'dd', label: 'Страна', value: country,
    valueHtml: `${flag(country)}<span>${esc(COUNTRIES[country].name)}</span>`,
    options: Object.entries(COUNTRIES).map(([code, item]) => ({ value: code, label: item.name, leadingHtml: flag(code) })) });
}
// Что спишется: сначала бесплатные, остальное лаврами (как на сервере)
const cost = (n) => (st.free >= n ? 'бесплатно' : st.free === 0 ? `−${n} 🌿` : `${st.free} беспл. + ${n - st.free} 🌿`);
function renderStats() {
  $('#free-txt').textContent = `${st.free}/${st.max}`;
  $('#lau-txt').textContent = `🌿 ${state.profile?.laurels ?? 0}`;
  const progress = $('#free-progress');
  if (progress) progress.style.width = `${st.max ? Math.min(100, Math.max(0, st.free / st.max * 100)) : 0}%`;
  $('#spin1').innerHTML = `Крутить x1<small>${cost(1)}</small>`;
  $('#spin10').innerHTML = `Крутить x10<small>${cost(10)}</small>`;
  renderTimer();
}
async function loadOdds() {
  const request = ++oddsRequest;
  try {
    if (!oddsCache) oddsCache = await api('/api/info/odds');
    if (request !== oddsRequest || !$('#spin-odds')) return;
    const rarities = oddsCache.rarities || [];
    const valid = rarities.filter((item) => RARITY_ORDER.includes(item.id));
    const segments = valid.map((item) => `<i class="rarity-segment r-${item.id}" style="--segment:${Math.min(100, Math.max(0, Number(item.weight_percent) || 0))}" title="${esc(item.name)}: ${esc(item.weight_percent)}%"></i>`).join('');
    const labels = valid.map((item) => `<span><i class="rarity-dot r-${item.id}"></i>${esc(item.name)} <b>${esc(item.weight_percent)}%</b></span>`).join('');
    $('#spin-odds').innerHTML = `<div class="spin-odds-head"><b>Комбинации гражданских номеров</b><a href="#" data-odds>Все типы и шансы выпадения <span>›</span></a></div>
      <div class="rarity-strip" role="img" aria-label="Шансы выпадения по редкости">${segments}</div><div class="rarity-legend">${labels}</div>`;
    $('#spin-odds').onclick = (event) => { if (event.target.closest('[data-odds]')) { event.preventDefault(); document.dispatchEvent(new CustomEvent('screen', { detail: 'odds' })); } };
  } catch { /* Плашка шансов необязательна при временной ошибке API. */ }
}
function renderTimer() {
  const el = $('#free-timer');
  if (st.free >= st.max || !st.deadline) { el.textContent = 'Запас полон'; return; }
  const s = Math.max(0, Math.ceil((st.deadline - Date.now()) / 1000));
  el.textContent = `Следующая через ${String(Math.floor(s / 60)).padStart(2, '0')}:${String(s % 60).padStart(2, '0')}`;
}
function setStatus(d) {
  st.free = d.free_spins; st.max = d.free_spins_max ?? st.max; st.regen = d.regen_seconds ?? st.regen;
  st.deadline = st.free < st.max ? Date.now() + (d.next_free_in || 1) * 1000 : 0;
}
function tick() {   // локальный отсчёт: +1 бесплатная каждые regen секунд
  let changed = false;
  while (st.deadline && st.free < st.max && Date.now() >= st.deadline) { st.free++; st.deadline += st.regen * 1000; changed = true; }
  if (st.free >= st.max) st.deadline = 0;
  changed ? renderStats() : renderTimer();
}
async function loadStatus() {
  if (st.busy) return;
  try {
    const d = await api('/api/spin/status');
    setStatus(d); applySpin({ laurels: d.laurels }); renderStats();
  } catch (e) { if (!st.warned) { st.warned = true; toast(e.message); } }
}
const setBusy = (b) => { st.busy = b; ['#spin1', '#spin10', '#dd-btn'].forEach((s) => ($(s).disabled = b)); };

/* ---------- Анимация ---------- */
function idle() {
  $('#reel').className = 'reel idle';
  $('#track').style.cssText = '';
  $('#track').innerHTML = `<div class="row">${renderLargePlate(randomPlate(country))}</div>`;
  updatePlateSnow($('#track'));
  $('#res').innerHTML = '<div class="hint-c">Выбери страну и нажми «Крутить»</div>';
}
// Лента из случайных номеров; последний в ленте — РЕАЛЬНЫЙ результат. Быстрый старт, плавное торможение.
function playReel(final) {
  const track = $('#track'), n = 30;
  const rows = Array.from({ length: n }, () => renderLargePlate(randomPlate(final.country)));
  rows.push(renderLargePlate(final));
  track.style.transition = 'none'; track.style.transform = 'translateY(0)';
  track.innerHTML = rows.map((h) => `<div class="row">${h}</div>`).join('');
  updatePlateSnow(track);
  $('#reel').className = 'reel go';
  const rh = track.firstElementChild.offsetHeight;   // чтение размеров заодно сбрасывает стиль
  track.style.transition = 'transform 2.3s cubic-bezier(.08,.7,.12,1)';
  track.style.transform = `translateY(${-n * rh}px)`;
  return new Promise((res) => {
    let done = false, fallback = 0;
    const ticks = setInterval(() => sfx.play('spin_tick'), 180);
    const fin = () => { if (done) return; done = true; clearInterval(ticks); clearTimeout(fallback); track.removeEventListener('transitionend', fin); res(); };
    track.addEventListener('transitionend', fin);
    fallback = setTimeout(fin, 2700);   // страховка, если transitionend не придёт
  });
}

async function doSpin(count) {
  if (st.busy) return;
  setBusy(true);
  const lvl0 = state.profile?.level ?? 1;
  try {
    let r;
    try { r = await api('/api/spin', { method: 'POST', body: { country, count } }); }
    catch (e) { sfx.play('fail'); toast(e.message); haptic.err(); return; }   // текст берётся из поля error
    sfx.play('spin_start');
    setStatus(r); applySpin(r); renderStats();               // шапка, XP, уровень, баланс
    document.dispatchEvent(new CustomEvent('plates:changed'));   // склад обновится при открытии
    const best = r.results.reduce((a, b) => (rank(b.rarity) > rank(a.rarity) ? b : a));
    $('#res').innerHTML = '';
    await playReel(best);
    showResult(r.results, best);
    if (r.level > lvl0) setTimeout(() => toast(`Новый уровень: ${r.level} 🎉`), 900);
  } finally { setBusy(false); }
}

function showResult(results, best) {
  holdUntil = Date.now() + 4000;
  const rk = rank(best.rarity);
  sfx.play(`spin_result_${RARITY_ORDER.includes(best.rarity) ? best.rarity : 'common'}`);
  $('#reel').className = `reel ${rarityClass(best.rarity)} fx`;   // вспышка и свечение для epic и выше — в CSS
  rk >= 4 ? haptic.heavy() : rk >= 2 ? haptic.ok() : haptic.tap();
  if (results.length === 1) {
    $('#res').innerHTML = `<div class="res-sub">${badge(best.rarity, 'lg')}</div>
      <div class="res-sub">${flag(best.country)}${COUNTRIES[best.country].name}</div>`;
    return;
  }
  const sorted = [...results].sort((a, b) => rank(b.rarity) - rank(a.rarity));
  $('#res').innerHTML = `<div class="best">Лучший: ${badge(best.rarity)}<span>${esc(best.display)}</span></div>
    <div class="rgrid">${sorted.map((p, i) => `<div class="cell ${rarityClass(p.rarity)} ${rank(p.rarity) >= 2 ? 'hot' : ''}" style="animation-delay:${i * 60}ms">
      ${renderPlate(p, 'sm')}${badge(p.rarity)}</div>`).join('')}</div>`;
}
