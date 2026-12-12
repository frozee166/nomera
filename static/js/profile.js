/* Профиль: состояние, шапка, карточка во вкладке «Ещё», окно регистрации/редактирования */
import { $, api, esc, toast, haptic, soon, applyTheme, imgVer } from './api.js';
import { paintProfileCar } from './profile-car.js';

export const state = { profile: null, badge: {}, isAdmin: false, tradeCount: 0, place: null };   // badge: точки-индикаторы по разделам
const NICK_RE = /^[A-Za-z0-9_А-Яа-яЁё]{3,16}$/;

// 8 аватарок-пресетов (id совпадают с бэкендом)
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
/* Аватар по id. Есть в AVATARS — SVG (бесплатные пресеты); иначе — аватар-картинка шага 22
   (static/cosmetics/avatars): size 'l' — 512×512 (шапка профиля, «Мой профиль»), иначе _s 160×160
   (списки, шапка приложения, «Оформление»). Круглая маска — общее правило .ava-img в style.css.
   Битая картинка заменяется SVG «car» (обработчик ниже), рамка места остаётся того же размера. */
const IMG_AVA = /^[a-z0-9_]{1,32}$/;
const avaVer = new Map();   // id → params.v из каталога (GET /api/cosmetics, looks.js)
export function setAvatarVersions(items) {
  for (const it of items || []) if (it.type === 'avatar' && it.params?.v != null) avaVer.set(it.id, it.params.v);
}
const carSvg = () => `<svg viewBox="0 0 48 48">${AVATARS.car}</svg>`;
export const avatarSvg = (id, size) => {
  if (AVATARS[id] || typeof id !== 'string' || !IMG_AVA.test(id)) return `<svg viewBox="0 0 48 48">${AVATARS[id] || AVATARS.car}</svg>`;
  const big = size === 'l';
  return `<img class="ava-img" src="/static/cosmetics/avatars/${id}${big ? '' : '_s'}.webp${imgVer(avaVer.get(id))}" alt="" decoding="async"${big ? '' : ' loading="lazy"'} draggable="false">`;
};
document.addEventListener('error', (e) => {
  if (e.target instanceof HTMLImageElement && e.target.classList.contains('ava-img')) e.target.outerHTML = carSvg();
}, true);
const iconSvg = (id) => `<svg viewBox="0 0 24 24" aria-hidden="true"><use href="#i-${id}"></use></svg>`;

const GAME_SECTIONS = [
  ['bonuses', 'Бонусы', 'bonus'], ['duels', 'Дуэли', 'duel'], ['workshop', 'Мастерская', 'workshop'],
  ['upgrader', 'Апгрейдер', 'upgrader'], ['odds', 'Типы и шансы', 'odds'], ['top', 'Топ', 'top'],
  ['friends', 'Друзья', 'friends'],
];
const COLLECTION_SECTIONS = [
  ['garage', 'Мой гараж', 'garage'], ['carshop', 'Магазин авто', 'car'],
  ['trades', 'Обмены', 'trades'], ['dm', 'Сообщения', 'chat'], ['chat', 'Чат', 'chats'], ['search', 'Поиск', 'search'], ['looks', 'Оформление', 'palette'],
];
const SOON_SECTIONS = [
  ['shop', 'Магазин', 'shop'], ['vip', 'VIP', 'crown'],
];
const ADMIN_SECTION = ['admin', 'Админ', 'admin'];   // в DOM только у админа (state.isAdmin)
// Работающие разделы (остальные пока серые заглушки «Скоро»)
const LIVE = { bonuses: 'Задания и награды', duels: 'Заезд на 402 метра', friends: 'Бонусы за друзей', search: 'Найти номер в игре', workshop: 'Крафт номеров', upgrader: 'Рискните ради редкости', odds: 'Форматы и редкости', top: 'Лучшие коллекционеры', garage: 'Ваши машины и номера', carshop: 'Коллекция легенд', trades: 'Предложения игроков', dm: 'Личная переписка', chat: 'Общий чат клуба', looks: 'Аватар, тема и тег', admin: 'Только для тестов' };

export function setProfile(p) { state.profile = p; renderHeader(); renderMore(); }

/* Аватар для показа (шаг 20): из вида игрока look, иначе старое поле avatar */
const myAvatar = (p) => p.look?.avatar ?? p.avatar;

/* Ответ косметики (GET/POST /api/cosmetics…): вид и баланс в профиль — шапка (#hdr-ava, лавры),
   карточка «Мой профиль» и тема документа обновятся через setProfile */
export function applyLook(r) {
  if (!state.profile || !r?.look) return;
  setProfile({ ...state.profile, avatar: r.look.avatar, look: r.look, ...(r.laurels !== undefined ? { laurels: r.laurels } : {}) });
}

// Админ определяется сервером (GET /api/admin/me); карточка «Админ» появляется только после этого
export function setAdmin(on) { state.isAdmin = !!on; renderMore(); }

// Золотая точка на карточке раздела и на кнопке «Ещё» (если хоть где-то есть что забрать)
export function setBadge(key, on) {
  state.badge[key] = !!on;
  document.querySelector(`#more-home [data-sec="${key}"]`)?.classList.toggle('has-dot', !!on);
  document.querySelector('#nav [data-tab="more"]')?.classList.toggle('has-dot', Object.values(state.badge).some(Boolean));
}

export function setTradeCount(value) {
  const n = Math.max(0, Number(value) || 0);
  state.tradeCount = n;
  setBadge('trades', n > 0);
  const count = n > 99 ? '99+' : String(n);
  const tile = document.querySelector('#more-home [data-sec="trades"]');
  const nav = document.querySelector('#nav [data-tab="more"]');
  for (const el of [tile, nav]) {
    if (!el) continue;
    el.classList.toggle('has-count', n > 0);
    if (n > 0) el.dataset.count = count; else delete el.dataset.count;
  }
}

/* Непрочитанные личные сообщения (шаг 21): число на плитке «Сообщения» и точка на «Ещё»; значок в шапке — dm.js */
export function setDmCount(value) {
  const n = Math.max(0, Number(value) || 0);
  state.dmCount = n;
  setBadge('dm', n > 0);
  const tile = document.querySelector('#more-home [data-sec="dm"]');
  if (!tile) return;
  tile.classList.toggle('has-count', n > 0);
  if (n > 0) tile.dataset.count = n > 99 ? '99+' : String(n); else delete tile.dataset.count;
}

// Обновить профиль данными из ответа API (лавры, XP, уровень, победы/поражения в дуэлях), остальное не трогаем
export function applySpin(r) {
  if (!state.profile) return;
  const patch = {};
  ['laurels', 'xp', 'level', 'xp_into_level', 'xp_for_next', 'duel_wins', 'duel_losses', 'score', 'plates_count'].forEach((k) => { if (r[k] !== undefined) patch[k] = r[k]; });
  setProfile({ ...state.profile, ...patch });
}

function renderHeader() {
  const p = state.profile; if (!p) return;
  $('#laurels').textContent = p.laurels;
  $('#hdr-ava').innerHTML = avatarSvg(myAvatar(p));
  applyTheme(document.documentElement, p.look);   // data-theme корня; картинка темы — только шапка профиля и мягкий фон (шаг 22)
  $('#snow-btn').setAttribute('aria-pressed', $('#snow-btn').classList.contains('on'));
}

// «Место N · M номеров» на карточке «Мой профиль» (место приходит из GET /api/top/me в profile-car.js)
const platesWord = (n) => { const a = n % 100, b = n % 10; return a > 10 && a < 20 ? 'номеров' : b === 1 ? 'номер' : b >= 2 && b <= 4 ? 'номера' : 'номеров'; };
function myMeta(p) {
  const n = Number(p.plates_count) || 0;
  return [state.place != null ? `Место ${Number(state.place).toLocaleString('ru-RU')}` : '', `${n.toLocaleString('ru-RU')} ${platesWord(n)}`]
    .filter(Boolean).join(' · ');
}
export function setMyPlace(place) {
  state.place = place ?? null;
  const el = document.querySelector('#more-home .my-prof-meta');
  if (el && state.profile) el.textContent = myMeta(state.profile);
}

function renderMore() {
  const p = state.profile; if (!p) return;
  const need = p.xp_for_next || 100, into = p.xp_into_level ?? 0;
  const gameSections = state.isAdmin ? [...GAME_SECTIONS, ADMIN_SECTION] : GAME_SECTIONS;
  const groups = [['Игра', gameSections], ['Коллекция', COLLECTION_SECTIONS], ['Скоро', SOON_SECTIONS]];
  const renderTile = ([id, n, icon]) => `<button class="tile ${LIVE[id] ? '' : 'soon'} ${state.badge[id] ? 'has-dot' : ''} ${id === 'trades' && state.tradeCount ? 'has-count' : ''}" data-sec="${id}" ${id === 'trades' && state.tradeCount ? `data-count="${state.tradeCount > 99 ? '99+' : state.tradeCount}"` : ''}><span class="e">${iconSvg(icon)}</span><b>${n}</b><small>${LIVE[id] || 'Скоро'}</small><span class="tile-next">${iconSvg('next')}</span></button>`;
  $('#more-home').innerHTML = `<h1 class="h1">Все разделы</h1>
    <p class="more-intro">Всё для игры и вашей коллекции — в одном месте.</p>
    <div class="card profile my-prof" data-my-profile role="button" tabindex="0" aria-label="Мой профиль">
      <div class="big">${avatarSvg(myAvatar(p), 'l')}</div>
      <div class="pinfo"><div class="pname">${esc(p.nickname)}</div>
        <div class="profile-caption">Мой профиль <span class="my-prof-go">${iconSvg('next')}</span></div>
        <div class="plvl">Уровень ${p.level} · ${into} / ${need} XP</div>
        <div class="xp"><i style="width:${Math.min(100, (into / need) * 100)}%"></i></div>
        <div class="my-prof-meta">${myMeta(p)}</div></div>
      <button class="edit" id="btn-edit" title="Изменить ник и аватар" aria-label="Изменить ник и аватар">${iconSvg('edit')}</button>
    </div>
    <div class="dl-prof">
      <div class="st"><b>${esc(p.duel_wins ?? 0)}</b><small>Победы в дуэлях</small></div>
      <div class="st"><b>${esc(p.duel_losses ?? 0)}</b><small>Поражения</small></div>
    </div>
    <div id="more-car"></div>
    ${groups.map(([title, items]) => `<section class="more-group"><h2 class="more-title">${title}</h2><div class="grid">${items.map(renderTile).join('')}</div></section>`).join('')}`;
  if (state.tradeCount) setTradeCount(state.tradeCount);
  if (state.dmCount) setDmCount(state.dmCount);
  paintProfileCar();
}

/* ---------- Окно регистрации / редактирования ---------- */
let mode = 'register', picked = 'car', onSaved = null;

function renderPicker() {
  $('#avatars').innerHTML = Object.keys(AVATARS).map((id) =>
    `<button type="button" data-id="${id}" class="${id === picked ? 'sel' : ''}">${avatarSvg(id)}</button>`).join('');
}

export function openSheet(m, hint, cb) {
  mode = m; onSaved = cb || null;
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
    const url = mode === 'register' ? '/api/register' : '/api/profile';
    const res = await api(url, { method: 'POST', body: { nickname, avatar: picked } });
    setProfile(res.profile);
    $('#sheet').classList.remove('show');
    toast(mode === 'register' ? 'Добро пожаловать в NOMER CLUB!' : 'Профиль обновлён');
    haptic.ok();
    onSaved?.();
  } catch (e) { err.textContent = e.message; haptic.err(); }
  finally { btn.disabled = false; }
}

export function initProfile() {
  // Вкладка «Ещё»: главный экран + контейнер для вложенных экранов (Бонусы, Друзья, Мастерская, Апгрейдер, Типы и шансы)
  $('#tab-more').innerHTML = '<div id="more-home"></div><div id="more-sub" hidden></div>';
  $('#more-home').onclick = (e) => {
    if (e.target.closest('#btn-edit')) return openSheet('edit');
    if (e.target.closest('[data-my-profile]')) return document.dispatchEvent(new CustomEvent('myprofile'));
    const t = e.target.closest('.tile'); if (!t) return;
    if (t.dataset.sec === 'search') return document.dispatchEvent(new CustomEvent('lookup'));   // окно поиска владельца
    LIVE[t.dataset.sec] ? document.dispatchEvent(new CustomEvent('screen', { detail: t.dataset.sec })) : soon();
  };
  $('#more-home').onkeydown = (e) => {
    if ((e.key === 'Enter' || e.key === ' ') && e.target.matches?.('[data-my-profile]')) { e.preventDefault(); document.dispatchEvent(new CustomEvent('myprofile')); }
  };
  $('#avatars').onclick = (e) => { const b = e.target.closest('button'); if (b) { picked = b.dataset.id; renderPicker(); } };
  $('#save').onclick = saveSheet;
  $('#cancel').onclick = () => $('#sheet').classList.remove('show');
}
