/* Профиль игрока (шаг 17): публичный экран вместо старой карточки «Место N по очкам».
   Полноэкранное окно поверх текущего экрана (openStacked: профиль и история номера открываются
   друг над другом, «Назад» закрывает верхнее окно, одинаковые окна не повторяются).
   Данные: GET /api/top/player/{id}?kind= (карточка, флаги блокировки, лайки, число машин),
   GET /api/players/{id}/plates (номера игрока пачками по 30), POST /api/likes.
   Шапка — место под тему игрока (data-theme, шаг 14); сейчас стандартный фон.
   Лайк обновляется сразу и откатывается при ошибке. Свой профиль — без сердец и без обменов. */
import { api, esc, haptic } from './api.js';
import { COUNTRIES, RARITY, RARITY_ORDER, badge, flag, renderPlate, renderLargePlate, updatePlateSnow } from './plate.js';
import { avatarSvg } from './profile.js';
import { openModal, openStacked, closeAllModals, renderCarViewer } from './car-view.js';
import { selectRowMarkup, bindSelectRows } from './select-row.js';
import { openPlateHistory } from './plate-history.js';
import { fmtNum } from './market.js';

const PER_PAGE = 30;
const KIND_LABEL = { score: 'очкам', laurels: 'лаврам', spins: 'прокруткам', duels: 'дуэлям' };
const KIND_TILE = { laurels: 'Лавры', spins: 'Прокруток', duels: 'Побед в дуэлях' };
const SORTS = [{ value: 'rarity', label: 'По редкости' }, { value: 'likes', label: 'По лайкам' }];
const STATE_TAG = { market: 'На рынке', car: 'На машине' };
const STATE_WHY = {
  market: 'Номер выставлен на рынок, обменять его нельзя. Купить его можно на рынке.',
  car: 'Номер стоит на машине игрока, обменять его нельзя.',
};
let serial = 0;

function plural(n, [one, few, many]) {
  const a = Math.abs(n) % 100, b = a % 10;
  return a > 10 && a < 20 ? many : b === 1 ? one : b >= 2 && b <= 4 ? few : many;
}
const icon = (id) => `<svg aria-hidden="true"><use href="#${id}"></use></svg>`;
const placeText = (it) => {
  const name = COUNTRIES[it.country]?.name ?? it.country;
  const region = it.region_name || (it.region ? `регион ${it.region}` : '');
  return region ? `${name} · ${region}` : name;
};

/* Небольшой диалог с причиной поверх окон (toast оказался бы под затемнением) */
export function infoDialog(text) {
  const d = openModal(`<div class="mcard pp-dlg"><p class="pc-why">${esc(text)}</p><button class="btn" data-x>Понятно</button></div>`, { top: true });
  return d;
}
const tradeBlockedWhy = (c) => (c.blocked_by_them ? 'Обмен недоступен: этот игрок вас заблокировал'
  : c.blocked_by_me ? 'Обмен недоступен: вы заблокировали этого игрока' : '');
const likeBlockedWhy = (c) => (c.blocked_by_them ? 'Лайк недоступен: этот игрок вас заблокировал'
  : c.blocked_by_me ? 'Лайк недоступен: вы заблокировали этого игрока' : '');

function likeBtn(st, attrs) {
  return `<button class="pp-like${st.liked ? ' on' : ''}" ${attrs} aria-pressed="${st.liked}" aria-label="${st.liked ? 'Убрать лайк' : 'Поставить лайк'}">${icon('i-heart')}<b>${fmtNum(st.likes)}</b></button>`;
}
function paintLike(btn, st) {
  if (!btn) return;
  btn.classList.toggle('on', st.liked);
  btn.setAttribute('aria-pressed', String(st.liked));
  btn.setAttribute('aria-label', st.liked ? 'Убрать лайк' : 'Поставить лайк');
  btn.querySelector('b').textContent = fmtNum(st.likes);
}

/* Лайк: сразу меняем вид, запрос несёт нужное состояние; ответ последнего нажатия — правда сервера,
   ошибка — откат и диалог с причиной */
async function toggleLike(card, kind, target, st, getBtn) {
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

function openTrade(card, want) {
  closeAllModals();
  document.dispatchEvent(new CustomEvent('screen', { detail: {
    name: 'trades', source: 'profile', want: want ? [want] : undefined,
    player: { id: card.id, nickname: card.nickname, avatar: card.avatar, level: card.level } } }));
}

export function openPlayerProfile(id, kind = 'score') {
  id = Number(id);
  if (!id) return null;
  const k = KIND_LABEL[kind] ? kind : 'score';
  return openStacked(`player:${id}`, () => build(id, k));
}

function build(id, kind) {
  const n = ++serial;
  const m = openModal(`<div class="mcard ph pp"><div class="ph-head"><button class="ph-back" data-x>‹ Назад</button><div class="ph-title">Профиль игрока</div></div>
    <div class="pp-body"><div class="ph-sk"><i></i><i></i><i></i></div></div></div>`, { cls: 'full' });
  const body = m.el.querySelector('.pp-body'), scroller = m.el.querySelector('.mcard');
  const S = { card: null, country: '', sort: 'rarity', rarity: '', q: '', page: 0, pages: 1, total: 0,
    items: [], counts: null, likes: new Map(), loading: false, req: 0 };

  async function loadCard() {
    body.innerHTML = '<div class="ph-sk"><i></i><i></i><i></i></div>';
    try {
      const c = await api(`/api/top/player/${encodeURIComponent(id)}?kind=${kind}`);
      if (!m.el.isConnected) return;
      S.card = c; S.me = !!c.is_me;
      S.playerLike = { liked: !!c.liked_by_me, likes: c.likes || 0 };
      paint();
      loadPlates(true);
    } catch (e) {
      if (m.el.isConnected) body.innerHTML = `<div class="tr-empty">${esc(e.message)}<button class="btn ghost" data-retry>Повторить</button></div>`;
    }
  }

  function heroHtml(c) {
    const vip = c.is_vip ? '<span class="tp-vip">VIP</span>' : '';
    const block = c.blocked_by_them ? '<span class="pc-block them">Игрок вас заблокировал</span>'
      : c.blocked_by_me ? '<span class="pc-block me">Вы заблокировали этого игрока</span>' : '';
    const tile = (label, v) => `<div class="pp-st"><b>${fmtNum(v)}</b><small>${label}</small></div>`;
    const tiles = [tile('Очки', c.score), KIND_TILE[kind] ? tile(KIND_TILE[kind], c.value) : '',
      tile(plural(c.plates_count || 0, ['Номер', 'Номера', 'Номеров']), c.plates_count || 0),
      tile(plural(c.cars_count || 0, ['Машина', 'Машины', 'Машин']), c.cars_count || 0)].filter(Boolean);
    const plate = c.car && c.car_plate;
    return `<section class="pp-hero" data-theme="${esc(c.theme || 'default')}">
      <div class="pp-id"><span class="pp-ava">${avatarSvg(c.avatar)}</span>
        <span class="pp-who"><span class="pp-nick"><span class="pp-nm">${esc(c.nickname)}</span>${vip}${S.me ? '<em class="ph-me">Вы</em>' : ''}</span>
          ${block}<span class="pp-lvl">Уровень ${esc(c.level)}</span>
          ${c.place != null ? `<span class="pp-place">Место ${fmtNum(c.place)} · по ${KIND_LABEL[kind]}</span>` : ''}</span>
        ${S.me ? '' : likeBtn(S.playerLike, 'data-like-player')}</div>
      <div class="pp-stats n${tiles.length}">${tiles.join('')}</div>
      ${plate ? `<div class="mplate pp-pl">${renderLargePlate(plate)}</div>` : ''}
      ${S.me ? '' : '<button class="btn pp-trade" data-trade>Предложить обмен</button>'}
    </section>`;
  }

  function paint() {
    const c = S.card;
    const sortRow = selectRowMarkup({ id: `pp-sort-${n}`, className: 'pp-row', label: 'Сортировка', value: S.sort,
      valueHtml: `<span>${esc(SORTS.find((s) => s.value === S.sort).label)}</span>`, options: SORTS });
    const countryRow = selectRowMarkup({ id: `pp-country-${n}`, className: 'pp-row', label: 'Страна', value: S.country,
      valueHtml: S.country ? `${flag(S.country)}<span>${esc(COUNTRIES[S.country]?.name ?? S.country)}</span>` : '<span>Все страны</span>',
      options: [{ value: '', label: 'Все страны' }, ...Object.entries(COUNTRIES).map(([code, item]) => ({ value: code, label: item.name, leadingHtml: flag(code) }))] });
    body.innerHTML = `${heroHtml(c)}
      ${c.car ? `<section class="pp-sec"><h2 class="pp-h">Машина игрока</h2><div class="pp-car-name">${esc(c.car.title)}</div><div class="pp-car"></div></section>` : ''}
      <section class="pp-sec pp-plates"><h2 class="pp-h">Номера игрока</h2>
        <div class="pp-flt"><div data-row="country">${countryRow}</div><div data-row="sort">${sortRow}</div></div>
        <div class="stash-search"><label><svg aria-hidden="true"><use href="#i-search"></use></svg><input class="search" data-q placeholder="Поиск по номеру" autocomplete="off" spellcheck="false" value="${esc(S.q)}"></label></div>
        <div class="chips pp-chips"></div>
        <div class="inv-found pp-found" hidden></div>
        <div class="ifeed pp-feed"></div><div class="pp-tail"></div></section>`;
    updatePlateSnow(body);
    if (c.car) body.querySelector('.pp-car').append(renderCarViewer(c.car, c.car_plate || null, { view: c.profile_car_view || undefined }));
    renderChips();
    let t;
    body.querySelector('[data-q]').addEventListener('input', (e) => {
      clearTimeout(t); const v = e.target.value; t = setTimeout(() => { S.q = v; loadPlates(true); }, 400);
    });
  }

  function rerenderRow(which) {   // строка-селектор после выбора: перерисовать только её
    const box = body.querySelector(`[data-row="${which}"]`); if (!box) return;
    if (which === 'sort') {
      box.innerHTML = selectRowMarkup({ id: `pp-sort-${n}`, className: 'pp-row', label: 'Сортировка', value: S.sort,
        valueHtml: `<span>${esc(SORTS.find((s) => s.value === S.sort).label)}</span>`, options: SORTS });
    } else {
      box.innerHTML = selectRowMarkup({ id: `pp-country-${n}`, className: 'pp-row', label: 'Страна', value: S.country,
        valueHtml: S.country ? `${flag(S.country)}<span>${esc(COUNTRIES[S.country]?.name ?? S.country)}</span>` : '<span>Все страны</span>',
        options: [{ value: '', label: 'Все страны' }, ...Object.entries(COUNTRIES).map(([code, item]) => ({ value: code, label: item.name, leadingHtml: flag(code) }))] });
    }
  }
  bindSelectRows(m.el, ({ id: rid, value }) => {
    if (rid === `pp-sort-${n}`) { S.sort = value; rerenderRow('sort'); loadPlates(true); }
    else if (rid === `pp-country-${n}`) { S.country = value; rerenderRow('country'); loadPlates(true); }
  });

  function renderChips() {
    const box = body.querySelector('.pp-chips'); if (!box) return;
    const c = S.counts || {};
    box.innerHTML = `<button class="chip ${S.rarity === '' ? 'on' : ''}" data-r="">Все <b>${c.total ?? 0}</b></button>` +
      [...RARITY_ORDER].reverse().map((r) => `<button class="chip r-${r} ${S.rarity === r ? 'on' : ''}" data-r="${r}"><i class="dot"></i>${RARITY[r].name} <b>${c[r] ?? 0}</b></button>`).join('');
    const found = body.querySelector('.pp-found');
    const filtered = !!(S.rarity || S.country || S.q.trim());
    found.hidden = !filtered || !c.total;
    found.innerHTML = `Подходит: <b>${fmtNum(S.total)}</b> из ${fmtNum(c.total ?? 0)}`;
  }

  function plateLike(it) {
    if (!S.likes.has(it.id)) S.likes.set(it.id, { liked: !!it.liked_by_me, likes: it.likes || 0 });
    return S.likes.get(it.id);
  }
  function cardHtml(it, i) {
    const tag = STATE_TAG[it.state] ? `<span class="ic-tag">${STATE_TAG[it.state]}</span>` : '';
    const acts = [
      S.me ? '' : likeBtn(plateLike(it), 'data-like'),
      `<button class="pp-act" data-hist>${icon('i-history')}<span>История</span></button>`,
      S.me ? '' : `<button class="pp-act${it.state === 'free' ? '' : ' off'}" data-ptrade aria-disabled="${it.state !== 'free'}">${icon('i-trades')}<span>Обмен</span></button>`,
    ].join('');
    return `<article class="ic pp-ic r-${esc(it.rarity)}${it.pinned ? ' pinned' : ''}" data-i="${i}">
      <div class="ic-top"><span class="ic-geo">${flag(it.country)}<span>${esc(placeText(it))}</span></span>${it.pinned ? `<span class="pp-pin" title="Закреплён">${icon('i-pin')}</span>` : ''}</div>
      <div class="ic-plate">${renderPlate(it, 'lg')}</div>
      <div class="ic-meta"><span class="ic-info">${badge(it.rarity)}${tag}</span></div>
      <div class="ic-sep"></div><div class="pp-acts">${acts}</div></article>`;
  }

  async function loadPlates(reset) {
    const feed = body.querySelector('.pp-feed'), tail = body.querySelector('.pp-tail');
    if (!feed) return;
    if (reset) { S.page = 0; S.pages = 1; S.items = []; feed.innerHTML = ''; }
    else if (S.loading || S.page >= S.pages) return;
    const my = ++S.req;
    S.loading = true;
    tail.innerHTML = '<div class="ph-sk"><i></i></div>';
    try {
      const p = new URLSearchParams({ page: S.page + 1, per_page: PER_PAGE, sort: S.sort });
      if (S.rarity) p.set('rarity', S.rarity);
      if (S.country) p.set('country', S.country);
      if (S.q.trim()) p.set('q', S.q.trim());
      const d = await api(`/api/players/${encodeURIComponent(id)}/plates?${p}`);
      if (my !== S.req || !m.el.isConnected) return;
      const from = S.items.length;
      S.page = d.page; S.pages = d.pages; S.total = d.total; S.counts = d.counts;
      S.items.push(...d.items);
      feed.insertAdjacentHTML('beforeend', d.items.map((it, k) => cardHtml(it, from + k)).join(''));
      renderChips();
      // Номеров у игрока нет совсем — фильтры не нужны
      const none = !S.counts?.total;
      m.el.querySelectorAll('.pp-flt, .pp-plates .stash-search, .pp-chips').forEach((n) => { n.hidden = none; });
      tail.innerHTML = S.items.length ? '' : `<div class="tr-empty">${S.counts?.total ? 'Ничего не нашли. Измените фильтры.' : 'У игрока пока нет номеров.'}</div>`;
    } catch (e) {
      if (my === S.req) tail.innerHTML = `<div class="tr-empty">${esc(e.message)}<button class="btn ghost" data-more>Повторить</button></div>`;
    } finally {
      if (my === S.req) { S.loading = false; setTimeout(more, 0); }
    }
  }
  function more() {   // подгрузка, когда низ ленты близко
    if (S.loading || S.page >= S.pages || !m.el.isConnected) return;
    if (scroller.scrollTop + scroller.clientHeight >= scroller.scrollHeight - 600) loadPlates(false);
  }
  scroller.addEventListener('scroll', more, { passive: true });

  body.addEventListener('click', (e) => {
    if (e.target.closest('[data-retry]')) { loadCard(); return; }
    if (e.target.closest('[data-more]')) { S.loading = false; loadPlates(false); return; }
    const c = S.card; if (!c) return;
    const chip = e.target.closest('.pp-chips [data-r]');
    if (chip) { S.rarity = S.rarity === chip.dataset.r ? '' : chip.dataset.r; renderChips(); loadPlates(true); return; }
    if (e.target.closest('[data-like-player]')) {
      toggleLike(c, 'player', String(c.id), S.playerLike, () => body.querySelector('[data-like-player]'));
      return;
    }
    if (e.target.closest('[data-trade]')) {
      const why = tradeBlockedWhy(c);
      if (why) { infoDialog(why); return; }
      openTrade(c, null); return;
    }
    const art = e.target.closest('.pp-ic'); if (!art) return;
    const it = S.items[+art.dataset.i]; if (!it) return;
    if (e.target.closest('[data-hist]')) { openPlateHistory(it); return; }
    if (e.target.closest('[data-like]')) {
      // карточку ищем заново: после перезагрузки ленты старая кнопка могла исчезнуть
      toggleLike(c, 'plate', it.id, plateLike(it), () => {
        const k = S.items.findIndex((x) => x.id === it.id);
        return k < 0 ? null : body.querySelector(`.pp-ic[data-i="${k}"] [data-like]`);
      });
      return;
    }
    if (e.target.closest('[data-ptrade]')) {
      const why = tradeBlockedWhy(c) || STATE_WHY[it.state] || '';
      if (why) { infoDialog(why); return; }
      openTrade(c, it);
    }
  });

  loadCard();
  return m;
}
