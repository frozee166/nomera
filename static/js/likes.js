/* Лайки и диалог с причиной (шаг 17, вынесено в шаге 18В): общие для профиля игрока и окна машины.
   Лайк обновляется сразу (оптимистично), запрос несёт нужное состояние, ошибка — откат и диалог.
   Один и тот же лайк может быть нарисован в нескольких местах (карточка машины в списке и её окно):
   getBtn может вернуть одну кнопку, список или null. */
import { api, esc, haptic } from './api.js';
import { openModal } from './car-view.js';

export const icon = (id) => `<svg aria-hidden="true"><use href="#${id}"></use></svg>`;
const fmt = (n) => Number(n).toLocaleString('ru-RU');

/* Небольшой диалог с причиной поверх окон: объяснение, которое нужно прочитать и закрыть */
export function infoDialog(text) {
  return openModal(`<div class="mcard pp-dlg"><p class="pc-why">${esc(text)}</p><button class="btn" data-x>Понятно</button></div>`, { top: true });
}

export const likeBlockedWhy = (c) => (c?.blocked_by_them ? 'Лайк недоступен: этот игрок вас заблокировал'
  : c?.blocked_by_me ? 'Лайк недоступен: вы заблокировали этого игрока' : '');

export function likeBtn(st, attrs) {
  return `<button class="pp-like${st.liked ? ' on' : ''}" ${attrs} aria-pressed="${st.liked}" aria-label="${st.liked ? 'Убрать лайк' : 'Поставить лайк'}">${icon('i-heart')}<b>${fmt(st.likes)}</b></button>`;
}

// Лайки своего (профиля, номера, машины): только число, нажать нельзя
export const likeCount = (n) => `<span class="pp-like ro" aria-label="Лайков: ${fmt(n || 0)}">${icon('i-heart')}<b>${fmt(n || 0)}</b></span>`;

export function paintLike(btns, st) {
  const list = btns == null ? [] : (btns instanceof Element ? [btns] : [...btns]);
  for (const btn of list) {
    btn.classList.toggle('on', st.liked);
    btn.setAttribute('aria-pressed', String(st.liked));
    btn.setAttribute('aria-label', st.liked ? 'Убрать лайк' : 'Поставить лайк');
    btn.querySelector('b').textContent = fmt(st.likes);
  }
}

/* card — карточка владельца цели (флаги блокировки), st — {liked, likes} цели */
export async function toggleLike(card, kind, target, st, getBtn) {
  const want = !st.liked;
  if (want && likeBlockedWhy(card)) { infoDialog(likeBlockedWhy(card)); return; }
  haptic.tap?.();
  const before = { liked: st.liked, likes: st.likes };
  st.liked = want; st.likes = Math.max(0, st.likes + (want ? 1 : -1));
  paintLike(getBtn(), st);
  const my = st.seq = (st.seq || 0) + 1;
  try {
    const d = await api('/api/likes', { method: 'POST', body: { kind, target, liked: want } });
    if (my === st.seq) { st.liked = d.liked; st.likes = d.likes; paintLike(getBtn(), st); }
  } catch (e) {
    if (my === st.seq) { st.liked = before.liked; st.likes = before.likes; paintLike(getBtn(), st); }
    infoDialog(e.message);
  }
}
