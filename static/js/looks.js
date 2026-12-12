/* Экран «Оформление» (шаг 20, фаза 3): косметика игрока — вкладки по типам, покупка за лавры, надевание.
   Экран внутри «Ещё»: openLooks(box) / closeLooks().
   Цены, условия (VIP, уровень) и состояние предметов — только из ответа сервера (GET /api/cosmetics):
   items[] = {id, type, title, rarity, price {kind, amount?}, available, for_car, owned, lock, equipped},
   lock — почему нельзя надеть (null — можно). Клиент ничего не считает, кроме подписи «не хватает лавров»
   в окне покупки (цена и баланс — оба из того же ответа).
   Вкладки: только типы, где у игрока есть что показать (Аватар, Тема, Тег). Анимация номера — пока только
   слот (заготовка): на экране её нет. admin_only и снятые с выдачи предметы показываются, только если уже есть.
   Шаг 22: аватары-картинки — через avatarSvg (profile.js). Вкладка «Тема»: сверху предпросмотр полной картинки
   выбранной темы (нажатие на карточку; сначала — надетая) с вашим аватаром и ником, ниже карточки с миниатюрой
   16:9 (lazy, место под картинку задано — раскладка не прыгает). Миниатюры остальных тем догружаются
   в requestIdleCallback после первого показа экрана. Свой мягкий фон темы — на экране (applySoftTheme).
   API: GET /api/cosmetics, POST /api/cosmetics/buy {item_id}, POST /api/cosmetics/equip {type, item_id|null}.
   Ответ действий — то же состояние целиком; вид и баланс уходят в профиль (applyLook: шапка, «Мой профиль»). */
import { api, applySoftTheme, esc, haptic, laurel, tagChip, themeImg, toast } from './api.js';
import { applyLook, avatarSvg, setAvatarVersions, state as profileState } from './profile.js';
import { RARITY } from './plate.js';
import { openModal, closeAllModals } from './car-view.js';
import { infoDialog } from './likes.js';
import { sfx } from './sound.js';
import { onSync, keepScroll } from './live.js';

// Вкладки экрана по порядку. plate_anim — слот без показа (заготовка шага 20); тема — шаг 22
const TABS = [['avatar', 'Аватар'], ['theme', 'Тема'], ['tag', 'Тег']];
const idle = (fn) => (window.requestIdleCallback ? window.requestIdleCallback(fn, { timeout: 3000 }) : setTimeout(fn, 400));
const fmt = (n) => Number(n || 0).toLocaleString('ru-RU');

/* Тексты ошибок по машинным кодам сервера (services/cosmetics.py); неизвестный код — текст сервера */
const CODE_TEXT = {
  not_enough_laurels: null,   // текст сервера: в нём цена и баланс
  already_owned: 'Этот предмет у вас уже есть.',
  not_owned: 'Этого предмета у вас нет.',
  need_vip: 'Этот предмет доступен только с активным VIP.',
  need_level: null,           // текст сервера: в нём нужный уровень
  unavailable: 'Этот предмет сейчас недоступен.',
  not_for_sale: 'Этот предмет не продаётся за лавры.',
  not_found: 'Такого предмета нет. Список обновлён.',
  wrong_type: 'Этот предмет не подходит для этого слота.',
};
// После этих отказов состояние на сервере другое, чем на экране: перечитываем
const STALE = new Set(['already_owned', 'not_owned', 'need_vip', 'need_level', 'unavailable', 'not_found', 'not_for_sale', 'not_enough_laurels']);
const errText = (e) => (e.code && CODE_TEXT[e.code]) || e.message;

const L = { box: null, data: null, tab: null, busy: false, req: 0, sel: undefined, warmed: false };

export function openLooks(box) {
  Object.assign(L, { box, data: null, tab: null, busy: false, sel: undefined, warmed: false });
  box.innerHTML = `<div class="lk">
    <h1 class="h1 sm">Оформление</h1>
    <p class="sub-p">Так вас видят другие игроки: в профиле, топе, на рынке и в истории номеров.</p>
    <div class="lk-body"><div class="loader">Загрузка…</div></div></div>`;
  box.onclick = onClick;
  load();
}

// Шаг 24: косметика куплена или надета на другом устройстве — открытый экран перечитывается
onSync(['cosmetics'], () => { if (L.box && !L.busy) keepScroll(load); });

export function closeLooks() {
  applySoftTheme(L.box, null);   // контейнер общий для экранов «Ещё»: фон темы уходит вместе с экраном
  L.box = null; L.req++;
  closeAllModals();
}

async function load() {
  const my = ++L.req, box = L.box;
  try {
    const d = await api('/api/cosmetics');
    if (my !== L.req || L.box !== box) return;
    setData(d);
  } catch (e) {
    if (my !== L.req || L.box !== box) return;
    body().innerHTML = `<div class="empty slim"><b>Не удалось загрузить</b>${esc(e.message)}<br><button class="btn" data-retry>Повторить</button></div>`;
  }
}

const body = () => L.box.querySelector('.lk-body');

function setData(d) {
  L.data = d;
  setAvatarVersions(d.items);   // params.v аватаров-картинок → ?v= в адресе
  applyLook(d);   // вид и баланс с сервера: шапка и «Мой профиль»
  applySoftTheme(L.box, d.look);
  paint();
  warmThumbs();
}

/* После первого показа: миниатюры видимых тем — в кеш браузера в простое (вкладка «Тема» откроется сразу) */
function warmThumbs() {
  if (L.warmed || !L.data) return;
  L.warmed = true;
  const srcs = (L.data.items || []).filter((it) => it.type === 'theme' && visible(it)).map((it) => themeImg(it, true));
  idle(() => srcs.forEach((src) => { const im = new Image(); im.decoding = 'async'; im.src = src; }));
}

/* Тема для предпросмотра: выбранная нажатием, иначе надетая; нет ни той, ни другой — «Без темы» (нынешний фон) */
function selTheme(list) {
  return list.find((it) => it.id === L.sel) || list.find((it) => it.equipped) || null;
}

function themePreview(it) {
  const d = L.data, nick = profileState.profile?.nickname ?? '';
  const src = it ? themeImg(it) : '';
  return `<div class="lk-thpv${src ? ' has-banner' : ''}" aria-label="Предпросмотр темы">
    ${src ? `<img class="lk-thpv-img th-fade" src="${src}" alt="" decoding="async" draggable="false">` : ''}<i class="pp-shade" aria-hidden="true"></i>
    <span class="lk-thpv-id"><span class="lk-me-ava">${avatarSvg(d.look?.avatar)}</span>
      <span class="lk-thpv-who"><span class="lk-me-nm">${esc(nick)}</span>${tagChip(d.look)}</span></span>
    <span class="lk-thpv-cap">${it ? `«${esc(it.title)}»${it.equipped ? ' · надета' : ''}` : 'Без темы — стандартный фон'}</span>
  </div>`;
}

/* Показываем ли предмет игроку: admin_only и недоступные — только если уже есть */
function visible(it) {
  if (it.for_car) return false;
  if (it.owned || it.equipped) return true;
  const kind = it.price?.kind;
  if (!it.available) return false;
  return ['free', 'laurels', 'vip', 'level'].includes(kind);
}

function tabsWithItems(items) {
  return TABS.filter(([type]) => items.some((it) => it.type === type && visible(it)));
}

function paint() {
  if (!L.box || !L.data) return;
  const d = L.data, items = d.items || [];
  const tabs = tabsWithItems(items);
  if (!tabs.length) { body().innerHTML = '<div class="empty slim"><b>Пока пусто</b>Предметы оформления появятся здесь.</div>'; return; }
  if (!tabs.some(([t]) => t === L.tab)) L.tab = tabs[0][0];
  const nick = profileState.profile?.nickname ?? '';
  const list = items.filter((it) => it.type === L.tab && visible(it));
  body().innerHTML = `<div class="card lk-me">
      <span class="lk-me-ava">${avatarSvg(d.look?.avatar)}</span>
      <span class="lk-me-who"><span class="lk-me-nick"><span class="lk-me-nm">${esc(nick)}</span>${tagChip(d.look)}</span>
        <small>Уровень ${esc(d.level)}${d.is_vip ? ' · VIP' : ''} · ${laurel()} ${esc(fmt(d.laurels))}</small></span>
    </div>
    ${tabs.length > 1 ? `<div class="pp-seg lk-tabs" role="tablist" style="grid-template-columns:repeat(${tabs.length},1fr)">${tabs.map(([t, label]) =>
    `<button class="pp-tab${t === L.tab ? ' on' : ''}" role="tab" aria-selected="${t === L.tab}" data-tab="${t}">${label}</button>`).join('')}</div>` : ''}
    ${L.tab === 'theme' ? themePreview(selTheme(list)) : ''}
    <div class="lk-grid">${list.map(card).join('')}</div>`;
}

/* Нажатие на карточку темы: предпросмотр меняется на месте, без перерисовки экрана */
function pickTheme(id) {
  const list = (L.data?.items || []).filter((it) => it.type === 'theme' && visible(it));
  if (!list.some((it) => it.id === id) || L.sel === id) return;
  L.sel = id;
  haptic.sel();
  L.box.querySelector('.lk-thpv')?.insertAdjacentHTML('afterend', themePreview(selTheme(list)));
  L.box.querySelector('.lk-thpv')?.remove();
  L.box.querySelectorAll('.lk-item[data-pick]').forEach((el) => el.classList.toggle('sel', el.dataset.id === id));
}

/* Превью предмета: аватар — картинка, тег — плашка как у ника */
function preview(it) {
  if (it.type === 'avatar') return `<span class="lk-ava">${avatarSvg(it.id)}</span>`;
  if (it.type === 'tag') return tagChip({ tag: it }).replace('tag-chip', 'tag-chip lg');
  if (it.type === 'theme') return `<span class="lk-th"><img class="th-fade" src="${themeImg(it, true)}" alt="" loading="lazy" decoding="async" draggable="false"></span>`;
  return '';
}

/* Состояние (плашка) и кнопка карточки — по полям сервера */
function stateOf(it) {
  const p = it.price || {}, kind = p.kind;
  if (it.equipped) return { chip: '<span class="lk-st on">Надето</span>', btn: it.type === 'avatar' ? '' : '<button class="btn ghost lk-btn" data-act="off">Снять</button>' };
  const wear = '<button class="btn lk-btn" data-act="equip">Надеть</button>';
  if (!it.lock) {
    const chip = it.owned && kind === 'laurels' ? '<span class="lk-st own">Куплено</span>'
      : it.owned && kind !== 'free' && kind !== 'vip' && kind !== 'level' ? '<span class="lk-st own">Выдано</span>'
        : kind === 'vip' ? '<span class="lk-st vip">Для VIP</span>'
          : kind === 'level' ? `<span class="lk-st">С ${esc(p.amount)} уровня</span>`
            : '<span class="lk-st">Бесплатно</span>';
    return { chip, btn: wear };
  }
  if (it.lock === 'need_vip') return { chip: '<span class="lk-st vip">Для VIP</span>', btn: '<button class="btn ghost lk-btn lk-off" data-act="why">Нужен VIP</button>' };
  if (it.lock === 'need_level') return { chip: `<span class="lk-st">С ${esc(p.amount)} уровня</span>`, btn: `<button class="btn ghost lk-btn lk-off" data-act="why">Уровень ${esc(p.amount)}</button>` };
  if (it.lock === 'not_owned' && kind === 'laurels') {
    return { chip: `<span class="lk-st price">${laurel()} ${esc(fmt(p.amount))}</span>`, btn: '<button class="btn lk-btn" data-act="buy">Купить</button>' };
  }
  return { chip: '<span class="lk-st">Недоступно</span>', btn: '<button class="btn ghost lk-btn lk-off" data-act="why">Недоступно</button>' };
}

function card(it) {
  const st = stateOf(it);
  const th = it.type === 'theme';
  const sel = th && selTheme(L.data.items.filter((x) => x.type === 'theme' && visible(x)))?.id === it.id;
  return `<article class="lk-item r-${esc(it.rarity)}${th ? ' th' : ''}${it.equipped ? ' on' : ''}${sel ? ' sel' : ''}" data-id="${esc(it.id)}"${th ? ' data-pick' : ''}>
    <div class="lk-pv">${preview(it)}</div>
    <div class="lk-info"><b>${esc(it.title)}</b><span class="lk-rar">${esc(RARITY[it.rarity]?.name ?? it.rarity)}</span></div>
    <div class="lk-foot">${st.chip}${st.btn}</div>
  </article>`;
}

/* ---------- Действия ---------- */
function onClick(e) {
  if (e.target.closest('[data-retry]')) { body().innerHTML = '<div class="loader">Загрузка…</div>'; load(); return; }
  const tab = e.target.closest('[data-tab]');
  if (tab) { if (tab.dataset.tab !== L.tab) { L.tab = tab.dataset.tab; haptic.sel(); paint(); } return; }
  const b = e.target.closest('[data-act]');
  if (!b) { const pk = e.target.closest('[data-pick]'); if (pk) pickTheme(pk.dataset.id); return; }
  if (L.busy) return;
  const it = L.data?.items?.find((x) => x.id === b.closest('[data-id]')?.dataset.id);
  if (!it) return;
  haptic.tap();
  const act = b.dataset.act;
  if (act === 'equip') equip(it, it.id);
  else if (act === 'off') equip(it, null);
  else if (act === 'buy') confirmBuy(it);
  else if (act === 'why') whyLocked(it);
}

function whyLocked(it) {
  const p = it.price || {};
  if (it.lock === 'need_vip') return infoDialog('Этот предмет доступен, пока активен VIP. Когда VIP закончится, вместо него будет показано оформление по умолчанию.');
  if (it.lock === 'need_level') return infoDialog(`Этот предмет открывается с ${p.amount} уровня. Сейчас у вас ${L.data?.level ?? '—'} уровень.`);
  return infoDialog('Этот предмет сейчас недоступен.');
}

function lock(on) {
  L.busy = on;
  L.box?.querySelectorAll('[data-act]').forEach((b) => { b.disabled = on; });
}

async function fail(e) {
  sfx.play('fail'); haptic.err();
  infoDialog(errText(e));
  if (STALE.has(e.code)) await load();
}

async function equip(it, itemId) {
  lock(true);
  try {
    const r = await api('/api/cosmetics/equip', { method: 'POST', body: { type: it.type, item_id: itemId } });
    if (!L.box) return;
    if (it.type === 'theme' && itemId) L.sel = itemId;   // предпросмотр — на надетой теме
    setData(r);
    haptic.ok();
    toast(itemId ? `Надето: «${it.title}»` : `Снято: «${it.title}»`);
  } catch (e) { if (L.box) await fail(e); }
  finally { lock(false); }
}

/* Окно покупки: без таймеров на кнопке. Если лавров не хватает — кнопка неактивна, сказано сколько */
function confirmBuy(it) {
  const price = Number(it.price?.amount) || 0, have = Number(L.data?.laurels) || 0, short = Math.max(0, price - have);
  const m = openModal(`<div class="mcard gold lk-buy"><button class="mx" data-x aria-label="Закрыть">×</button>
    <div class="mt">Купить «${esc(it.title)}»?</div>
    <div class="lk-buy-pv r-${esc(it.rarity)}">${preview(it)}</div>
    <p class="ask">Цена: <b>${esc(fmt(price))}</b> ${laurel()}<br><small>Предмет останется у вас навсегда. Продать или подарить его нельзя.</small></p>
    ${short ? `<p class="lk-short">Не хватает ${esc(fmt(short))} ${laurel()}: у вас ${esc(fmt(have))}.</p>` : ''}
    <div class="mb2"><button class="btn ghost" data-x>Отмена</button><button class="btn" data-go ${short ? 'disabled' : ''}>Купить</button></div></div>`, { top: true });
  const go = m.el.querySelector('[data-go]');
  go.onclick = async () => {
    if (go.disabled || L.busy) return;
    go.disabled = true; lock(true);
    try {
      const r = await api('/api/cosmetics/buy', { method: 'POST', body: { item_id: it.id } });
      m.close();
      if (!L.box) return;
      setData(r);
      sfx.play('coins'); haptic.ok();
      toast(`Куплено: «${esc(it.title)}» за ${esc(fmt(r.price))} ${laurel()}`, { html: true });
    } catch (e) {
      m.close();
      if (L.box) await fail(e);
    } finally { lock(false); }
  };
}
