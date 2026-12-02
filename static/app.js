/* NOMER CLUB — фронтенд (шаг 1): авторизация, профиль, навигация, гирлянда, снег */
(() => {
'use strict';
const tg = window.Telegram?.WebApp;
const $ = (s) => document.querySelector(s);
// Экранирование: ник приходит от пользователя, в HTML вставляем только так
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const NICK_RE = /^[A-Za-z0-9_А-Яа-яЁё]{3,16}$/;

/* ---------- 8 аватарок-пресетов (id совпадают с бэкендом) ---------- */
const AVATARS = {
  car: '<path d="M6 30l3-9c1-3 3-4 6-4h18c3 0 5 1 6 4l3 9v6H6z"/><circle cx="15" cy="36" r="3.5"/><circle cx="33" cy="36" r="3.5"/><path d="M12 22h24"/>',
  gentleman: '<circle cx="24" cy="15" r="7"/><path d="M8 43c0-9 7-14 16-14s16 5 16 14z"/><path d="M24 29l-3 5 3 9 3-9z"/>',
  helmet: '<path d="M8 28a16 16 0 0132 0v6H8z"/><path d="M8 28h32M24 12v16M14 34v4h20v-4"/>',
  crown: '<path d="M8 36L6 18l10 8 8-12 8 12 10-8-2 18z"/><path d="M8 41h32"/>',
  plate: '<rect x="5" y="14" width="38" height="20" rx="4"/><text x="24" y="28.5" text-anchor="middle" font-size="10" font-weight="800" fill="currentColor" stroke="none" font-family="Manrope,sans-serif">A777</text>',
  key: '<circle cx="16" cy="24" r="8"/><path d="M24 24h18M36 24v7M42 24v5"/>',
  wheel: '<circle cx="24" cy="24" r="16"/><circle cx="24" cy="24" r="4"/><path d="M24 8v12M24 28v12M8 24h12M28 24h12"/>',
  trophy: '<path d="M14 8h20v12a10 10 0 01-20 0z"/><path d="M14 12H8v3a6 6 0 006 6M34 12h6v3a6 6 0 01-6 6M24 30v8M16 40h16"/>',
};
const avatarSvg = (id) => `<svg viewBox="0 0 48 48">${AVATARS[id] || AVATARS.car}</svg>`;

/* ---------- Вкладки ---------- */
const NAV_ICONS = {
  spin: '<path d="M21 12a9 9 0 11-3-6.7M21 4v5h-5"/>',
  stash: '<path d="M3 8l9-5 9 5v10l-9 4-9-4zM3 8l9 4 9-4M12 12v10"/>',
  market: '<path d="M3 12V4h8l10 10-8 8z"/><circle cx="7.5" cy="8.5" r="1.2"/>',
  top: '<path d="M5 21V11M12 21V4M19 21v-7"/>',
  more: '<rect x="4" y="4" width="6" height="6" rx="1.5"/><rect x="14" y="4" width="6" height="6" rx="1.5"/><rect x="4" y="14" width="6" height="6" rx="1.5"/><rect x="14" y="14" width="6" height="6" rx="1.5"/>',
};
const TABS = [
  ['spin', 'Крутить', '🎰'], ['stash', 'Склад', '🗄️'], ['market', 'Рынок', '🏷️'], ['top', 'Топ', '🏆'], ['more', 'Ещё'],
];
const SECTIONS = [
  ['Бонусы', '🎁'], ['Дуэли', '⚔️'], ['Мастерская', '🛠️'], ['Апгрейдер', '⬆️'], ['Типы и шансы', '🎯'], ['Мой гараж', '🚗'],
  ['Поиск', '🔍'], ['Магазин', '🛒'], ['Магазин авто', '🏎️'], ['Чат', '💬'], ['VIP', '👑'], ['Друзья', '🤝'],
];
const state = { profile: null, tab: 'spin' };

/* ---------- Тост ---------- */
let toastTimer;
function toast(text) {
  const t = $('#toast');
  t.textContent = text;
  t.classList.add('show');
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => t.classList.remove('show'), 2200);
}
const soon = () => { tg?.HapticFeedback?.impactOccurred?.('light'); toast('Скоро ✨'); };

/* ---------- API ---------- */
async function api(path, opts = {}) {
  let r;
  try {
    r = await fetch(path, {
      method: opts.method || 'GET',
      headers: { 'Authorization': 'tma ' + tg.initData, 'Content-Type': 'application/json' },
      body: opts.body ? JSON.stringify(opts.body) : undefined,
    });
  } catch {
    throw new Error('Нет связи с сервером. Проверьте интернет.');
  }
  let data = {};
  try { data = await r.json(); } catch { /* не JSON */ }
  if (!r.ok) throw new Error(data.error || `Ошибка сервера (${r.status})`);
  return data;
}

/* ---------- Гирлянда ---------- */
function buildGarland() {
  const W = 430, N = 8, seg = W / N;
  const colors = ['#e8c07a', '#ffd98f', '#c9a45c'];
  let wire = 'M0 6', bulbs = '';
  for (let i = 0; i < N; i++) {
    const x0 = i * seg;
    wire += ` Q${x0 + seg / 2} 26 ${x0 + seg} 6`;
    [0.25, 0.75].forEach((t, j) => {
      // Точка на квадратичной кривой (y: 6 → 26 → 6)
      const x = x0 + seg * t, y = 2 * t * (1 - t) * 26 + (t * t + (1 - t) * (1 - t)) * 6;
      const k = i * 2 + j;
      bulbs += `<rect class="cap" x="${x - 2}" y="${y}" width="4" height="4" rx="1"/>` +
        `<circle class="bulb" cx="${x}" cy="${y + 8}" r="4.5" fill="${colors[k % 3]}" style="animation-delay:${((k * 0.37) % 2.4).toFixed(2)}s"/>`;
    });
  }
  $('#garland').innerHTML = `<path class="wire" d="${wire}"/>${bulbs}`;
}

/* ---------- Снег (canvas) ---------- */
const cv = $('#snow'), cx = cv.getContext('2d');
let flakes = [], raf = 0, snowOn = localStorage.getItem('snow') !== 'off';
function resizeSnow() { cv.width = innerWidth; cv.height = innerHeight; }
function initFlakes() {
  flakes = Array.from({ length: 60 }, () => ({
    x: Math.random() * cv.width, y: Math.random() * cv.height,
    r: 1 + Math.random() * 2.4, s: 0.4 + Math.random() * 0.9, d: Math.random() * Math.PI * 2,
  }));
}
function drawSnow() {
  cx.clearRect(0, 0, cv.width, cv.height);
  cx.fillStyle = 'rgba(255,255,255,.8)';
  for (const f of flakes) {
    f.y += f.s; f.d += 0.012; f.x += Math.sin(f.d) * 0.4;   // лёгкий дрейф
    if (f.y > cv.height + 5) { f.y = -5; f.x = Math.random() * cv.width; }
    cx.beginPath(); cx.arc(f.x, f.y, f.r, 0, 7); cx.fill();
  }
  raf = requestAnimationFrame(drawSnow);
}
function setSnow(on) {
  snowOn = on;
  localStorage.setItem('snow', on ? 'on' : 'off');
  $('#btn-snow').classList.toggle('on', on);
  $('#btn-snow').classList.toggle('off', !on);
  cancelAnimationFrame(raf);
  if (on) drawSnow(); else cx.clearRect(0, 0, cv.width, cv.height);
}

/* ---------- Отрисовка ---------- */
function renderNav() {
  $('#nav').innerHTML = TABS.map(([id, name]) =>
    `<button data-tab="${id}"><svg viewBox="0 0 24 24">${NAV_ICONS[id]}</svg>${name}</button>`).join('');
  $('#nav').onclick = (e) => { const b = e.target.closest('button'); if (b) go(b.dataset.tab); };
}
function renderStubs() {
  TABS.slice(0, 4).forEach(([id, name, ico]) => {
    $('#tab-' + id).innerHTML = `<h1 class="h1">${name}</h1><div class="card stub"><div class="ico">${ico}</div><b>Скоро</b><span>Этот раздел уже в разработке</span></div>`;
  });
}
function renderMore() {
  const p = state.profile;
  $('#tab-more').innerHTML = `<h1 class="h1">Все разделы</h1>
    <div class="card profile">
      <div class="big">${avatarSvg(p.avatar)}</div>
      <div class="pinfo"><div class="pname">${esc(p.nickname)}</div>
        <div class="plvl">Уровень ${p.level} · ${p.xp} XP</div>
        <div class="xp"><i style="width:${Math.min(100, p.xp % 100)}%"></i></div></div>
      <button class="edit" id="btn-edit" title="Редактировать"><svg viewBox="0 0 24 24"><path d="M4 20h4L19 9l-4-4L4 16zM13 7l4 4"/></svg></button>
    </div>
    <div class="grid">${SECTIONS.map(([n, e]) => `<button class="tile" data-soon><span class="e">${e}</span><b>${n}</b><small>Скоро</small></button>`).join('')}</div>`;
  $('#btn-edit').onclick = () => openSheet('edit');
  document.querySelectorAll('[data-soon]').forEach((b) => (b.onclick = soon));
}
function renderHeader() {
  const p = state.profile;
  $('#laurels').textContent = p.laurels;
  $('#hdr-ava').innerHTML = avatarSvg(p.avatar);
}
function go(tab) {
  state.tab = tab;
  document.querySelectorAll('.tab').forEach((s) => s.classList.toggle('active', s.id === 'tab-' + tab));
  document.querySelectorAll('#nav button').forEach((b) => b.classList.toggle('on', b.dataset.tab === tab));
  scrollTo({ top: 0 });
  tg?.HapticFeedback?.selectionChanged?.();
}

/* ---------- Регистрация / редактирование ---------- */
let mode = 'register', picked = 'car';
function renderPicker() {
  $('#avatars').innerHTML = Object.keys(AVATARS).map((id) =>
    `<button type="button" data-id="${id}" class="${id === picked ? 'sel' : ''}">${avatarSvg(id)}</button>`).join('');
}
function openSheet(m, hint) {
  mode = m;
  const p = state.profile;
  $('#sheet-title').textContent = m === 'register' ? 'Создайте профиль' : 'Редактирование';
  $('#nick').value = p ? p.nickname : (hint && NICK_RE.test(hint) ? hint : '');
  picked = p ? p.avatar : 'car';
  $('#cancel').hidden = m === 'register';
  $('#form-error').textContent = '';
  renderPicker();
  $('#sheet').classList.add('show');
}
async function saveSheet() {
  const nickname = $('#nick').value.trim(), err = $('#form-error');
  if (!NICK_RE.test(nickname)) { err.textContent = 'Ник: 3–16 символов, только буквы, цифры и _.'; return; }
  const btn = $('#save'); btn.disabled = true; err.textContent = '';
  try {
    const res = mode === 'register'
      ? await api('/api/register', { method: 'POST', body: { nickname, avatar: picked } })
      : await api('/api/profile', { method: 'POST', body: { nickname, avatar: picked } });
    state.profile = res.profile;
    $('#sheet').classList.remove('show');
    start();
    toast(mode === 'register' ? 'Добро пожаловать в NOMER CLUB!' : 'Профиль обновлён');
    tg?.HapticFeedback?.notificationOccurred?.('success');
  } catch (e) {
    err.textContent = e.message;
    tg?.HapticFeedback?.notificationOccurred?.('error');
  } finally { btn.disabled = false; }
}

/* ---------- Старт ---------- */
function start() {
  renderHeader(); renderMore();
  if (!$('#nav').children.length) { renderNav(); renderStubs(); go('spin'); }
  ['#top', '#view', '#nav'].forEach((s) => ($(s).hidden = false));
}
function showError(text) {
  const f = $('#fatal'); f.classList.remove('gone'); f.classList.add('err');
  $('#fatal-text').textContent = text; $('#retry').hidden = false;
}
async function load() {
  const f = $('#fatal'); f.classList.remove('gone', 'err');
  $('#fatal-text').textContent = 'Загрузка…'; $('#retry').hidden = true;
  if (!tg || !tg.initData) { showError('Откройте приложение через Telegram-бота.'); return; }
  try {
    const me = await api('/api/me');
    f.classList.add('gone');
    if (me.needs_registration) openSheet('register', me.telegram?.username);
    else { state.profile = me.profile; start(); }
  } catch (e) {
    // На бесплатном Render первый запрос после сна может быть долгим
    showError(e.message);
  }
}

function init() {
  buildGarland();
  resizeSnow(); initFlakes(); setSnow(snowOn);
  addEventListener('resize', () => { resizeSnow(); initFlakes(); });

  if (tg) {
    tg.ready(); tg.expand();
    try { tg.setHeaderColor('#121212'); tg.setBackgroundColor('#121212'); } catch {}
    const safe = () => {  // safe-area Telegram (шапка Telegram в полноэкранном режиме)
      const s = tg.safeAreaInset || {}, c = tg.contentSafeAreaInset || {}, r = document.documentElement.style;
      r.setProperty('--sa-top', ((s.top || 0) + (c.top || 0)) + 'px');
      r.setProperty('--sa-bot', (s.bottom || 0) + 'px');
    };
    safe();
    ['safeAreaChanged', 'contentSafeAreaChanged', 'fullscreenChanged'].forEach((ev) => tg.onEvent?.(ev, safe));
  }

  $('#btn-snow').onclick = () => setSnow(!snowOn);
  $('#btn-chat').onclick = soon;
  $('#btn-shop').onclick = soon;
  $('#hdr-ava').onclick = () => go('more');
  $('#btn-fs').onclick = () => {
    try {
      if (tg?.isVersionAtLeast?.('8.0')) tg.isFullscreen ? tg.exitFullscreen() : tg.requestFullscreen();
      else tg?.expand();
    } catch { tg?.expand(); }
  };
  $('#avatars').onclick = (e) => {
    const b = e.target.closest('button'); if (!b) return;
    picked = b.dataset.id; renderPicker();
  };
  $('#save').onclick = saveSheet;
  $('#cancel').onclick = () => $('#sheet').classList.remove('show');
  $('#retry').onclick = load;
  load();
}
init();
})();
