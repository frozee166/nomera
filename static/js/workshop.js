/* Мастерская (часть 5Б.2): рецепты, страна/регион результата, выбор 20 номеров, подтверждение,
   анимация горна и результат. Открывается как экран внутри «Ещё»: openWorkshop(box) / closeWorkshop().
   API: GET /api/workshop/recipes, GET /api/workshop/candidates, POST /api/workshop/craft. */
import { $, api, esc, toast, haptic } from './api.js';
import { COUNTRIES, badge, flag } from './plate.js';
import { burst, emitChanged, hideModal, plateHtml, regionOf, showModal } from './market.js';
import { applySpin } from './profile.js';

const PER_PAGE = 24;          // страница списка номеров
const ALL_PER_PAGE = 100;     // для автовыбора (сервер сам ограничит верхним пределом)
const ALL_MAX_PAGES = 15;     // защита от бесконечной загрузки склада при автовыборе
const CONFIRM_DELAY = 1500;   // «Крафтить» активна через 1,5 секунды
const FORGE_MIN = 1900;       // анимация горна идёт не короче этого времени

const W = {
  box: null, data: null, rid: null, country: '', region: '', q: '',
  sel: new Map(),             // id номера -> номер (порядок выбора сохраняется)
  items: [], page: 0, pages: 1, loading: false, req: 0,
  busy: false, auto: false, obs: null, odds: null, oddsTried: false,
};
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const rec = () => W.data.recipes.find((r) => r.id === W.rid);
const need = () => rec()?.need ?? 20;
const idOf = (it) => it.id ?? it.plate_id;
const pct = (c) => String(+(c * 100).toFixed(2)).replace('.', ',');
const fmtDt = (iso) => new Date(iso).toLocaleString('ru-RU', { day: 'numeric', month: 'long', year: 'numeric', hour: '2-digit', minute: '2-digit' });
const vipActive = () => W.data?.vip_until && new Date(W.data.vip_until) > new Date();
const CK = '<span class="wk-ck"><svg viewBox="0 0 24 24"><path d="M5 12.5l4.5 4.5L19 7.5"/></svg></span>';

/* ---------- Вход / выход ---------- */
export async function openWorkshop(box) {
  Object.assign(W, { box, data: null, rid: null, country: '', region: '', q: '', sel: new Map(), items: [], page: 0, pages: 1, loading: false, req: 0, busy: false, auto: false });
  box.innerHTML = '<div class="loader">Загрузка…</div>';
  try {
    W.data = await api('/api/workshop/recipes');
  } catch (e) {
    if (W.box !== box) return;
    box.innerHTML = `<div class="empty"><b>Мастерская недоступна</b>${esc(e.message)}<br><button class="btn" id="wk-retry">Повторить</button></div>`;
    $('#wk-retry', box).onclick = () => openWorkshop(box);
    return;
  }
  if (W.box !== box) return;   // экран закрыли, пока шла загрузка
  if (!W.data.recipes.length) { box.innerHTML = '<div class="empty"><b>Рецептов пока нет</b></div>'; return; }
  W.rid = W.data.recipes[0].id;
  W.country = W.data.countries.some((c) => c.code === 'RU') ? 'RU' : (W.data.countries[0]?.code || '');
  buildShell();
  paintAll();
  loadList(true);
}

export function closeWorkshop() {
  W.obs?.disconnect(); W.obs = null; W.box = null; W.items = [];
}

/* ---------- Каркас ---------- */
function buildShell() {
  W.box.innerHTML = `<div class="wk" id="wk">
    <div class="wk-head">
      <div><h1 class="h1">Мастерская</h1><p class="wk-sub">Двадцать номеров. Одна новая глава коллекции</p></div>
      <div class="wk-ico" aria-hidden="true"><svg viewBox="0 0 24 24"><path d="M10 7l3-3 7 7-3 3z"/><path d="M13.5 13.5l-9 8"/></svg></div>
    </div>
    <div class="wk-recipes" id="wk-rcs"></div>
    <div class="card wk-info" id="wk-info"></div>
    <div class="card wk-dest" id="wk-dest"></div>
    <h2 class="wk-h2">Найти свои номера для сжигания</h2>
    <input class="search" id="wk-q" placeholder="Комбинация или регион" autocomplete="off" spellcheck="false">
    <div class="wk-acts">
      <button class="btn" id="wk-auto"></button>
      <button class="btn ghost" id="wk-clear">Снять весь выбор</button>
    </div>
    <div class="wk-count" id="wk-count"></div>
    <div class="sgrid" id="wk-grid"></div>
    <div id="wk-empty"></div>
    <div id="wk-more"></div>
    <div class="wk-cta"><button class="btn" id="wk-check" disabled></button></div>
  </div>`;
  const root = $('#wk');

  $('#wk-rcs').onclick = (e) => {
    const b = e.target.closest('[data-r]'); if (!b || W.busy || b.dataset.r === W.rid) return;
    haptic.sel(); W.rid = b.dataset.r; W.sel.clear();
    paintRecipes(); paintInfo(); paintDest(); paintCount(); loadList(true);
  };
  $('#wk-dest').onclick = (e) => {
    if (W.busy) return;
    const c = e.target.closest('[data-c]');
    if (c && c.dataset.c !== W.country) { haptic.sel(); W.country = c.dataset.c; W.region = ''; paintDest(); return; }
    if (e.target.closest('#wk-rnd')) { W.region = ''; const i = $('#wk-reg'); if (i) i.value = ''; paintRnd(); }
  };
  $('#wk-dest').oninput = (e) => {
    if (e.target.id !== 'wk-reg') return;
    W.region = e.target.value.trim(); paintRnd();
  };
  let t;
  $('#wk-q').oninput = (e) => { clearTimeout(t); const v = e.target.value; t = setTimeout(() => { W.q = v; loadList(true); }, 400); };
  $('#wk-auto').onclick = autoPick;
  $('#wk-clear').onclick = () => { if (W.busy) return; W.sel.clear(); syncCells(); paintCount(); haptic.tap(); };
  $('#wk-check').onclick = () => { if (!W.busy && W.sel.size === need()) openConfirm(); };
  $('#wk-grid').onclick = (e) => {
    const b = e.target.closest('.wk-cell'); if (!b || W.busy) return;
    const it = W.items[+b.dataset.i]; if (!it) return;
    const id = idOf(it);
    if (id == null) return toast('Не удалось определить номер. Обновите экран.');
    if (W.sel.has(id)) { W.sel.delete(id); b.classList.remove('sel'); }
    else {
      if (W.sel.size >= need()) { haptic.err(); return toast(`Уже выбрано ${need()} номеров`); }
      W.sel.set(id, it); b.classList.add('sel');
    }
    haptic.sel(); paintCount();
  };
  root.dataset.ready = '1';
}

function paintAll() { paintRecipes(); paintInfo(); paintDest(); paintCount(); }

/* ---------- Рецепты и описание (всё из API) ---------- */
function paintRecipes() {
  $('#wk-rcs').innerHTML = W.data.recipes.map((r) => {
    const have = W.data.available[r.from] ?? 0;
    return `<button class="wk-rc ${r.id === W.rid ? 'on' : ''} ${have < r.need ? 'low' : ''}" data-r="${esc(r.id)}">
      <span class="wk-rc-r"><b>${r.need}</b>${badge(r.from)}</span>
      <svg viewBox="0 0 24 24"><path d="M12 5v14M6 13l6 6 6-6"/></svg>
      <span class="wk-rc-r"><b>1</b>${r.to ? badge(r.to) : `<span class="wk-vipb">👑 VIP · ${r.vip_days} дн.</span>`}</span>
      <small>У вас: <b>${have}</b> из ${r.need}</small></button>`;
  }).join('');
}

function paintInfo() {
  const r = rec(), d = W.data;
  const win = r.to
    ? `При успехе вы получите один случайный номер выбранной страны (${esc(r.to_name)}).`
    : `При успехе вы получите VIP на ${r.vip_days} дн.${vipActive() ? ' Срок текущего VIP продлится.' : ''}`;
  $('#wk-info').innerHTML = `<p><b>Шанс успеха: ${pct(r.chance ?? d.success_chance)}%.</b> ${win} При неудаче награды не будет. Все ${r.need} выбранных номеров сгорают при любом исходе. Платные эксклюзивы, ставки и номера в сделках недоступны.</p>
    <p>За крафт начисляется ${d.xp_per_craft} XP в любом случае.${vipActive() ? ` VIP активен до ${fmtDt(d.vip_until)}.` : ''}</p>`;
}

/* ---------- Страна и регион результата (только для рецептов с номером) ---------- */
function paintDest() {
  const box = $('#wk-dest'), r = rec();
  box.hidden = !r.to;
  if (!r.to) return;
  const c = W.data.countries.find((x) => x.code === W.country);
  const regs = c?.regions || [];
  box.innerHTML = `<div class="wk-lab">Страна результата</div>
    <div class="cflt" id="wk-cs">${W.data.countries.map((x) =>
    `<button data-c="${esc(x.code)}" class="${x.code === W.country ? 'on' : ''}" title="${esc(x.name)}">${flag(x.code)}${esc(x.code)}</button>`).join('')}</div>
    <div class="wk-lab wk-lab2">Регион результата</div>
    ${regs.length
    ? `<div class="wk-regrow"><button class="wk-rnd" id="wk-rnd">🎲 Случайный</button>
        <input id="wk-reg" list="wk-rl" placeholder="Код региона" maxlength="4" autocomplete="off" spellcheck="false" value="${esc(W.region)}"></div>
        <datalist id="wk-rl">${regs.map((x) => `<option value="${esc(x)}"></option>`).join('')}</datalist>
        <div class="hint">Оставьте «Случайный», если регион не важен. Подходит ли регион, проверит сервер до сжигания.</div>`
    : `<div class="hint">В стране «${esc(COUNTRIES[W.country]?.name ?? W.country)}» нет регионов: номер выпадет случайный.</div>`}`;
  paintRnd();
}
function paintRnd() { $('#wk-rnd')?.classList.toggle('on', !W.region); }

/* ---------- Счётчик и кнопка проверки ---------- */
function paintCount() {
  const r = rec(), n = W.sel.size, av = W.data.available[r.from] ?? 0;
  const el = $('#wk-count');
  el.classList.toggle('full', n === r.need);
  el.innerHTML = `Выбрано <b>${n} / ${r.need}</b> · Доступно: <b>${av}</b>`;
  const b = $('#wk-check');
  b.textContent = `Проверить крафт · ${n} / ${r.need}`;
  b.disabled = n !== r.need || W.busy;
  $('#wk-auto').textContent = `Выбрать автоматически ${r.need}`;
}
function lock(on) {
  $('#wk')?.classList.toggle('wk-busy', on);
  document.querySelectorAll('#wk button, #wk input').forEach((el) => { el.disabled = on ? true : el.disabled; });
  if (!on && W.box) { document.querySelectorAll('#wk button, #wk input').forEach((el) => { el.disabled = false; }); paintCount(); }
}

/* ---------- Список номеров нужной редкости (без выставленных на рынок: так отдаёт API) ---------- */
const cell = (it, i) => `<button class="scell wk-cell r-${esc(it.rarity)} ${W.sel.has(idOf(it)) ? 'sel' : ''}" data-i="${i}">${CK}
  <span class="pl-w">${plateHtml(it, 'sm')}</span>
  <span class="im"><span>${badge(it.rarity)}</span><span>${flag(it.country)}${esc(it.country)}</span></span></button>`;

function syncCells() {
  document.querySelectorAll('#wk-grid .wk-cell').forEach((b) => {
    const it = W.items[+b.dataset.i];
    b.classList.toggle('sel', !!it && W.sel.has(idOf(it)));
  });
}

async function loadList(reset) {
  const grid = $('#wk-grid'); if (!grid) return;
  if (reset) {
    W.page = 0; W.pages = 1; W.items = []; grid.innerHTML = '';
    $('#wk-empty').innerHTML = '<div class="loader">Загрузка…</div>';
    W.obs?.disconnect();
  } else if (W.loading || W.page >= W.pages) return;
  const my = ++W.req; W.loading = true;
  try {
    const p = new URLSearchParams({ rarity: rec().from, page: W.page + 1, per_page: PER_PAGE });
    if (W.q.trim()) p.set('q', W.q.trim());
    const d = await api('/api/workshop/candidates?' + p);
    if (my !== W.req || !$('#wk-grid')) return;
    const from = W.items.length;
    W.page = d.page; W.pages = d.pages; W.items.push(...d.items);
    grid.insertAdjacentHTML('beforeend', d.items.map((it, k) => cell(it, from + k)).join(''));
    $('#wk-empty').innerHTML = W.items.length ? '' : (W.q.trim()
      ? '<div class="empty slim"><b>Ничего не найдено</b>Измените запрос</div>'
      : `<div class="empty slim"><b>Нет подходящих номеров</b>Здесь появятся ваши номера редкости «${esc(rec().from_name)}», не выставленные на рынок</div>`);
    armMore();
  } catch (e) {
    if (my === W.req) { toast(e.message); $('#wk-empty') && ($('#wk-empty').innerHTML = `<div class="error">${esc(e.message)}</div>`); }
  } finally { if (my === W.req) W.loading = false; }
}

// Подгрузка при прокрутке: следим за пустым блоком под списком
function armMore() {
  W.obs?.disconnect();
  const more = $('#wk-more');
  if (!more || W.page >= W.pages) return;
  W.obs = new IntersectionObserver((es) => { if (es.some((x) => x.isIntersecting)) loadList(false); }, { rootMargin: '400px' });
  W.obs.observe(more);
}

/* ---------- Автовыбор: самые «незначительные» номера нужной редкости ----------
   Критерий (из /api/info/odds): обычный регион < «красивый» < столичный; при равенстве — сначала старые. */
async function ensureOdds() {
  if (W.odds || W.oddsTried) return;
  W.oddsTried = true;
  try { W.odds = await api('/api/info/odds'); } catch { /* без данных сортируем только по дате */ }
}
function weight(it) {
  const c = W.odds?.countries?.find((x) => x.code === it.country); if (!c) return 0;
  const reg = it.region ?? regionOf(it.country, it.display);
  return c.capital_regions?.includes(reg) ? 2 : c.beauty_regions?.includes(reg) ? 1 : 0;
}
async function fetchAll(rarity) {
  const out = []; let page = 1, pages = 1;
  do {
    const d = await api('/api/workshop/candidates?' + new URLSearchParams({ rarity, page, per_page: ALL_PER_PAGE }));
    out.push(...d.items); pages = d.pages; page++;
  } while (page <= pages && page <= ALL_MAX_PAGES);
  return out;
}
async function autoPick() {
  if (W.busy || W.auto) return;
  W.auto = true;
  const btn = $('#wk-auto'); btn.disabled = true;
  const rid = W.rid, nd = need();
  try {
    const [all] = await Promise.all([fetchAll(rec().from), ensureOdds()]);
    if (!W.box || rid !== W.rid) return;
    all.sort((a, b) => weight(a) - weight(b) || String(a.created_at).localeCompare(String(b.created_at)));
    W.sel = new Map(all.slice(0, nd).map((it) => [idOf(it), it]));
    syncCells(); paintCount(); haptic.ok();
    toast(all.length < nd ? `Доступно только ${all.length} из ${nd} номеров` : `Выбрано автоматически: ${nd}`);
  } catch (e) { haptic.err(); toast(e.message); }
  finally { W.auto = false; if ($('#wk-auto')) $('#wk-auto').disabled = W.busy; }
}

/* ---------- Подтверждение ---------- */
function destText(r) {
  return r.to
    ? `${esc(r.to_name)} номер · ${flag(W.country)}${esc(W.country)} · ${W.region ? 'регион ' + esc(W.region) : 'случайный регион'}`
    : `VIP на ${r.vip_days} дн.`;
}
function openConfirm() {
  const r = rec(), nd = r.need, first = [...W.sel.values()].slice(0, 3);
  const m = showModal('wk-confirm', `<div class="mcard gold"><button class="mx" data-x aria-label="Закрыть">×</button>
    <div class="mt">Сжечь ${nd} номеров ради шанса ${pct(r.chance ?? W.data.success_chance)}%?</div>
    <p class="ask"><b>Это нельзя отменить.</b></p>
    <div class="wk-three">${first.map((it) => `<div>${plateHtml(it, 'sm')}</div>`).join('')}</div>
    ${nd > first.length ? `<div class="wk-more dim">и ещё ${nd - first.length}</div>` : ''}
    <div class="wk-dst dim">Результат: ${destText(r)}</div>
    <div class="mb2"><button class="btn ghost" data-x>Отмена</button><button class="btn" id="wk-go" disabled>Крафтить</button></div></div>`, false);
  const go = $('#wk-go', m);
  setTimeout(() => { if (go.isConnected && m.classList.contains('show')) go.disabled = false; }, CONFIRM_DELAY);
  go.onclick = () => { if (go.disabled) return; hideModal(m); craft(); };
}

/* ---------- Крафт: горн, запрос, результат ---------- */
const FLAMES = [[60, '0s'], [90, '.15s'], [115, '.05s'], [100, '.3s'], [125, '.1s'], [95, '.25s'], [70, '.2s']];
const forgeHtml = () => `<div class="mcard wk-res">
  <div class="wk-forge"><div class="wk-flames">${FLAMES.map(([h, d]) => `<i style="--h:${h}px;--d:${d}"></i>`).join('')}</div><div class="wk-coal"></div></div>
  <div class="mt">Горн раскаляется…</div><p class="dim">Номера отправляются в огонь</p></div>`;

async function craft() {
  if (W.busy) return;
  const r = rec();
  const body = { recipe: W.rid, plate_ids: [...W.sel.keys()] };
  if (r.to) { body.country = W.country; body.region = W.region.trim() || null; }
  W.busy = true; lock(true); haptic.heavy();
  const rm = showModal('wk-result', forgeHtml(), true);
  try {
    const [res] = await Promise.all([api('/api/workshop/craft', { method: 'POST', body }), sleep(FORGE_MIN)]);
    applySpin(res);          // XP и уровень в шапке и в карточке профиля
    emitChanged();           // склад и рынок помечаются на перезагрузку
    showResult(rm, res);
    refreshAfter();
  } catch (e) {
    hideModal(rm); haptic.err(); toast(e.message);
    refreshCounts();
  } finally { W.busy = false; lock(false); }
}

async function refreshCounts() {
  try { W.data = await api('/api/workshop/recipes'); } catch { return; }
  if (!W.box || !$('#wk')) return;
  paintRecipes(); paintInfo(); paintCount();
}
async function refreshAfter() {
  W.sel.clear();
  await refreshCounts();
  if (W.box && $('#wk')) { paintDest(); paintCount(); loadList(true); }
}

function showResult(m, res) {
  const rw = res.reward, xp = `+${res.gained_xp} XP`;
  if (!res.success || !rw) {
    const em = Array.from({ length: 18 }, (_, i) =>
      `<i class="wk-em" style="--x:${8 + ((i * 53) % 84)}%;--s:${3 + (i % 3)}px;--dx:${((i % 5) - 2) * 14}px;--t:${(2.2 + (i % 4) * 0.5).toFixed(1)}s;--dl:${((i * 0.17) % 1.4).toFixed(2)}s"></i>`).join('');
    m.innerHTML = `<div class="mcard wk-res fail">
      <div class="wk-ashes">${em}</div>
      <div class="wk-t">Не повезло. Номера сгорели</div>
      <p class="dim">Сожжено номеров: ${res.burned_count} · ${xp}</p>
      <div class="wk-rb"><button class="btn" data-x>Попробовать снова</button></div></div>`;
    haptic.err();
    return;
  }
  let reel, title, meta;
  if (rw.type === 'plate') {
    const p = rw.plate;
    reel = `<div class="reel fx idle r-${esc(p.rarity)}"><i class="flash"></i><div class="row">${plateHtml(p, 'lg')}</div></div>
      <div class="cen">${badge(p.rarity, 'lg')}</div>`;
    title = 'Новый номер в коллекции!';
    meta = `${flag(p.country)}${esc(COUNTRIES[p.country]?.name ?? p.country)}${p.region ? ' · регион ' + esc(p.region) : ''} · ${xp}`
      + (rw.downgraded ? '<br>Выпал номер другой редкости, чем в рецепте.' : '');
    setTimeout(() => burst(p.rarity), 120);
  } else {
    reel = `<div class="reel fx idle r-legendary"><i class="flash"></i><div class="row wk-vipbig">👑 VIP</div></div>`;
    title = `VIP на ${rw.days} дн.`;
    meta = `VIP активен до ${esc(fmtDt(rw.vip_until))} · ${xp}`;
    setTimeout(() => burst('legendary'), 120);
  }
  m.innerHTML = `<div class="mcard wk-res ok">${reel}
    <div class="wk-t">${title}</div><p class="wk-meta">${meta}</p>
    <div class="wk-rb"><button class="btn" data-x>Отлично</button><button class="btn ghost" id="wk-stash">На склад</button></div></div>`;
  haptic.ok();
  $('#wk-stash', m).onclick = () => {
    hideModal(m);
    document.dispatchEvent(new CustomEvent('nav', { detail: 'stash' }));
  };
}
