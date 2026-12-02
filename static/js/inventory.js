/* Вкладка «Склад»: счётчики, фильтры, поиск, подгрузка по скроллу, окно номера */
import { $, api, esc, toast } from './api.js';
import { COUNTRIES, RARITY, RARITY_ORDER, badge, flag, renderPlate } from './plate.js';

const PER_PAGE = 24;
const S = { rarity: '', country: '', q: '', page: 0, pages: 1, items: [], counts: null, loading: false, req: 0, dirty: true, mounted: false };
const goSpin = () => document.dispatchEvent(new CustomEvent('nav', { detail: 'spin' }));
const fmtDate = (iso) => new Date(iso).toLocaleString('ru-RU', { day: 'numeric', month: 'long', year: 'numeric', hour: '2-digit', minute: '2-digit' });

export function mountInventory() {
  $('#tab-stash').innerHTML = `<h1 class="h1">Склад</h1>
    <div class="chips" id="inv-chips"></div>
    <div class="cflt" id="inv-cflt"></div>
    <input class="search" id="inv-q" placeholder="Поиск по номеру" autocomplete="off" spellcheck="false">
    <div id="inv-body"></div>`;
  renderChips(); renderCountryFilter();
  $('#inv-chips').onclick = (e) => {   // чипы счётчиков одновременно фильтр по редкости
    const b = e.target.closest('[data-r]'); if (!b) return;
    S.rarity = S.rarity === b.dataset.r ? '' : b.dataset.r; renderChips(); load(true);
  };
  $('#inv-cflt').onclick = (e) => {
    const b = e.target.closest('[data-c]'); if (!b) return;
    S.country = S.country === b.dataset.c ? '' : b.dataset.c; renderCountryFilter(); load(true);
  };
  let t;
  $('#inv-q').oninput = (e) => { clearTimeout(t); const v = e.target.value; t = setTimeout(() => { S.q = v; load(true); }, 400); };
  $('#inv-body').onclick = (e) => {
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
  $('#inv-cflt').innerHTML = `<button data-c="" class="${S.country === '' ? 'on' : ''}">Все страны</button>` +
    Object.keys(COUNTRIES).map((c) => `<button data-c="${c}" class="${S.country === c ? 'on' : ''}">${flag(c)}${c}</button>`).join('');
}

async function load(reset) {
  if (reset) {
    S.page = 0; S.pages = 1; S.items = [];
    $('#inv-body').innerHTML = '<div class="igrid" id="inv-grid"></div><div id="inv-empty"></div><div class="loader" id="inv-loader">Загрузка…</div>';
  } else if (S.loading || S.page >= S.pages) return;
  const id = ++S.req;   // ответы на устаревшие запросы (фильтр уже сменился) игнорируем
  S.loading = true;
  try {
    const p = new URLSearchParams({ page: S.page + 1, per_page: PER_PAGE });
    if (S.rarity) p.set('rarity', S.rarity);
    if (S.country) p.set('country', S.country);
    if (S.q.trim()) p.set('q', S.q.trim());
    const d = await api('/api/inventory?' + p);
    if (id !== S.req) return;
    const from = S.items.length;
    S.page = d.page; S.pages = d.pages; S.counts = d.counts; S.items.push(...d.items);
    $('#inv-grid').insertAdjacentHTML('beforeend', d.items.map((it, k) =>
      `<button class="icard r-${it.rarity}" data-i="${from + k}">${renderPlate(it, 'sm')}
        <div class="im">${badge(it.rarity)}<span>${flag(it.country)}${it.country}</span></div></button>`).join(''));
    renderChips(); renderEmpty();
  } catch (e) { if (id === S.req) toast(e.message); }
  finally {
    if (id === S.req) { S.loading = false; $('#inv-loader')?.setAttribute('hidden', ''); setTimeout(checkMore, 0); }
  }
}
function renderEmpty() {
  const el = $('#inv-empty'); if (!el) return;
  if (S.items.length) { el.innerHTML = ''; return; }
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
  let m = $('#plate-modal');
  if (!m) {
    m = document.createElement('div'); m.id = 'plate-modal'; m.className = 'modal';
    m.onclick = (e) => { if (e.target === m || e.target.closest('[data-x]')) m.classList.remove('show'); };
    document.body.appendChild(m);
  }
  m.innerHTML = `<div class="mcard r-${it.rarity}"><button class="mx" data-x aria-label="Закрыть">×</button>
    <div class="mplate">${renderPlate(it, 'lg')}</div>${badge(it.rarity, 'lg')}
    <div class="mrow">${flag(it.country)}${COUNTRIES[it.country]?.name ?? esc(it.country)}${it.region ? ` · регион ${esc(it.region)}` : ''}</div>
    <div class="mrow dim">Получен: ${fmtDate(it.created_at)}</div>
    <div class="mbtns"><button class="btn" disabled>Продать<small>Скоро</small></button><button class="btn" disabled>На рынок<small>Скоро</small></button></div></div>`;
  m.classList.add('show');
}
