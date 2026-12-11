/* Профиль игрока (шаг 17): публичный экран вместо старой карточки «Место N по очкам».
   Полноэкранное окно поверх текущего экрана (openStacked: профиль и история номера открываются
   друг над другом, «Назад» закрывает верхнее окно, одинаковые окна не повторяются).
   Данные: GET /api/top/player/{id}?kind= (карточка, флаги блокировки, лайки, число машин),
   GET /api/players/{id}/plates (номера игрока пачками по 30), POST /api/likes.
   Шапка — тема игрока из look.theme (шаг 22): баннер .pp-banner (полная картинка) проявляется после load,
   затемнение .pp-shade, подложка под ник; без темы или при ошибке картинки — нынешний градиент.
   На своём профиле ещё мягкий фон темы на всём экране (applySoftTheme).
   Лайк обновляется сразу и откатывается при ошибке.
   Свой профиль (шаг 17Б, openMyProfile; вход — карточка «Мой профиль» на «Ещё»): лайки только числом,
   «Изменить профиль» (окно ника и аватара из profile.js), «Сменить машину» / «Мой гараж» (гараж, «Назад»
   возвращает сюда), у номеров «Закрепить / Открепить» (POST /api/inventory/pin), «История», «На складе».
   Шаг 18В: переключатель «Номера N | Машины M»; машины — GET /api/players/{id}/cars (закреплённые первыми),
   карточка открывает общее окно машины (car-item.js): лайк чужой машины, закрепление своей, история владения. */
import { api, applySoftTheme, esc, haptic, tagChip, themeAttrs, themeImg } from './api.js';
import { openStashFor } from './inventory.js';
import { COUNTRIES, RARITY, RARITY_ORDER, badge, flag, plateNote, renderPlate, renderLargePlate, updatePlateSnow } from './plate.js';
import { avatarSvg, openSheet, state as profileState } from './profile.js';
import { openModal, openStacked, closeAllModals, renderCarViewer } from './car-view.js';
import { selectRowMarkup, bindSelectRows } from './select-row.js';
import { openPlateHistory } from './plate-history.js';
import { fmtNum } from './market.js';
import { icon, infoDialog, likeBtn, likeCount, toggleLike } from './likes.js';
import { carCard, openCarWindow } from './car-item.js';

export { infoDialog };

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
const placeText = (it) => {
  const name = COUNTRIES[it.country]?.name ?? it.country;
  const region = it.region_name || (it.region ? `регион ${it.region}` : '');
  return region ? `${name} · ${region}` : name;
};

const tradeBlockedWhy = (c) => (c.blocked_by_them ? 'Обмен недоступен: этот игрок вас заблокировал'
  : c.blocked_by_me ? 'Обмен недоступен: вы заблокировали этого игрока' : '');

/* Личные сообщения (шаг 21): при блокировке в любую сторону кнопка «Написать» неактивна и объясняет причину */
const dmBlockedWhy = (c) => (c.blocked_by_them ? 'Написать нельзя: этот игрок вас заблокировал'
  : c.blocked_by_me ? 'Написать нельзя: вы заблокировали этого игрока. Разблокировать можно в «Сообщения» → «Заблокированные».' : '');

function openDialog(card) {
  closeAllModals();
  document.dispatchEvent(new CustomEvent('screen', { detail: {
    name: 'dm', user: { id: card.id, nickname: card.nickname, avatar: card.avatar, level: card.level, look: card.look, vip: !!card.is_vip } } }));
}

function openTrade(card, want) {
  closeAllModals();
  document.dispatchEvent(new CustomEvent('screen', { detail: {
    name: 'trades', source: 'profile', want: want ? [want] : undefined,
    player: { id: card.id, nickname: card.nickname, avatar: card.avatar, level: card.level } } }));
}

// Свой профиль: тот же экран в режиме is_me
export function openMyProfile() {
  return openPlayerProfile(profileState.profile?.telegram_id);
}

function goGarage() {   // гараж — экран «Ещё»; «Назад» из него снова откроет свой профиль (app.js, back)
  closeAllModals();
  document.dispatchEvent(new CustomEvent('screen', { detail: { name: 'garage', back: 'myprofile' } }));
}

export function openPlayerProfile(id, kind = 'score') {
  id = Number(id);
  if (!id) return null;
  const k = KIND_LABEL[kind] ? kind : 'score';
  return openStacked(`player:${id}`, () => build(id, k));
}

function build(id, kind) {
  const n = ++serial;
  const m = openModal(`<div class="mcard ph pp"><div class="ph-head"><button class="ph-back" data-x>‹ Назад</button><div class="ph-title">${id === profileState.profile?.telegram_id ? 'Мой профиль' : 'Профиль игрока'}</div></div>
    <div class="pp-body"><div class="ph-sk"><i></i><i></i><i></i></div></div></div>`, { cls: 'full' });
  const body = m.el.querySelector('.pp-body'), scroller = m.el.querySelector('.mcard');
  const S = { card: null, country: '', sort: 'rarity', rarity: '', q: '', page: 0, pages: 1, total: 0,
    items: [], counts: null, likes: new Map(), loading: false, req: 0,
    tab: 'plates', cars: null, carLikes: new Map(), carsReq: 0 };

  async function loadCard() {
    body.innerHTML = '<div class="ph-sk"><i></i><i></i><i></i></div>';
    try {
      const c = await api(`/api/top/player/${encodeURIComponent(id)}?kind=${kind}`);
      if (!m.el.isConnected) return;
      S.card = c; S.me = !!c.is_me;
      if (S.me) applySoftTheme(scroller, c.look);   // свой мягкий фон темы — только на своём профиле (шаг 22)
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
    const banner = themeImg(c.look?.theme);   // шаг 22: тема игрока — картинка-баннер; без неё нынешний градиент
    return `<section class="pp-hero${banner ? ' has-banner' : ''}" ${themeAttrs(c.look)}>
      ${banner ? `<img class="pp-banner th-fade" src="${banner}" alt="" decoding="async" draggable="false"><i class="pp-shade" aria-hidden="true"></i>` : ''}
      <div class="pp-id"><span class="pp-ava">${avatarSvg(c.avatar, 'l')}</span>
        <span class="pp-who"><span class="pp-nick"><span class="pp-nm">${esc(c.nickname)}</span>${vip}</span>${c.look?.tag ? `<span class="pp-tag">${tagChip(c.look)}</span>` : ''}
          ${block}<span class="pp-lvl">Уровень ${esc(c.level)}</span>
          ${c.place != null ? `<span class="pp-place">Место ${fmtNum(c.place)} · по ${KIND_LABEL[kind]}</span>` : ''}</span>
        ${S.me ? likeCount(c.likes) : likeBtn(S.playerLike, 'data-like-player')}</div>
      <div class="pp-stats n${tiles.length}">${tiles.join('')}</div>
      ${plate ? `<div class="mplate pp-pl">${renderLargePlate(plate)}</div>` : ''}
      ${S.me ? `<button class="btn ghost pp-trade" data-edit>${icon('i-edit')}<span>Изменить профиль</span></button>` : `<button class="btn pp-trade" data-trade>Предложить обмен</button>
        <button class="btn ghost pp-trade pp-dm${dmBlockedWhy(c) ? ' off' : ''}" data-dm${dmBlockedWhy(c) ? ' aria-disabled="true"' : ''}>${icon('i-chat')}<span>Написать</span></button>`}
    </section>`;
  }

  function carSection(c) {
    if (!S.me) return c.car ? `<section class="pp-sec"><h2 class="pp-h">Машина игрока</h2><div class="pp-car-name">${esc(c.car.title)}</div><div class="pp-car"></div></section>` : '';
    if (!c.car) return `<section class="pp-sec"><h2 class="pp-h">Моя машина</h2><div class="card prof-car none">
      <p>Машина не выбрана. Поставьте её в профиль в гараже: она появится здесь и в топе.</p>
      <button class="btn ghost" type="button" data-garage>Мой гараж</button></div></section>`;
    return `<section class="pp-sec"><h2 class="pp-h">Моя машина</h2><div class="pp-car-name">${esc(c.car.title)}</div><div class="pp-car"></div>
      <button class="btn ghost pp-carbtn" type="button" data-garage>${icon('i-garage')}<span>Сменить машину</span></button></section>`;
  }

  function paint() {
    const c = S.card;
    const sortRow = selectRowMarkup({ id: `pp-sort-${n}`, className: 'pp-row', label: 'Сортировка', value: S.sort,
      valueHtml: `<span>${esc(SORTS.find((s) => s.value === S.sort).label)}</span>`, options: SORTS });
    const countryRow = selectRowMarkup({ id: `pp-country-${n}`, className: 'pp-row', label: 'Страна', value: S.country,
      valueHtml: S.country ? `${flag(S.country)}<span>${esc(COUNTRIES[S.country]?.name ?? S.country)}</span>` : '<span>Все страны</span>',
      options: [{ value: '', label: 'Все страны' }, ...Object.entries(COUNTRIES).map(([code, item]) => ({ value: code, label: item.name, leadingHtml: flag(code) }))] });
    body.innerHTML = `${heroHtml(c)}
      <div class="pp-carsec">${carSection(c)}</div>
      <div class="pp-seg" role="tablist">${segBtn('plates', 'Номера', c.plates_count)}${segBtn('cars', 'Машины', c.cars_count)}</div>
      <section class="pp-sec pp-cars"${S.tab === 'cars' ? '' : ' hidden'}><div class="pp-carlist"></div></section>
      <section class="pp-sec pp-plates"${S.tab === 'plates' ? '' : ' hidden'}>
        <div class="pp-flt"><div data-row="country">${countryRow}</div><div data-row="sort">${sortRow}</div></div>
        <div class="stash-search"><label><svg aria-hidden="true"><use href="#i-search"></use></svg><input class="search" data-q placeholder="Поиск по номеру" autocomplete="off" spellcheck="false" value="${esc(S.q)}"></label></div>
        <div class="chips pp-chips"></div>
        <div class="inv-found pp-found" hidden></div>
        <div class="ifeed pp-feed"></div><div class="pp-tail"></div></section>`;
    updatePlateSnow(body);
    mountCar(c);
    renderChips();
    if (S.tab === 'cars') paintCars();
    let t;
    body.querySelector('[data-q]').addEventListener('input', (e) => {
      clearTimeout(t); const v = e.target.value; t = setTimeout(() => { S.q = v; loadPlates(true); }, 400);
    });
  }

  function mountCar(c) {
    if (c.car) body.querySelector('.pp-car')?.append(renderCarViewer(c.car, c.car_plate || null, { view: c.profile_car_view || undefined }));
  }
  // Свой профиль: машину профиля сменили в окне машины — перечитать только блок машины
  async function refreshCarSection() {
    try {
      const c = await api(`/api/top/player/${encodeURIComponent(id)}?kind=${kind}`);
      if (!m.el.isConnected || !S.card) return;
      S.card = { ...S.card, car: c.car, car_plate: c.car_plate, profile_car_view: c.profile_car_view, cars_count: c.cars_count };
      const box = body.querySelector('.pp-carsec'); if (!box) return;
      box.innerHTML = carSection(S.card);
      mountCar(S.card);
    } catch { /* блок машины останется прежним */ }
  }

  /* ---------- Номера | Машины (шаг 18В) ---------- */
  function segBtn(tab, label, count) {
    return `<button class="pp-tab${S.tab === tab ? ' on' : ''}" role="tab" aria-selected="${S.tab === tab}" data-tab="${tab}">${label}<b>${fmtNum(count || 0)}</b></button>`;
  }
  function setTab(tab) {
    if (S.tab === tab) return;
    S.tab = tab;
    body.querySelectorAll('.pp-tab').forEach((b) => { const on = b.dataset.tab === tab; b.classList.toggle('on', on); b.setAttribute('aria-selected', String(on)); });
    body.querySelector('.pp-cars').hidden = tab !== 'cars';
    body.querySelector('.pp-plates').hidden = tab !== 'plates';
    if (tab === 'cars') { if (S.cars) paintCars(); else loadCars(); }
    else setTimeout(more, 0);
  }

  function carLike(it) {
    if (!S.carLikes.has(it.uid)) S.carLikes.set(it.uid, { liked: !!it.liked_by_me, likes: it.likes || 0 });
    return S.carLikes.get(it.uid);
  }
  async function loadCars() {
    const box = body.querySelector('.pp-carlist'); if (!box) return;
    const my = ++S.carsReq;
    if (!S.cars) box.innerHTML = '<div class="ph-sk"><i></i><i></i></div>';
    try {
      const d = await api(`/api/players/${encodeURIComponent(id)}/cars`);
      if (my !== S.carsReq || !m.el.isConnected) return;
      S.cars = d.items || [];
      // свежие лайки с сервера, кроме тех, что сейчас в полёте
      for (const it of S.cars) { const st = S.carLikes.get(it.uid); if (st && !st.seq) S.carLikes.delete(it.uid); }
      const tab = body.querySelector('.pp-tab[data-tab="cars"] b'); if (tab) tab.textContent = fmtNum(S.cars.length);
      if (S.tab === 'cars') paintCars();
    } catch (e) {
      if (my === S.carsReq && m.el.isConnected) box.innerHTML = `<div class="tr-empty">${esc(e.message)}<button class="btn ghost" data-cars-retry>Повторить</button></div>`;
    }
  }
  function paintCars() {
    const box = body.querySelector('.pp-carlist'); if (!box || !S.cars) return;
    if (!S.cars.length) {
      box.innerHTML = S.me
        ? '<div class="tr-empty">У вас пока нет машин.<button class="btn ghost" data-carshop>Магазин авто</button></div>'
        : '<div class="tr-empty">У игрока пока нет машин.</div>';
      return;
    }
    const y = scroller.scrollTop;
    box.innerHTML = '';
    const frag = document.createDocumentFragment();
    S.cars.forEach((it) => frag.append(carCard(it, { me: S.me, like: carLike(it) })));
    box.append(frag);
    scroller.scrollTop = y;
  }
  // окно машины изменило гараж (закрепление, номер, профиль, продажа): список и карточка перечитываются
  const onCars = () => {
    if (!m.el.isConnected) { document.removeEventListener('cars:changed', onCars); return; }
    if (S.cars) loadCars();
    if (S.card) refreshCarSection();
  };
  if (id === profileState.profile?.telegram_id) document.addEventListener('cars:changed', onCars);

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
    if (S.me) return myCardHtml(it, i, tag);
    const acts = [
      likeBtn(plateLike(it), 'data-like'),
      `<button class="pp-act" data-hist>${icon('i-history')}<span>История</span></button>`,
      S.me ? '' : `<button class="pp-act${it.state === 'free' ? '' : ' off'}" data-ptrade aria-disabled="${it.state !== 'free'}">${icon('i-trades')}<span>Обмен</span></button>`,
    ].join('');
    return `<article class="ic pp-ic r-${esc(it.rarity)}${it.pinned ? ' pinned' : ''}" data-i="${i}">
      <div class="ic-top"><span class="ic-geo">${flag(it.country)}<span>${esc(placeText(it))}</span></span>${it.pinned ? `<span class="pp-pin" title="Закреплён">${icon('i-pin')}</span>` : ''}</div>
      <div class="ic-plate">${renderPlate(it, 'lg')}</div>
      <div class="ic-meta"><span class="ic-info">${badge(it.rarity)}${tag}</span></div>
      ${plateNote(it.note)}<div class="ic-sep"></div><div class="pp-acts">${acts}</div></article>`;
  }

  function myCardHtml(it, i, tag) {   // свой номер: закрепить, история, на складе; лайки только числом
    const pin = `<button class="ic-ib${it.pinned ? ' on' : ''}" data-pin aria-pressed="${it.pinned}" aria-label="${it.pinned ? 'Открепить' : 'Закрепить'}" title="${it.pinned ? 'Открепить' : 'Закрепить'}">${icon('i-pin')}</button>`;
    return `<article class="ic pp-ic r-${esc(it.rarity)}${it.pinned ? ' pinned' : ''}" data-i="${i}">
      <div class="ic-top"><span class="ic-geo">${flag(it.country)}<span>${esc(placeText(it))}</span></span><span class="ic-tools">${pin}</span></div>
      <div class="ic-plate">${renderPlate(it, 'lg')}</div>
      <div class="ic-meta"><span class="ic-info">${badge(it.rarity)}${tag}</span></div>
      ${plateNote(it.note)}<div class="ic-sep"></div><div class="pp-acts">${likeCount(it.likes)}
        <button class="pp-act" data-hist>${icon('i-history')}<span>История</span></button>
        <button class="pp-act pp-stash" data-stash>${icon('i-stash')}<span>На складе</span></button></div></article>`;
  }

  // Перечитать уже показанные пачки, не сбрасывая прокрутку окна (после закрепления порядок меняется)
  async function reloadKeep() {
    const feed = body.querySelector('.pp-feed'); if (!feed) return;
    const pages = Math.max(1, S.page), my = ++S.req;
    S.loading = true;
    try {
      const all = await Promise.all(Array.from({ length: pages }, (_, k) => api(`/api/players/${encodeURIComponent(id)}/plates?${query(k + 1)}`)));
      if (my !== S.req || !m.el.isConnected) return;
      const last = all[all.length - 1];
      S.items = all.flatMap((d) => d.items);
      S.page = Math.min(pages, last.pages); S.pages = last.pages; S.total = last.total; S.counts = last.counts;
      const y = scroller.scrollTop;
      feed.innerHTML = S.items.map((it, k) => cardHtml(it, k)).join('');
      scroller.scrollTop = y;
      renderChips();
    } catch (e) { if (my === S.req) infoDialog(e.message); }
    finally { if (my === S.req) { S.loading = false; setTimeout(more, 0); } }
  }

  let pinBusy = false;
  async function togglePin(it) {
    if (pinBusy) return;
    pinBusy = true;
    try {
      await api('/api/inventory/pin', { method: 'POST', body: { id: it.id, pinned: !it.pinned } });
      haptic.tap?.();
      document.dispatchEvent(new CustomEvent('plates:changed'));   // склад перечитает порядок при открытии
      await reloadKeep();
    } catch (e) { infoDialog(e.message); }   // в том числе лимит закреплённых (409)
    finally { pinBusy = false; }
  }

  function query(page) {
    const p = new URLSearchParams({ page, per_page: PER_PAGE, sort: S.sort });
    if (S.rarity) p.set('rarity', S.rarity);
    if (S.country) p.set('country', S.country);
    if (S.q.trim()) p.set('q', S.q.trim());
    return p;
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
      const d = await api(`/api/players/${encodeURIComponent(id)}/plates?${query(S.page + 1)}`);
      if (my !== S.req || !m.el.isConnected) return;
      const from = S.items.length;
      S.page = d.page; S.pages = d.pages; S.total = d.total; S.counts = d.counts;
      S.items.push(...d.items);
      feed.insertAdjacentHTML('beforeend', d.items.map((it, k) => cardHtml(it, from + k)).join(''));
      renderChips();
      // Номеров у игрока нет совсем — фильтры не нужны
      const none = !S.counts?.total;
      m.el.querySelectorAll('.pp-flt, .pp-plates .stash-search, .pp-chips').forEach((n) => { n.hidden = none; });
      tail.innerHTML = S.items.length ? '' : `<div class="tr-empty">${S.counts?.total ? 'Ничего не нашли. Измените фильтры.' : S.me ? 'У вас пока нет номеров.' : 'У игрока пока нет номеров.'}</div>`;
    } catch (e) {
      if (my === S.req) tail.innerHTML = `<div class="tr-empty">${esc(e.message)}<button class="btn ghost" data-more>Повторить</button></div>`;
    } finally {
      if (my === S.req) { S.loading = false; setTimeout(more, 0); }
    }
  }
  function more() {   // подгрузка, когда низ ленты близко
    if (S.tab !== 'plates' || S.loading || S.page >= S.pages || !m.el.isConnected) return;
    if (scroller.scrollTop + scroller.clientHeight >= scroller.scrollHeight - 600) loadPlates(false);
  }
  scroller.addEventListener('scroll', more, { passive: true });

  body.addEventListener('click', (e) => {
    if (e.target.closest('[data-retry]')) { loadCard(); return; }
    if (e.target.closest('[data-more]')) { S.loading = false; loadPlates(false); return; }
    const c = S.card; if (!c) return;
    const tabBtn = e.target.closest('[data-tab]');
    if (tabBtn) { setTab(tabBtn.dataset.tab); return; }
    if (e.target.closest('[data-cars-retry]')) { loadCars(); return; }
    if (e.target.closest('[data-carshop]')) { closeAllModals(); document.dispatchEvent(new CustomEvent('screen', { detail: 'carshop' })); return; }
    const ci = e.target.closest('.ci');
    if (ci) {
      const it = S.cars?.find((x) => x.uid === ci.dataset.uid); if (!it) return;
      if (e.target.closest('[data-like]')) {
        toggleLike(c, 'car', it.uid, carLike(it), () => body.ownerDocument.querySelectorAll(`[data-like-car="${CSS.escape(it.uid)}"]`));
        return;
      }
      openCarWindow(S.me ? { uid: it.uid, mine: true } : { uid: it.uid, mine: false, item: it, owner: c, like: carLike(it) });
      return;
    }
    const chip = e.target.closest('.pp-chips [data-r]');
    if (chip) { S.rarity = S.rarity === chip.dataset.r ? '' : chip.dataset.r; renderChips(); loadPlates(true); return; }
    if (e.target.closest('[data-like-player]')) {
      toggleLike(c, 'player', String(c.id), S.playerLike, () => body.querySelector('[data-like-player]'));
      return;
    }
    if (e.target.closest('[data-edit]')) { openSheet('edit', null, () => { if (m.el.isConnected) loadCard(); }); return; }
    if (e.target.closest('[data-garage]')) { goGarage(); return; }
    if (e.target.closest('[data-trade]')) {
      const why = tradeBlockedWhy(c);
      if (why) { infoDialog(why); return; }
      openTrade(c, null); return;
    }
    if (e.target.closest('[data-dm]')) {
      const why = dmBlockedWhy(c);
      if (why) { infoDialog(why); return; }
      openDialog(c); return;
    }
    const art = e.target.closest('.pp-ic'); if (!art) return;
    const it = S.items[+art.dataset.i]; if (!it) return;
    if (e.target.closest('[data-hist]')) { openPlateHistory(it); return; }
    if (S.me && e.target.closest('[data-pin]')) { togglePin(it); return; }
    if (S.me && e.target.closest('[data-stash]')) { closeAllModals(); openStashFor(it); return; }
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
