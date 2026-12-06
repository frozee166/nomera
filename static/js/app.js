/* Точка входа: Telegram, гирлянда, снег, вкладки, загрузка профиля */
import { $, tg, api, soon } from './api.js';
import { initProfile, setProfile, openSheet } from './profile.js';
import { mountSpin, showSpin } from './spin.js';
import { mountInventory, showInventory } from './inventory.js';
import { openBonuses, closeBonuses, initBonusBadge } from './bonuses.js';
import { openFriends } from './friends.js';
import { initSnowflake } from './snowflake.js';
import { mountMarket, showMarket } from './market.js';
import { openSell } from './market-sell.js';
import { openLookup } from './lookup.js';
import { mountTop, showTop } from './top.js';
import { openWorkshop, closeWorkshop } from './workshop.js';
import { openUpgrader, closeUpgrader } from './upgrader.js';
import { openOdds, closeOdds } from './odds.js';
import { closePlatePicker, isPlatePickerOpen } from './plate-picker.js';
import { openCarShop, closeCarShop } from './cars-shop.js';
import { openGarage, closeGarage } from './garage.js';
import { openDuels, closeDuels } from './duels.js';
import { openAdmin, closeAdmin, initAdmin } from './admin.js';
import { openTrades, closeTrades, initTradeBadge, refreshTradeSummary } from './trades.js';
import { hasModals, closeTopModal } from './car-view.js';   // общий выбор номеров (его импортируют workshop.js и upgrader.js)

// ВАЖНО: адрес запроса профиля. Должен совпадать с тем, что уже есть на бэкенде (см. «Проверь» в ответе).
const ME_URL = '/api/me';

/* ---------- Telegram и safe-area ---------- */
function applyInsets() {
  const a = tg.safeAreaInset || {}, c = tg.contentSafeAreaInset || {};
  const root = document.documentElement.style;
  root.setProperty('--sa-top', `${(a.top || 0) + (c.top || 0)}px`);
  root.setProperty('--sa-bot', `${a.bottom || 0}px`);
}
function initTelegram() {
  if (!tg || !tg.initData) throw new Error('Откройте приложение через Telegram-бота.');
  tg.ready();
  tg.expand();
  try { tg.setHeaderColor?.('#141814'); tg.setBackgroundColor?.('#141814'); } catch { /* старый клиент */ }
  applyInsets();
  tg.onEvent?.('safeAreaChanged', applyInsets);
  tg.onEvent?.('contentSafeAreaChanged', applyInsets);
}

/* ---------- Гирлянда: провод с провисаниями, лампочки мерцают с разной задержкой ---------- */
function buildGarland() {
  const svg = $('#garland'), W = Math.max(320, innerWidth), H = 34, step = 52, n = Math.ceil(W / step);
  let wire = 'M0 3', bulbs = '';
  for (let i = 0; i < n; i++) {
    const x0 = i * step, mx = x0 + step / 2;
    wire += ` Q${mx} 19 ${x0 + step} 3`;                  // провисание: в середине дуги y = 11
    const delay = ((i * 0.37) % 2.4).toFixed(2), dur = (2 + (i % 3) * 0.5).toFixed(1);
    bulbs += `<rect class="cap" x="${mx - 2}" y="10.5" width="4" height="3.5" rx="1"/>
      <ellipse class="bulb" cx="${mx}" cy="18.5" rx="3.6" ry="4.6" style="animation-delay:${delay}s;animation-duration:${dur}s"/>`;
  }
  svg.setAttribute('viewBox', `0 0 ${W} ${H}`);
  svg.innerHTML = `<path class="wire" d="${wire}"/>${bulbs}`;
}

/* ---------- Снег: canvas на весь экран, ~60 снежинок с лёгким дрейфом ---------- */
function initSnow() {
  const cv = $('#snow'), ctx = cv.getContext('2d'), btn = $('#snow-btn'), N = 60;
  const motionAllowed = !matchMedia('(prefers-reduced-motion: reduce)').matches;
  let W = 0, H = 0, flakes = [], raf = 0, on = localStorage.getItem('snow') !== '0';
  const mk = (anywhere) => ({
    x: Math.random() * W, y: anywhere ? Math.random() * H : -8,
    r: 1 + Math.random() * 2.4, vy: 0.35 + Math.random() * 0.9,
    ph: Math.random() * 6.28, sw: 0.25 + Math.random() * 0.7, a: 0.45 + Math.random() * 0.5,
  });
  function resize() {
    const dpr = Math.min(devicePixelRatio || 1, 2);
    W = innerWidth; H = innerHeight;
    cv.width = W * dpr; cv.height = H * dpr;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  }
  function frame() {
    ctx.clearRect(0, 0, W, H);
    for (const f of flakes) {
      f.ph += 0.015; f.y += f.vy; f.x += Math.sin(f.ph) * f.sw + 0.12;   // лёгкий снос ветром
      if (f.y > H + 6) Object.assign(f, mk(false));
      if (f.x > W + 6) f.x = -6;
      ctx.beginPath(); ctx.arc(f.x, f.y, f.r, 0, 6.283);
      ctx.fillStyle = `rgba(255,255,255,${f.a})`; ctx.fill();
    }
    raf = requestAnimationFrame(frame);
  }
  const start = () => { if (motionAllowed && on && !raf) raf = requestAnimationFrame(frame); };
  const stop = () => { cancelAnimationFrame(raf); raf = 0; ctx.clearRect(0, 0, W, H); };
  const paint = () => {
    btn.classList.toggle('on', on); btn.classList.toggle('off', !on);
    btn.setAttribute('aria-pressed', String(on));
  };

  resize();
  flakes = Array.from({ length: N }, () => mk(true));
  addEventListener('resize', resize);
  document.addEventListener('visibilitychange', () => { if (document.hidden) { cancelAnimationFrame(raf); raf = 0; } else if (on) start(); });
  btn.onclick = () => {
    on = !on; localStorage.setItem('snow', on ? '1' : '0'); paint();
    on ? start() : stop();
    tg?.HapticFeedback?.selectionChanged?.();
  };
  paint();
  if (on) start();
}

/* ---------- Вкладки ---------- */
const HOOKS = { spin: showSpin, stash: showInventory, market: showMarket, top: showTop };   // вызываются при открытии вкладки
let cur = 'spin';
function showTab(name, silent = false) {
  if (!$('#tab-' + name)) return;
  if (cur === 'more' && name !== 'more') closeScreen();   // уходим из «Ещё»: закрываем вложенный экран
  document.querySelectorAll('.tab').forEach((t) => t.classList.toggle('active', t.id === 'tab-' + name));
  document.querySelectorAll('#nav button').forEach((b) => b.classList.toggle('on', b.dataset.tab === name));
  if (name !== cur) window.scrollTo(0, 0);
  const changed = name !== cur;
  cur = name;
  if (!silent && (changed || name === 'spin')) HOOKS[name]?.();
  if (!silent && name === 'more') refreshTradeSummary();
  if (!silent && changed) tg?.HapticFeedback?.selectionChanged?.();
}

/* ---------- Экраны внутри «Ещё» (Бонусы, Друзья, Мастерская, Апгрейдер, Типы и шансы, Магазин авто, Гараж, Дуэли, Админ) с кнопкой «Назад».
   «Топ» — отдельная вкладка нижней навигации: плитка в «Ещё» просто переключает на неё. ---------- */
const SCREENS = { bonuses: { open: openBonuses, close: closeBonuses }, friends: { open: openFriends }, trades: { open: openTrades, close: closeTrades }, workshop: { open: openWorkshop, close: closeWorkshop }, upgrader: { open: openUpgrader, close: closeUpgrader }, odds: { open: openOdds, close: closeOdds },
  carshop: { open: openCarShop, close: closeCarShop }, garage: { open: openGarage, close: closeGarage }, duels: { open: openDuels, close: closeDuels },
  admin: { open: openAdmin, close: closeAdmin } };
let sub = null;
function openScreen(detail) {
  const name = typeof detail === 'string' ? detail : detail?.name;
  if (name === 'top') return showTab('top');   // плитка «Топ» в «Ещё»
  const s = SCREENS[name]; if (!s) return;
  if (sub) closeScreen();
  showTab('more', true);
  sub = name;
  $('#more-home').hidden = true;
  const box = $('#more-sub'); box.hidden = false;
  box.innerHTML = '<div class="subbar"><button class="back" id="sub-back"><svg viewBox="0 0 24 24"><path d="M15 5l-7 7 7 7"/></svg>Назад</button></div><div id="sub-body"></div>';
  $('#sub-back').onclick = closeScreen;
  window.scrollTo(0, 0);
  tg?.BackButton?.show?.();   // системная кнопка «Назад» Telegram
  s.open($('#sub-body'), typeof detail === 'object' ? detail : null);
}
function closeScreen() {
  if (!sub) return;
  closePlatePicker(false);   // окно выбора номеров не должно пережить свой экран
  SCREENS[sub].close?.();
  sub = null;
  const box = $('#more-sub'); box.hidden = true; box.innerHTML = '';
  $('#more-home').hidden = false;
  tg?.BackButton?.hide?.();
}

/* ---------- Запуск ---------- */
let started = false;
function start() {
  if (started) return;
  started = true;
  mountSpin();         // сам запрашивает /api/spin/status
  mountInventory();    // список грузится при первом открытии вкладки
  mountMarket();       // лента рынка грузится при первом открытии вкладки
  mountTop();          // топ грузится при каждом открытии вкладки (кэш 30 с)
  showTab('spin', true);
  initBonusBadge();    // золотая точка на «Ещё», если есть что забрать
  initSnowflake();     // золотая снежинка
  initAdmin();         // один запрос GET /api/admin/me; не админ (404) — молча игнорируем
  initTradeBadge();
}

async function loadProfile() {
  const d = await api(ME_URL);
  return d.profile ?? (d.nickname ? d : null);   // null — пользователь ещё не зарегистрирован
}

async function boot() {
  const fatal = $('#fatal'), text = $('#fatal-text'), retry = $('#fatal-retry');
  fatal.className = 'fatal'; text.textContent = 'Загрузка…'; retry.hidden = true;
  try {
    initTelegram();
    const profile = await loadProfile();
    fatal.classList.add('gone');
    if (profile) { setProfile(profile); start(); }
    else openSheet('register', tg.initDataUnsafe?.user?.username, start);
  } catch (e) {
    fatal.className = 'fatal err';
    text.textContent = e.message;
    retry.hidden = false;
  }
}

buildGarland();
let rz; addEventListener('resize', () => { clearTimeout(rz); rz = setTimeout(buildGarland, 200); });
initSnow();
initProfile();
$('#nav').onclick = (e) => {
  const b = e.target.closest('button[data-tab]'); if (!b) return;
  if (b.dataset.tab === 'more' && cur === 'more' && sub) closeScreen();   // повторное нажатие на «Ещё» = к списку разделов
  else showTab(b.dataset.tab);
};
document.addEventListener('screen', (e) => openScreen(e.detail));   // из сетки «Все разделы»
// Системная «Назад»: сначала закрываем окно выбора номеров (без изменений), затем окна машин, иначе выходим из экрана
tg?.BackButton?.onClick?.(() => (isPlatePickerOpen() ? closePlatePicker(false) : hasModals() ? closeTopModal() : closeScreen()));

// Эффект нажатия: короткая «пружинка» на любой активной кнопке (стили .tap в style.css)
document.addEventListener('pointerdown', (e) => {
  const b = e.target.closest('button');
  if (!b || b.disabled || b.classList.contains('gsnow')) return;
  b.classList.remove('tap'); void b.offsetWidth; b.classList.add('tap');
  setTimeout(() => b.classList.remove('tap'), 260);
}, { passive: true });
document.addEventListener('sell', (e) => openSell(e.detail));   // окно продажи (со склада или с рынка)
document.addEventListener('lookup', () => openLookup());       // окно поиска владельца номера
document.addEventListener('nav', (e) => showTab(e.detail));   // переходы из модулей (например, «Крутить» на пустом складе)
$('#shop-btn').onclick = soon;
$('#messages-btn').onclick = soon;
$('#hdr-ava').onclick = () => showTab('more');
$('#fatal-retry').onclick = boot;
boot();
