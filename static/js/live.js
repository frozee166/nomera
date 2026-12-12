/* Живое обновление экранов по /ws (шаг 24). Модуль без импортов: его подключают и realtime.js, и экраны.
   onSync(scopes, fn) — экран регистрирует, какие области своих данных (plates, cars, cosmetics, profile, trades)
   он показывает. liveSync(scopes) копит области и через SYNC_DEBOUNCE_MS вызывает подходящие обработчики;
   пока игрок печатает (фокус в input, textarea, contenteditable), вызов откладывается и проверяется раз в секунду.
   Обработчик сам решает: открыт его экран — перечитать (с сохранением прокрутки через keepScroll),
   закрыт — пометить устаревшим, чтобы перечитать при открытии.
   wsOpen() — живо ли /ws сейчас (запасные опросы, например значка обменов, работают только без него). */
export const SYNC_SCOPES = ['plates', 'cars', 'cosmetics', 'profile', 'trades'];
const SYNC_DEBOUNCE_MS = 600;
const TYPING_RECHECK_MS = 1000;   // игрок печатает — проверяем снова через секунду (focusout может и не прийти)
const subs = [];
let pending = new Set(), timer = 0, open = false;

export const wsOpen = () => open;
export function setWsOpen(value) { open = !!value; }

export function onSync(scopes, fn) { subs.push({ scopes, fn }); }

export function typing() {
  const a = document.activeElement;
  return !!a && (a.isContentEditable || (a.matches?.('input, textarea') && !['checkbox', 'radio', 'button'].includes(a.type)));
}

export function liveSync(scopes) {
  for (const s of scopes || []) if (SYNC_SCOPES.includes(s)) pending.add(s);
  if (!pending.size) return;
  clearTimeout(timer);
  timer = setTimeout(flush, SYNC_DEBOUNCE_MS);
}

function flush() {
  timer = 0;
  if (typing()) { timer = setTimeout(flush, TYPING_RECHECK_MS); return; }   // не перерисовываем экран под пальцами
  const got = pending; pending = new Set();
  for (const s of subs) {
    if (s.scopes.some((x) => got.has(x))) { try { s.fn(got); } catch (e) { console.warn('sync', e); } }
  }
}

/* Перерисовать без сдвига: прокрутка окна возвращается туда, где была. */
export async function keepScroll(fn) {
  const y = scrollY;
  try { await fn(); } finally { if (Math.abs(scrollY - y) > 1) scrollTo(0, y); }
}
