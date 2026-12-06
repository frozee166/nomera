/* Общие утилиты и запросы к API (импортируются всеми модулями) */
export const tg = window.Telegram?.WebApp;
export const $ = (s, r = document) => r.querySelector(s);
// Экранирование: ники и номера вставляем в HTML только так
export const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

const hf = tg?.HapticFeedback;
export const haptic = {
  tap: () => hf?.impactOccurred?.('light'),
  heavy: () => hf?.impactOccurred?.('heavy'),
  ok: () => hf?.notificationOccurred?.('success'),
  err: () => hf?.notificationOccurred?.('error'),
  sel: () => hf?.selectionChanged?.(),
};

// Тост: тёмно-зелёный с золотой рамкой (стили в style.css)
let toastTimer;
export function toast(text) {
  const t = $('#toast');
  t.textContent = text;
  t.classList.add('show');
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => t.classList.remove('show'), 2400);
}
export const soon = () => { haptic.tap(); toast('Скоро ✨'); };

// Запрос к API. Ошибки приходят как {"error": "текст"} — бросаем Error с этим текстом
export async function api(path, opts = {}) {
  let r;
  try {
    r = await fetch(path, {
      method: opts.method || 'GET',
      headers: { 'Authorization': 'tma ' + tg.initData, 'Content-Type': 'application/json' },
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
