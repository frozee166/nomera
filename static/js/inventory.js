/* Вкладка «Склад» (шаг 16): лента карточек номеров, фильтры, поиск, подгрузка по скроллу.
   Карточка: страна и регион, закрепить, история, крупный номер, редкость и дата, передать (подарок),
   удалить, «Продать на рынке» / «Снять с продажи». Закреплённые номера сервер отдаёт первыми.
   Действия: POST /api/inventory/pin, /api/inventory/delete; подарок — POST /api/trades/create
   с want=[] (получатель принимает в течение срока обмена, до этого номер остаётся у владельца). */
import { $, api, esc, haptic, toast } from './api.js';
import { COUNTRIES, RARITY, RARITY_ORDER, badge, flag, plateNote, renderPlate } from './plate.js';
import { LAU, busy, cancelListing, emitChanged, fmtNum } from './market.js';
import { selectRowMarkup, bindSelectRows } from './select-row.js';
import { avatarSvg, applySpin } from './profile.js';
import { openModal } from './car-view.js';
import { refreshTradeSummary } from './trades.js';
import { openPlateHistory } from './plate-history.js';
import { onSync } from './live.js';

const PER_PAGE = 30;            // карточек за одну подгрузку (пачка)
const GIFT_HOURS = 48;          // срок ответа на подарок = срок обмена (trade_config.TRADE_TTL_HOURS)
const rarityClass = (value) => RARITY_ORDER.includes(value) ? `r-${value}` : '';
const S = {
  rarity: '', country: '', q: '', onlyMarket: false, page: 0, pages: 1, total: 0, items: [], counts: null,
  loading: false, req: 0, dirty: true, mounted: false,
};
const goSpin = () => document.dispatchEvent(new CustomEvent('nav', { detail: 'spin' }));
const fmtDay = (iso) => new Date(iso).toLocaleDateString('ru-RU', { day: 'numeric', month: 'short', year: 'numeric' }).replace(' г.', '');
// Дата получения честна только для номеров, выданных этому владельцу игрой: created_at — дата выдачи.
// Номер с рынка или из обмена получен позже created_at, поэтому вместо даты пишем способ.
const RECEIVED = { market: 'Куплен на рынке', trade: 'Получен в обмене' };
const receivedText = (it) => RECEIVED[it.source] || fmtDay(it.created_at);
const placeText = (it) => {
  const name = COUNTRIES[it.country]?.name ?? it.country;
  const region = it.region_name || (it.region ? `регион ${it.region}` : '');
  return region ? `${name} · ${region}` : name;
};
const icon = (id) => `<svg aria-hidden="true"><use href="#${id}"></use></svg>`;

export function mountInventory() {
  $('#tab-stash').innerHTML = `<h1 class="h1">Склад</h1><p class="stash-subtitle">Ваши номера, готовые к использованию и продаже.</p>
    <div class="chips" id="inv-chips"></div>
    <div class="cflt" id="inv-cflt"></div>
    <div class="stash-search"><label for="inv-q"><svg aria-hidden="true"><use href="#i-search"></use></svg><input class="search" id="inv-q" placeholder="Поиск по номеру" autocomplete="off" spellcheck="false"></label></div>
    <div class="inv-found" id="inv-found" hidden></div>
    <div id="inv-body"></div>`;
  renderChips(); renderCountryFilter();
  bindSelectRows($('#tab-stash'), ({ id, value }) => {
    if (id !== 'inv-country') return;
    S.country = value; renderCountryFilter(); load(true);
  });
  $('#inv-chips').onclick = (e) => {   // чипы счётчиков одновременно фильтр по редкости
    const b = e.target.closest('[data-r]'); if (!b) return;
    S.rarity = S.rarity === b.dataset.r ? '' : b.dataset.r; renderChips(); load(true);
  };
  $('#inv-cflt').onclick = (e) => {
    if (e.target.closest('[data-m]')) { S.onlyMarket = !S.onlyMarket; renderCountryFilter(); load(true); }
  };
  let t;
  $('#inv-q').oninput = (e) => { clearTimeout(t); const v = e.target.value; t = setTimeout(() => { S.q = v; load(true); }, 400); };
  $('#inv-body').onclick = onCardClick;
  addEventListener('scroll', checkMore, { passive: true });
  document.addEventListener('plates:changed', () => { S.dirty = true; });
  S.mounted = true;
}
/* Открыть склад с номером в поиске (шаг 17Б, «Открыть на складе» из своего профиля):
   фильтры сбрасываются, страна — страна номера, в поиске — сам номер. */
export function openStashFor(plate) {
  if (!S.mounted || !plate) return;
  S.rarity = ''; S.onlyMarket = false; S.country = plate.country || ''; S.q = plate.display || '';
  $('#inv-q').value = S.q;
  renderChips(); renderCountryFilter();
  S.dirty = false;
  load(true);
  document.dispatchEvent(new CustomEvent('nav', { detail: 'stash' }));
}
export function showInventory() { if (S.dirty) { S.dirty = false; load(true); } }
// Шаг 24: номера изменились на другом устройстве или второй стороной сделки — открытый склад
// перечитывает показанные пачки без сброса прокрутки, закрытый — при открытии
onSync(['plates'], () => {
  if (!S.mounted) return;
  if ($('#tab-stash').classList.contains('active') && S.items.length) reloadKeep(); else S.dirty = true;
});

function renderChips() {
  const c = S.counts || {};
  $('#inv-chips').innerHTML = `<button class="chip ${S.rarity === '' ? 'on' : ''}" data-r="">Все <b>${c.total ?? 0}</b></button>` +
    [...RARITY_ORDER].reverse().map((r) => `<button class="chip r-${r} ${S.rarity === r ? 'on' : ''}" data-r="${r}"><i class="dot"></i>${RARITY[r].name} <b>${c[r] ?? 0}</b></button>`).join('');
}
function renderCountryFilter() {
  const selected = S.country ? `${flag(S.country)}<span>${esc(COUNTRIES[S.country]?.name ?? S.country)}</span>` : '<span>Все страны</span>';
  $('#inv-cflt').innerHTML = `<button data-m class="market-filter ${S.onlyMarket ? 'on' : ''}"><svg aria-hidden="true"><use href="#i-market"></use></svg>Только на рынке</button>` +
    selectRowMarkup({ id: 'inv-country', className: 'stash-country', label: 'Страна', value: S.country,
      valueHtml: selected,
      options: [{ value: '', label: 'Все страны' }, ...Object.entries(COUNTRIES).map(([code, item]) => ({ value: code, label: item.name, leadingHtml: flag(code) }))] });
}
const filtered = () => !!(S.rarity || S.country || S.q.trim() || S.onlyMarket);
function renderFound() {
  const el = $('#inv-found'); if (!el) return;
  const all = S.counts?.total ?? 0;
  el.hidden = !filtered() || !all;
  el.innerHTML = `Подходит: <b>${fmtNum(S.total)}</b> из ${fmtNum(all)}`;
}

/* ---------- Карточка ---------- */
function cardHtml(it, k) {
  const tag = it.installed ? '<span class="ic-tag">На машине</span>' : '';
  const sale = it.listed
    ? `<div class="ic-mk"><span class="onmk">На рынке${it.price != null ? ` · ${fmtNum(it.price)} ${LAU}` : ''}</span>${it.listing_id ? `<button class="ic-unlist" data-cancel>Снять с продажи</button>` : ''}</div>`
    : '<button class="ic-sell" data-sell>Продать на рынке</button>';
  return `<article class="ic ${rarityClass(it.rarity)}${it.pinned ? ' pinned' : ''}${it.listed ? ' listed' : ''}" data-i="${k}" data-id="${esc(it.id)}">
    <div class="ic-top"><span class="ic-geo">${flag(it.country)}<span>${esc(placeText(it))}</span></span>
      <span class="ic-tools"><button class="ic-ib${it.pinned ? ' on' : ''}" data-pin aria-pressed="${it.pinned}" aria-label="${it.pinned ? 'Открепить' : 'Закрепить'}">${icon('i-pin')}</button><button class="ic-ib" data-hist aria-label="История номера">${icon('i-history')}</button></span></div>
    <div class="ic-plate">${renderPlate(it, 'lg')}</div>
    <div class="ic-meta"><span class="ic-info">${badge(it.rarity)}<span class="ic-date">${esc(receivedText(it))}</span>${tag}</span>
      <span class="ic-tools"><button class="ic-ib" data-gift aria-label="Подарить номер">${icon('i-gift')}</button><button class="ic-ib danger" data-del aria-label="Удалить номер">${icon('i-trash')}</button></span></div>
    ${plateNote(it.note)}<div class="ic-sep"></div>${sale}</article>`;
}

function onCardClick(e) {
  if (e.target.closest('[data-go]')) return goSpin();
  const card = e.target.closest('.ic'); if (!card) return;
  const it = S.items[+card.dataset.i]; if (!it) return;
  const b = e.target.closest('button'); if (!b) return;
  if (b.matches('[data-pin]')) return busy(b, () => togglePin(it));
  if (b.matches('[data-hist]')) return openPlateHistory(it);
  if (b.matches('[data-gift]')) return openGift(it);
  if (b.matches('[data-del]')) return openDelete(it);
  if (b.matches('[data-sell]')) {   // окно продажи открывается сразу на шаге цены
    document.dispatchEvent(new CustomEvent('sell', { detail: { display: it.display, country: it.country, rarity: it.rarity, region: it.region } }));
    return undefined;
  }
  if (b.matches('[data-cancel]')) return busy(b, async () => { await cancelListing(it.listing_id); await reloadKeep(); });
  return undefined;
}

/* ---------- Загрузка: пачками по PER_PAGE, следующая — когда низ ленты близко ---------- */
function query(page) {
  const p = new URLSearchParams({ page, per_page: PER_PAGE });
  if (S.rarity) p.set('rarity', S.rarity);
  if (S.country) p.set('country', S.country);
  if (S.q.trim()) p.set('q', S.q.trim());
  if (S.onlyMarket) p.set('listed', 'true');   // «Только на рынке»: тот же склад, только выставленные
  return '/api/inventory?' + p;
}
function applyPage(d) {
  S.page = d.page; S.pages = d.pages; S.total = d.total ?? S.total; S.counts = d.counts;
}
async function load(reset) {
  if (reset) {
    S.page = 0; S.pages = 1; S.items = []; S.total = 0;
    $('#inv-body').innerHTML = '<div class="ifeed" id="inv-feed"></div><div id="inv-empty"></div><div class="loader stash-loader" id="inv-loader" aria-label="Загрузка склада"><i></i><i></i></div>';
  } else if (S.loading || S.page >= S.pages) return;
  const id = ++S.req;   // ответы на устаревшие запросы (фильтр уже сменился) игнорируем
  S.loading = true;
  try {
    const d = await api(query(S.page + 1));
    if (id !== S.req) return;
    const from = S.items.length;
    applyPage(d); S.items.push(...d.items);
    $('#inv-feed').insertAdjacentHTML('beforeend', d.items.map((it, k) => cardHtml(it, from + k)).join(''));
    renderChips(); renderFound(); renderEmpty();
  } catch (e) { if (id === S.req) toast(e.message); }
  finally {
    if (id === S.req) { S.loading = false; $('#inv-loader')?.setAttribute('hidden', ''); setTimeout(checkMore, 0); }
  }
}
// Перезагрузить уже показанные пачки, не сбрасывая прокрутку: после закрепления, удаления,
// снятия с продажи порядок и сдвиг страниц на сервере меняются.
async function reloadKeep() {
  const pages = Math.max(1, S.page);
  const id = ++S.req;
  S.loading = true;
  try {
    const all = await Promise.all(Array.from({ length: pages }, (_, i) => api(query(i + 1))));
    if (id !== S.req) return;
    const last = all[all.length - 1];
    S.items = all.flatMap((d) => d.items);
    applyPage({ ...last, page: Math.min(pages, last.pages) });
    const y = scrollY;
    $('#inv-feed').innerHTML = S.items.map(cardHtml).join('');
    scrollTo(0, y);
    renderChips(); renderFound(); renderEmpty();
  } catch (e) { if (id === S.req) toast(e.message); }
  finally { if (id === S.req) { S.loading = false; setTimeout(checkMore, 0); } }
}
function renderEmpty() {
  const el = $('#inv-empty'); if (!el) return;
  if (S.items.length) { el.innerHTML = ''; return; }
  if (S.onlyMarket && !S.rarity && !S.country && !S.q.trim()) { el.innerHTML = '<div class="empty"><b>На рынке пусто</b>Здесь появятся номера, которые вы выставили на продажу</div>'; return; }
  el.innerHTML = (S.counts?.total ?? 0) === 0
    ? '<div class="empty"><b>Склад пуст</b>прокрути первый номер<button class="btn" data-go>Крутить</button></div>'
    : '<div class="empty"><b>Ничего не найдено</b>Измените фильтры или запрос</div>';
}
function checkMore() {   // подгружаем следующую пачку, когда низ страницы близко
  if (!S.mounted || S.loading || S.page >= S.pages || !$('#tab-stash').classList.contains('active')) return;
  if (innerHeight + scrollY >= document.documentElement.scrollHeight - 900) load(false);
}

/* ---------- Закрепить ---------- */
async function togglePin(it) {
  try {
    const r = await api('/api/inventory/pin', { method: 'POST', body: { id: it.id, pinned: !it.pinned } });
    haptic.tap();
    toast(r.pinned ? 'Номер закреплён вверху склада' : 'Номер откреплён');
    await reloadKeep();
  } catch (e) { toast(e.message); }
}

/* ---------- Удалить ---------- */
function openDelete(it) {
  if (it.listed) { toast('Номер выставлен на рынок. Сначала снимите его с продажи.'); return; }
  const m = openModal(`<div class="mcard ic-dlg ${rarityClass(it.rarity)}"><button class="mx" data-x aria-label="Закрыть">×</button>
    <div class="mt">Удалить номер?</div>
    <div class="mplate">${renderPlate(it, 'lg')}</div>${badge(it.rarity)}
    <p class="ic-dlg-text">Номер исчезнет со склада. Лавры за него не начисляются.${it.installed ? ' Номер снимется с машины.' : ''}</p>
    <p class="ic-warn">Это нельзя отменить</p>
    <div class="ic-err"></div>
    <div class="mbtns"><button class="btn" data-x>Отмена</button><button class="btn danger" data-ok>Удалить</button></div></div>`, { top: true });
  const ok = m.el.querySelector('[data-ok]');
  ok.onclick = () => busy(ok, async () => {
    try {
      const r = await api('/api/inventory/delete', { method: 'POST', body: { id: it.id } });
      m.close(); haptic.ok(); toast('Номер удалён');
      applySpin({ score: r.score, plates_count: r.plates_count });
      if (r.uninstalled_car_id != null) document.dispatchEvent(new Event('profilecar:changed'));
      emitChanged();   // рынок/выбор номеров перечитают склад
      S.dirty = false;
      await reloadKeep();
    } catch (e) { m.el.querySelector('.ic-err').textContent = e.message; }
  });
}

/* ---------- Подарить: выбор игрока → подтверждение → результат ---------- */
function openGift(it) {
  if (it.listed) { toast('Номер выставлен на рынок. Сначала снимите его с продажи.'); return; }
  if (it.installed) { toast('Номер стоит на машине. Сначала снимите его в гараже.'); return; }
  const m = openModal(`<div class="mcard big ic-gift"><button class="mx" data-x aria-label="Закрыть">×</button><div class="ic-gift-body"></div></div>`, { top: true });
  const body = m.el.querySelector('.ic-gift-body');
  const plateBlock = `<div class="mplate">${renderPlate(it, 'md')}</div>`;
  let token = 0, found = [], timer;

  const stepSearch = () => {
    body.innerHTML = `<div class="mt">Подарить номер</div>${plateBlock}
      <p class="ic-dlg-text">Кому подарить?</p>
      <input class="search" id="gift-q" maxlength="16" placeholder="Начните вводить ник" autocomplete="off" spellcheck="false">
      <div class="tr-player-results" id="gift-res"><div class="tr-empty">Введите минимум 2 символа.</div></div>`;
    const input = body.querySelector('#gift-q'), res = body.querySelector('#gift-res');
    input.oninput = () => {
      clearTimeout(timer);
      const q = input.value.trim(), my = ++token;
      timer = setTimeout(async () => {
        if (q.length < 2) { res.innerHTML = '<div class="tr-empty">Введите минимум 2 символа.</div>'; return; }
        try {
          const d = await api('/api/top/search?q=' + encodeURIComponent(q));
          if (my !== token) return;
          found = (d.items || []).filter((p) => !p.is_me);
          res.innerHTML = found.map((p, i) => `<button class="tr-player" data-p="${i}"><span class="tr-ava">${avatarSvg(p.avatar)}</span><span><b>${esc(p.nickname)}</b><small>Уровень ${esc(p.level)}</small></span></button>`).join('')
            || '<div class="tr-empty">Игроков не нашли.</div>';
        } catch (e) { if (my === token) res.innerHTML = `<div class="tr-empty">${esc(e.message)}</div>`; }
      }, 350);
    };
    res.onclick = (e) => { const b = e.target.closest('[data-p]'); if (b && found[+b.dataset.p]) stepConfirm(found[+b.dataset.p]); };
    setTimeout(() => input.focus(), 60);
  };

  const stepConfirm = (p) => {
    body.innerHTML = `<div class="mt">Подарить номер</div>${plateBlock}
      <div class="tr-selected-player">${avatarSvg(p.avatar)}<span><b>${esc(p.nickname)}</b><small>Уровень ${esc(p.level)}</small></span></div>
      <p class="ic-note">Получатель должен принять подарок в течение ${GIFT_HOURS} часов. Пока он не принял, номер остаётся у вас.</p>
      <div class="ic-err" id="gift-err"></div>
      <div class="mbtns"><button class="btn" data-back>Назад</button><button class="btn gold" data-send>Подарить</button></div>`;
    body.querySelector('[data-back]').onclick = stepSearch;
    const send = body.querySelector('[data-send]');
    send.onclick = () => busy(send, async () => {
      try {
        await api('/api/trades/create', { method: 'POST', body: { to_id: p.id, give: [it.id], want: [], give_laurels: 0, want_laurels: 0 } });
        haptic.ok(); refreshTradeSummary(); stepDone(p);
      } catch (e) { body.querySelector('#gift-err').textContent = e.message; }
    });
  };

  const stepDone = (p) => {
    body.innerHTML = `<div class="mt">Подарок отправлен</div>${plateBlock}
      <p class="ic-dlg-text"><b>${esc(p.nickname)}</b> получит уведомление и сможет принять номер в течение ${GIFT_HOURS} часов. Предложение видно в разделе «Обмены» → «Исходящие», там его можно отозвать.</p>
      <button class="btn gold" data-x>Готово</button>`;
  };

  stepSearch();
}
