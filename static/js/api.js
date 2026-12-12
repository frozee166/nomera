/* Общие утилиты и запросы к API (импортируются всеми модулями) */
export const tg = window.Telegram?.WebApp;
export const $ = (s, r = document) => r.querySelector(s);
// Экранирование: ники и номера вставляем в HTML только так
/* Ник-ссылка на профиль игрока (шаг 17): нажимается только сам ник, а не вся строка.
   Клик ловит общий обработчик в app.js (фаза захвата), поэтому строка под ником не срабатывает.
   Без id (бот, удалённый игрок) — просто текст. */
export const nickLink = (id, nick) => (id
  ? `<span class="nick-link" role="button" tabindex="0" data-player-id="${esc(id)}">${esc(nick)}</span>`
  : esc(nick));
/* Значок лавра (шаг 18Д): та же графика, что в шапке (#i-laurel в index.html). Размер — от размера
   текста (.lr в style.css), цвет золотой. Тост принимает его через toast(…, { html: true }) (шаг 19);
   эмодзи 🌿 остаётся только в простом тексте бота. */
export const laurel = (cls = '') => `<svg class="lr${cls ? ` ${cls}` : ''}" viewBox="0 0 24 24" aria-label="лавров" role="img"><use href="#i-laurel"/></svg>`;
export const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

/* Тег игрока рядом с ником (шаг 20). look — вид игрока из API (look или seller_look), тег — look.tag
   {id, title, rarity}. Плашка не переносится и не сжимается (.tag-chip: flex:none, nowrap): в узком месте
   обрезается ник рядом (у него min-width:0 и ellipsis). Без тега — пустая строка. */
const TAG_RARITIES = new Set(['common', 'rare', 'epic', 'legendary', 'mythic']);
export const tagChip = (look) => {
  const t = look?.tag;
  if (!t?.title) return '';
  const r = TAG_RARITIES.has(t.rarity) ? t.rarity : 'common';
  return `<span class="tag-chip r-${r}" title="${esc(t.title)}">${esc(t.title)}</span>`;
};

/* Тема игрока (шаг 20, заготовка): data-theme = id надетой темы или default; params.accent (#rgb/#rrggbb)
   — переменная --th-accent. Свой вид — на корне документа (applyTheme), чужой профиль — на .pp-hero
   (themeAttrs в разметке). Картинка темы (шаг 22) — themeImg ниже: баннер .pp-banner в шапке профиля. */
const HEX = /^#[0-9a-f]{3}(?:[0-9a-f]{3})?$/i;
const themeOf = (look) => {
  const th = look?.theme;
  const accent = th?.params?.accent;
  return { id: th?.id || 'default', accent: typeof accent === 'string' && HEX.test(accent) ? accent : null };
};
export function applyTheme(el, look) {
  if (!el) return;
  const t = themeOf(look);
  el.dataset.theme = t.id;
  if (t.accent) el.style.setProperty('--th-accent', t.accent); else el.style.removeProperty('--th-accent');
}
export const themeAttrs = (look) => {
  const t = themeOf(look);
  return `data-theme="${esc(t.id)}"${t.accent ? ` style="--th-accent:${t.accent}"` : ''}`;
};

/* Шаг 22: картинка темы. Путь строится по id (static/cosmetics/themes, README.txt там же):
   <id>.webp 1280×720 — шапка профиля и предпросмотр, <id>_thumb.webp 480×270 — карточка «Оформления».
   params.v (если есть) — версия для кеша. Нет темы — пустая строка (нынешний градиент). */
const verQ = (v) => (v != null && /^[\w.-]{1,16}$/.test(String(v)) ? `?v=${encodeURIComponent(v)}` : '');
export const themeImg = (theme, thumb = false) => (theme?.id
  ? `/static/cosmetics/themes/${encodeURIComponent(theme.id)}${thumb ? '_thumb' : ''}.webp${verQ(theme.params?.v)}` : '');
export const imgVer = verQ;

/* Свой мягкий фон (--th-img, класс th-soft в profile.css): только «Оформление» и экран своего профиля */
export function applySoftTheme(el, look) {
  if (!el) return;
  const src = themeImg(look?.theme);
  el.classList.toggle('th-soft', !!src);
  if (src) el.style.setProperty('--th-img', `url("${src}")`); else el.style.removeProperty('--th-img');
}

/* Картинки тем (класс th-fade): проявляются после load; битая убирается, у шапки снимается has-banner —
   остаётся нынешний градиент. Фаза захвата: load и error картинок не всплывают. */
document.addEventListener('load', (e) => {
  if (e.target instanceof HTMLImageElement && e.target.classList.contains('th-fade')) e.target.classList.add('on');
}, true);
document.addEventListener('error', (e) => {
  const t = e.target;
  if (!(t instanceof HTMLImageElement) || !t.classList.contains('th-fade')) return;
  t.closest('.has-banner')?.classList.remove('has-banner');
  t.remove();
}, true);

const hf = tg?.HapticFeedback;
export const haptic = {
  tap: () => hf?.impactOccurred?.('light'),
  heavy: () => hf?.impactOccurred?.('heavy'),
  ok: () => hf?.notificationOccurred?.('success'),
  err: () => hf?.notificationOccurred?.('error'),
  sel: () => hf?.selectionChanged?.(),
};

// Тост: тёмно-зелёный с золотой рамкой (стили в style.css), всегда поверх окон (шаг 19).
// html: true — text уже собран как HTML (значения внутри экранированы через esc), например со значком laurel()
let toastTimer;
export function toast(text, { html = false } = {}) {
  const t = $('#toast');
  if (html) t.innerHTML = text; else t.textContent = text;
  t.classList.add('show');
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => t.classList.remove('show'), 2400);
}
export const soon = () => { haptic.tap(); toast('Скоро ✨'); };

// Шаг 24: id живого соединения /ws (из hello). Изменяющие запросы несут его в X-WS-Conn — сервер не шлёт
// sync на то устройство, где сделано действие. Нет /ws — заголовка нет.
let wsConn = '';
export function setWsConn(conn) { wsConn = typeof conn === 'string' ? conn.slice(0, 32) : ''; }

// Запрос к API. Ошибки приходят как {"error": "текст"} — бросаем Error с этим текстом
export async function api(path, opts = {}) {
  let r;
  const method = opts.method || 'GET';
  const headers = { 'Authorization': 'tma ' + tg.initData, 'Content-Type': 'application/json' };
  if (wsConn && method !== 'GET') headers['X-WS-Conn'] = wsConn;
  try {
    r = await fetch(path, {
      method,
      headers,
      body: opts.body ? JSON.stringify(opts.body) : undefined,
      signal: opts.signal,
    });
  } catch (error) {
    if (error?.name === 'AbortError') throw error;
    throw new Error('Нет связи с сервером. Проверьте интернет.');
  }
  let data = {};
  try { data = await r.json(); } catch { /* не JSON */ }
  if (!r.ok) {
    const error = new Error(data.error || (typeof data.detail === 'string' ? data.detail : '') || `Ошибка сервера (${r.status})`);
    error.code = data.code;
    error.status = r.status;
    error.retry_after = data.retry_after;
    error.data = data;
    throw error;
  }
  return data;
}
