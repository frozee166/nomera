/* Живые ленты рынков (шаг 24): пачки market_batch {market, added, removed, more} от /ws.
   Ленты номеров (market.js) и машин (car-market.js) регистрируются через liveFeed(market, opts).
   Правила:
   - новый лот вставляется сверху мягко (с появлением) только если лента открыта, прокручена в самый верх,
     порядок «новые» и лот подходит под фильтры; иначе — кнопка «Новые объявления ↑ (N)»;
   - more (в окне было больше лотов, чем пришло) или пропуск событий при переподключении — кнопка «Обновить (N)»;
   - закрытый лот (продан, снят, машина ушла из игры) не удаляется, а помечается на месте: список не прыгает;
   - выше точки просмотра ничего не вставляется. */
import { esc } from './api.js';
import { state } from './profile.js';

const NEAR_TOP = 24;   // «самый верх»: прокрутка окна не больше этого (пикселей)
const GONE = { sold: 'Продано', cancelled: 'Снято с продажи', removed: 'Недоступно' };
const feeds = new Map();

/* opts: host() — контейнер ленты (кнопка живёт в нём и прячется вместе с ним); list() — элемент списка карточек;
   byId — Map показанных лотов; isOpen() — лента видна; canInsert() — порядок «новые» и вкладка «все»;
   matches(item) — лот подходит под текущие фильтры; insert(items) — вставить сверху (новые первыми);
   removed(id) — лот закрыт (счётчик); reload() — перечитать ленту с начала. */
export function liveFeed(market, opts) {
  const f = { market, ...opts, queue: [], reload_: false, pill: null };
  feeds.set(market, f);
  return {
    reset: () => { f.queue = []; f.reload_ = false; paint(f); },
    stale: () => { f.reload_ = true; paint(f); },
    flushIfTop: () => tryFlush(f),
  };
}

export function marketBatch(msg) {
  const f = feeds.get(msg?.market); if (!f) return;
  const me = Number(state.profile?.telegram_id) || null;
  for (const r of Array.isArray(msg.removed) ? msg.removed : []) {
    f.queue = f.queue.filter((x) => x.id !== r.id);
    markGone(f, r.id, r.reason);
  }
  const added = (Array.isArray(msg.added) ? msg.added : [])
    .filter((it) => it?.id && !f.byId.has(it.id) && !f.queue.some((x) => x.id === it.id) && f.matches(it))
    .map((it) => ({ ...it, is_mine: me != null && it.seller_id === me, is_favorite: false }))
    .reverse();   // в пачке старые первыми, а лента — новые сверху
  if (msg.more) f.reload_ = true;
  if (added.length) {
    if (!f.reload_ && !f.queue.length && canInsertNow(f)) f.insert(added);
    else f.queue.unshift(...added);
  }
  paint(f);
}

const canInsertNow = (f) => f.isOpen() && f.canInsert() && scrollY <= NEAR_TOP;

function tryFlush(f) {   // вернулись в самый верх ленты с ожидающими лотами — вставляем их без кнопки
  if (!f.queue.length || f.reload_ || !canInsertNow(f)) return;
  const items = f.queue; f.queue = [];
  f.insert(items.filter((it) => !f.byId.has(it.id)));
  paint(f);
}

function markGone(f, id, reason) {
  const card = f.list()?.querySelector(`[data-id="${CSS.escape(String(id))}"]`);
  const had = f.byId.delete(id);
  if (had) f.removed(id);
  if (!card || card.classList.contains('lc-gone')) return;
  card.classList.add('lc-gone');
  card.setAttribute('aria-disabled', 'true');
  card.querySelectorAll('button').forEach((b) => { b.disabled = true; });
  const tag = `<span class="lc-gone-tag">${esc(GONE[reason] || GONE.removed)}</span>`;
  const buy = card.querySelector('.l-buy .lb');   // метка встаёт на место кнопки «Купить/Снять»: высота карточки та же
  if (buy) buy.outerHTML = tag; else card.insertAdjacentHTML('beforeend', tag);
}

function paint(f) {
  const host = f.host?.(); if (!host) return;
  if (!f.pill || !f.pill.isConnected) {
    f.pill = document.createElement('button');
    f.pill.type = 'button';
    f.pill.className = 'mk-live';
    f.pill.hidden = true;
    f.pill.onclick = () => {
      f.queue = []; f.reload_ = false; paint(f);
      scrollTo({ top: 0, behavior: matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth' });
      f.reload();
    };
    host.prepend(f.pill);
  }
  const n = f.queue.length;
  f.pill.hidden = !n && !f.reload_;
  if (f.pill.hidden) return;
  f.pill.textContent = f.reload_ ? (n ? `Обновить (${n})` : 'Обновить') : `Новые объявления ↑ (${n})`;
}

// Прокрутили к самому верху — ожидающие лоты встают в ленту сами
addEventListener('scroll', () => { if (scrollY <= NEAR_TOP) feeds.forEach(tryFlush); }, { passive: true });

// Нормализация поиска номера — как rarity.normalize_text на сервере (кириллица и латиница равнозначны)
const CYR = 'АВЕКМНОРСТУХІ', LAT = 'ABEKMHOPCTYXI';
export const normPlate = (s) => [...String(s ?? '').toUpperCase()]
  .map((ch) => { const i = CYR.indexOf(ch); return i < 0 ? ch : LAT[i]; }).join('').replace(/[^A-Z0-9]/g, '');
