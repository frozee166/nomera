/* Вкладка «Крутить»: выбор страны, бесплатный запас, анимация ленты, результат */
import { $, api, esc, toast, haptic } from './api.js';
import { COUNTRIES, badge, flag, rank, renderPlate, randomPlate } from './plate.js';
import { state, applySpin } from './profile.js';

const st = { free: 0, max: 10, regen: 360, deadline: 0, busy: false, warned: false };
let holdUntil = 0;
// Идёт прокрутка или только что показан результат (золотая снежинка в это время не появляется)
export const spinBusy = () => st.busy || Date.now() < holdUntil;
let country = localStorage.getItem('country');
if (!COUNTRIES[country]) country = 'RU';
const CHEV = '<svg class="ch" viewBox="0 0 24 24"><path d="M6 9l6 6 6-6"/></svg>';

export function mountSpin() {
  $('#tab-spin').innerHTML = `<h1 class="h1">Крутить</h1>
    <div class="card spin-top">
      <div class="dd" id="dd"><button class="dd-btn" id="dd-btn"></button><div class="dd-list" id="dd-list"></div></div>
      <div class="spin-stats">
        <div><small>Бесплатных прокруток:</small><b id="free-txt">0/10</b><span id="free-timer"></span></div>
        <div class="lau"><small>Лавры</small><b id="lau-txt">🌿 0</b></div>
      </div>
    </div>
    <div class="spin-btns"><button class="btn" id="spin1"></button><button class="btn ghost" id="spin10"></button></div>
    <div class="stage">
      <div class="reel" id="reel"><div class="track" id="track"></div><div class="flash"></div></div>
      <div class="res" id="res"></div>
    </div>`;
  renderDd(); renderStats(); idle();
  $('#dd-btn').onclick = () => $('#dd').classList.toggle('open');
  $('#dd-list').onclick = (e) => {
    const b = e.target.closest('button'); if (!b) return;
    country = b.dataset.c; localStorage.setItem('country', country);
    $('#dd').classList.remove('open'); renderDd(); haptic.sel();
    if (!st.busy) idle();
  };
  document.addEventListener('click', (e) => { if (!e.target.closest('#dd')) $('#dd').classList.remove('open'); });
  $('#spin1').onclick = () => doSpin(1);
  $('#spin10').onclick = () => doSpin(10);
  setInterval(tick, 1000);
  loadStatus();
}
export const showSpin = () => loadStatus();   // при возврате на вкладку сверяемся с сервером

/* ---------- Состояние и подписи ---------- */
function renderDd() {
  $('#dd-btn').innerHTML = `${flag(country)}<span>${COUNTRIES[country].name}</span>${CHEV}`;
  $('#dd-list').innerHTML = Object.entries(COUNTRIES).map(([c, v]) =>
    `<button data-c="${c}" class="${c === country ? 'sel' : ''}">${flag(c)}<span>${v.name}</span></button>`).join('');
}
// Что спишется: сначала бесплатные, остальное лаврами (как на сервере)
const cost = (n) => (st.free >= n ? 'бесплатно' : st.free === 0 ? `−${n} 🌿` : `${st.free} беспл. + ${n - st.free} 🌿`);
function renderStats() {
  $('#free-txt').textContent = `${st.free}/${st.max}`;
  $('#lau-txt').textContent = `🌿 ${state.profile?.laurels ?? 0}`;
  $('#spin1').innerHTML = `Крутить x1<small>${cost(1)}</small>`;
  $('#spin10').innerHTML = `Крутить x10<small>${cost(10)}</small>`;
  renderTimer();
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
  $('#track').innerHTML = `<div class="row">${renderPlate(randomPlate(country), 'lg')}</div>`;
  $('#res').innerHTML = '<div class="hint-c">Выбери страну и нажми «Крутить»</div>';
}
// Лента из случайных номеров; последний в ленте — РЕАЛЬНЫЙ результат. Быстрый старт, плавное торможение.
function playReel(final) {
  const track = $('#track'), n = 30;
  const rows = Array.from({ length: n }, () => renderPlate(randomPlate(final.country), 'lg'));
  rows.push(renderPlate(final, 'lg'));
  track.style.transition = 'none'; track.style.transform = 'translateY(0)';
  track.innerHTML = rows.map((h) => `<div class="row">${h}</div>`).join('');
  $('#reel').className = 'reel go';
  const rh = track.firstElementChild.offsetHeight;   // чтение размеров заодно сбрасывает стиль
  track.style.transition = 'transform 2.3s cubic-bezier(.08,.7,.12,1)';
  track.style.transform = `translateY(${-n * rh}px)`;
  return new Promise((res) => {
    let done = false;
    const fin = () => { if (done) return; done = true; track.removeEventListener('transitionend', fin); res(); };
    track.addEventListener('transitionend', fin);
    setTimeout(fin, 2700);   // страховка, если transitionend не придёт
  });
}

async function doSpin(count) {
  if (st.busy) return;
  setBusy(true);
  const lvl0 = state.profile?.level ?? 1;
  try {
    let r;
    try { r = await api('/api/spin', { method: 'POST', body: { country, count } }); }
    catch (e) { toast(e.message); haptic.err(); return; }   // текст берётся из поля error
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
  $('#reel').className = `reel r-${best.rarity} fx`;   // вспышка и свечение для epic и выше — в CSS
  rk >= 4 ? haptic.heavy() : rk >= 2 ? haptic.ok() : haptic.tap();
  if (results.length === 1) {
    $('#res').innerHTML = `<div class="res-sub">${badge(best.rarity, 'lg')}</div>
      <div class="res-sub">${flag(best.country)}${COUNTRIES[best.country].name}</div>`;
    return;
  }
  const sorted = [...results].sort((a, b) => rank(b.rarity) - rank(a.rarity));
  $('#res').innerHTML = `<div class="best">Лучший: ${badge(best.rarity)}<span>${esc(best.display)}</span></div>
    <div class="rgrid">${sorted.map((p, i) => `<div class="cell r-${p.rarity} ${rank(p.rarity) >= 2 ? 'hot' : ''}" style="animation-delay:${i * 60}ms">
      ${renderPlate(p, 'sm')}${badge(p.rarity)}</div>`).join('')}</div>`;
}
