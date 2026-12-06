/* Вкладка «Склад»: счётчики, фильтры, поиск, подгрузка по скроллу, окно номера, связь с рынком */
import { $, api, esc, toast } from './api.js';
import { COUNTRIES, RARITY, RARITY_ORDER, badge, flag, renderPlate, renderLargePlate, updatePlateSnow } from './plate.js';
import { LAU, busy, cancelListing, fmtNum, getMy, pkey } from './market.js';
import { selectRowMarkup, bindSelectRows } from './select-row.js';

const PER_PAGE = 24;
const rarityClass = (value) => RARITY_ORDER.includes(value) ? `r-${value}` : '';
const S = {
  rarity: '', country: '', q: '', onlyMarket: false, page: 0, pages: 1, items: [], counts: null,
  listed: new Map(),   // "страна|номер" -> {id, price}: что сейчас выставлено на рынок
  loading: false, req: 0, dirty: true, mounted: false,
};
const goSpin = () => document.dispatchEvent(new CustomEvent('nav', { detail: 'spin' }));
const fmtDate = (iso) => new Date(iso).toLocaleString('ru-RU', { day: 'numeric', month: 'long', year: 'numeric', hour: '2-digit', minute: '2-digit' });

export function mountInventory() {
  $('#tab-stash').innerHTML = `<h1 class="h1">Склад</h1><p class="stash-subtitle">Ваши номера, готовые к использованию и продаже.</p>
    <div class="chips" id="inv-chips"></div>
    <div class="cflt" id="inv-cflt"></div>
    <div class="stash-search"><label for="inv-q"><svg aria-hidden="true"><use href="#i-search"></use></svg><input class="search" id="inv-q" placeholder="Поиск по номеру" autocomplete="off" spellcheck="false"></label><small>Введите часть комбинации, чтобы найти номер</small></div>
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
    if (e.target.closest('[data-m]')) { S.onlyMarket = !S.onlyMarket; renderCountryFilter(); load(true); return; }
  };
  let t;
  $('#inv-q').oninput = (e) => { clearTimeout(t); const v = e.target.value; t = setTimeout(() => { S.q = v; load(true); }, 400); };
  $('#inv-body').onclick = (e) => {
    const x = e.target.closest('[data-cancel]');
    if (x) {   // «Снять с продажи» прямо на карточке
      e.stopPropagation();
      return busy(x, async () => { await cancelListing(x.dataset.cancel); load(true); });
    }
    const c = e.target.closest('.icard'); if (c) openPlate(S.items[+c.dataset.i]);
    if (e.target.closest('[data-go]')) goSpin();
  };
  addEventListener('scroll', checkMore, { passive: true });
  document.addEventListener('plates:changed', () => { S.dirty = true; });
  S.mounted = true;
}
export function showInventory() { if (S.dirty) { S.dirty = false; load(true); } }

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

// Что сейчас выставлено: берём из /api/market/my (кэш сбрасывается событием market:changed)
async function refreshListed() {
  try {
    const my = await getMy();
    S.listed = new Map(my.listings.map((l) => [pkey(l.country, l.display), { id: l.id, price: l.price }]));
    return my;
  } catch { return null; }   // рынок недоступен: просто без пометок
}

function cardHtml(it, k) {
  const L = S.listed.get(pkey(it.country, it.display));
  return `<div class="icard ${rarityClass(it.rarity)} ${L ? 'listed' : ''}" data-i="${k}" role="button" tabindex="0">${renderPlate(it, 'sm')}
    <div class="im">${badge(it.rarity)}<span>${flag(it.country)}${esc(it.country)}</span></div>
    ${L ? `<div class="onmk">На рынке · ${fmtNum(L.price)} ${LAU}</div><button class="icx" data-cancel="${esc(L.id)}">Снять с продажи</button>` : ''}</div>`;
}

async function load(reset) {
  if (reset) {
    S.page = 0; S.pages = 1; S.items = [];
    $('#inv-body').innerHTML = '<div class="igrid" id="inv-grid"></div><div id="inv-empty"></div><div class="loader stash-loader" id="inv-loader" aria-label="Загрузка склада"><i></i><i></i><i></i><i></i></div>';
  } else if (S.loading || S.page >= S.pages) return;
  const id = ++S.req;   // ответы на устаревшие запросы (фильтр уже сменился) игнорируем
  S.loading = true;
  try {
    if (S.onlyMarket) {   // «Только на рынке»: показываем выставленные номера (без пагинации)
      const my = await refreshListed();
      if (id !== S.req) return;
      if (!my) throw new Error('Не удалось загрузить рынок. Попробуйте позже.');
      const q = S.q.trim().toLowerCase();
      S.items = my.listings
        .filter((l) => (!S.rarity || l.rarity === S.rarity) && (!S.country || l.country === S.country) &&
          (!q || String(l.display).toLowerCase().includes(q)))
        .map((l) => ({ display: l.display, country: l.country, rarity: l.rarity, region: l.region, created_at: l.created_at, ml: true }));
      S.page = S.pages = 1;
      $('#inv-grid').innerHTML = S.items.map(cardHtml).join('');
    } else {
      const p = new URLSearchParams({ page: S.page + 1, per_page: PER_PAGE });
      if (S.rarity) p.set('rarity', S.rarity);
      if (S.country) p.set('country', S.country);
      if (S.q.trim()) p.set('q', S.q.trim());
      const [d] = await Promise.all([api('/api/inventory?' + p), S.page === 0 ? refreshListed() : null]);
      if (id !== S.req) return;
      const from = S.items.length;
      S.page = d.page; S.pages = d.pages; S.counts = d.counts; S.items.push(...d.items);
      $('#inv-grid').insertAdjacentHTML('beforeend', d.items.map((it, k) => cardHtml(it, from + k)).join(''));
      renderChips();
    }
    renderEmpty();
  } catch (e) { if (id === S.req) toast(e.message); }
  finally {
    if (id === S.req) { S.loading = false; $('#inv-loader')?.setAttribute('hidden', ''); setTimeout(checkMore, 0); }
  }
}
function renderEmpty() {
  const el = $('#inv-empty'); if (!el) return;
  if (S.items.length) { el.innerHTML = ''; return; }
  if (S.onlyMarket) { el.innerHTML = '<div class="empty"><b>На рынке пусто</b>Здесь появятся номера, которые вы выставили на продажу</div>'; return; }
  el.innerHTML = (S.counts?.total ?? 0) === 0
    ? '<div class="empty"><b>Склад пуст</b>прокрути первый номер<button class="btn" data-go>Крутить</button></div>'
    : '<div class="empty"><b>Ничего не найдено</b>Измените фильтры или запрос</div>';
}
function checkMore() {   // подгружаем следующую страницу, когда низ страницы близко
  if (!S.mounted || S.loading || S.page >= S.pages || !$('#tab-stash').classList.contains('active')) return;
  if (innerHeight + scrollY >= document.documentElement.scrollHeight - 500) load(false);
}

/* ---------- Окно номера ---------- */
function openPlate(it) {
  if (!it) return;
  const L = S.listed.get(pkey(it.country, it.display));
  let m = $('#plate-modal');
  if (!m) {
    m = document.createElement('div'); m.id = 'plate-modal'; m.className = 'modal';
    document.body.appendChild(m);
  }
  m.onclick = (e) => {
    if (e.target === m || e.target.closest('[data-x]')) return m.classList.remove('show');
    if (e.target.closest('[data-sell]')) {   // окно продажи открывается сразу на шаге цены
      m.classList.remove('show');
      document.dispatchEvent(new CustomEvent('sell', { detail: { display: it.display, country: it.country, rarity: it.rarity, region: it.region } }));
      return;
    }
    const u = e.target.closest('[data-unlist]');
    if (u) busy(u, async () => { await cancelListing(L.id); m.classList.remove('show'); load(true); });
  };
  m.innerHTML = `<div class="mcard ${rarityClass(it.rarity)}"><button class="mx" data-x aria-label="Закрыть">×</button>
    <div class="mplate">${renderLargePlate(it)}</div>${badge(it.rarity, 'lg')}
    <div class="mrow">${flag(it.country)}${COUNTRIES[it.country]?.name ?? esc(it.country)}${it.region ? ` · регион ${esc(it.region)}` : ''}</div>
    ${L ? `<div class="mrow"><span class="onmk">На рынке · ${fmtNum(L.price)} ${LAU}</span></div>` : ''}
    <div class="mrow dim">${it.ml ? 'Выставлен' : 'Получен'}: ${fmtDate(it.created_at)}</div>
    <div class="mbtns">${L
    ? '<button class="btn gold" data-unlist>Снять с продажи</button>'
    : '<button class="btn gold" data-sell>Продать</button>'}<button class="btn" data-x>Закрыть</button></div></div>`;
  m.classList.add('show');
  updatePlateSnow(m);
}
